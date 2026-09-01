//! Narrow loopback health probes for managed inference processes.

use std::{
    io::{Read, Write},
    net::{SocketAddr, TcpStream},
    time::{Duration, Instant},
};

use super::{ComponentError, ComponentName, HealthConfig};

const OLLAMA_HEALTH_PATH: &str = "/api/tags";
const COMFYUI_HEALTH_PATH: &str = "/system_stats";
const MAX_RESPONSE_BYTES: usize = 8 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum HealthPath {
    Ollama,
    ComfyUi,
}

impl HealthPath {
    pub(crate) fn for_component(component: ComponentName) -> Self {
        match component {
            ComponentName::Ollama => Self::Ollama,
            ComponentName::ComfyUi => Self::ComfyUi,
        }
    }

    fn path(self) -> &'static str {
        match self {
            Self::Ollama => OLLAMA_HEALTH_PATH,
            Self::ComfyUi => COMFYUI_HEALTH_PATH,
        }
    }
}

pub(crate) fn wait_until_healthy(
    component: ComponentName,
    port: u16,
    auth_token: Option<&str>,
    config: HealthConfig,
    mut is_running: impl FnMut() -> Result<bool, ComponentError>,
) -> Result<(), ComponentError> {
    let deadline = Instant::now() + config.startup_timeout;
    let path = HealthPath::for_component(component);
    let mut last_error = None;
    while Instant::now() < deadline {
        if !is_running()? {
            return Err(ComponentError::new(format!(
                "managed {} exited before its health endpoint became ready",
                component.as_str()
            )));
        }
        match probe(port, path, auth_token, config.request_timeout) {
            Ok(()) => return Ok(()),
            Err(error) => last_error = Some(error),
        }
        std::thread::sleep(config.poll_interval);
    }
    Err(last_error.unwrap_or_else(|| {
        ComponentError::new(format!(
            "managed {} did not become healthy before the startup timeout",
            component.as_str()
        ))
    }))
}

pub(crate) fn probe(
    port: u16,
    path: HealthPath,
    auth_token: Option<&str>,
    request_timeout: Duration,
) -> Result<(), ComponentError> {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&address, request_timeout).map_err(|error| {
        ComponentError::new(format!("loopback health connection failed: {error}"))
    })?;
    stream
        .set_read_timeout(Some(request_timeout))
        .map_err(|error| {
            ComponentError::new(format!("could not configure health read: {error}"))
        })?;
    stream
        .set_write_timeout(Some(request_timeout))
        .map_err(|error| {
            ComponentError::new(format!("could not configure health write: {error}"))
        })?;

    let request = build_request(port, path, auth_token)?;
    stream
        .write_all(request.as_bytes())
        .map_err(|error| ComponentError::new(format!("loopback health request failed: {error}")))?;

    let mut response = [0_u8; MAX_RESPONSE_BYTES];
    let mut read = 0;
    loop {
        if read == response.len() {
            break;
        }
        let count = stream.read(&mut response[read..]).map_err(|error| {
            ComponentError::new(format!("loopback health response failed: {error}"))
        })?;
        if count == 0 {
            break;
        }
        read += count;
        if response[..read]
            .windows(4)
            .any(|window| window == &b"\r\n\r\n"[..])
        {
            break;
        }
    }
    parse_status(&response[..read], path)
}

pub(crate) fn build_request(
    port: u16,
    path: HealthPath,
    auth_token: Option<&str>,
) -> Result<String, ComponentError> {
    if port == 0 {
        return Err(ComponentError::new(
            "managed component health port is invalid",
        ));
    }
    if auth_token.is_some_and(|token| {
        token
            .chars()
            .any(|character| matches!(character, '\r' | '\n'))
    }) {
        return Err(ComponentError::new(
            "managed component health token is invalid",
        ));
    }
    let mut request = format!(
        "GET {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n",
        path.path(),
        port
    );
    if let Some(auth_token) = auth_token.filter(|token| !token.is_empty()) {
        request.push_str("Authorization: Bearer ");
        request.push_str(auth_token);
        request.push_str("\r\n");
    }
    request.push_str("\r\n");
    Ok(request)
}

fn parse_status(response: &[u8], path: HealthPath) -> Result<(), ComponentError> {
    let line_end = response
        .windows(2)
        .position(|window| window == b"\r\n")
        .ok_or_else(|| ComponentError::new("managed health response had no HTTP status line"))?;
    let line = std::str::from_utf8(&response[..line_end])
        .map_err(|_| ComponentError::new("managed health response was not valid HTTP"))?;
    let mut fields = line.split_ascii_whitespace();
    let version = fields.next().unwrap_or_default();
    let status = fields.next().unwrap_or_default();
    if version != "HTTP/1.0" && version != "HTTP/1.1" {
        return Err(ComponentError::new(
            "managed health response used an unsupported HTTP version",
        ));
    }
    let status = status
        .parse::<u16>()
        .map_err(|_| ComponentError::new("managed health response had an invalid status"))?;
    if (200..300).contains(&status) {
        return Ok(());
    }
    Err(ComponentError::new(format!(
        "managed {} health endpoint returned HTTP {status}",
        match path {
            HealthPath::Ollama => "ollama",
            HealthPath::ComfyUi => "ComfyUI",
        }
    )))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn request_binds_only_to_loopback_and_uses_narrow_path() {
        let request = build_request(43210, HealthPath::Ollama, Some("secret")).expect("request");
        assert!(request.starts_with("GET /api/tags HTTP/1.1\r\n"));
        assert!(request.contains("Host: 127.0.0.1:43210\r\n"));
        assert!(request.contains("Authorization: Bearer secret\r\n"));
        assert!(!request.contains("0.0.0.0"));
        assert!(!request.contains("/api/generate"));
    }

    #[test]
    fn request_rejects_header_injection() {
        assert!(build_request(43210, HealthPath::ComfyUi, Some("bad\r\nHost: evil")).is_err());
    }

    #[test]
    fn status_parser_accepts_success_and_rejects_errors() {
        assert!(parse_status(b"HTTP/1.1 200 OK\r\n\r\n{}", HealthPath::ComfyUi).is_ok());
        assert!(parse_status(b"HTTP/1.1 503 Busy\r\n\r\n", HealthPath::ComfyUi).is_err());
    }
}
