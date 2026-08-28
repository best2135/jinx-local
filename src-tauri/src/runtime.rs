use std::{
    collections::VecDeque,
    env,
    io::{BufRead, BufReader, Read},
    net::{SocketAddr, TcpListener, TcpStream},
    path::PathBuf,
    process::{Child, Command, ExitStatus, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex, MutexGuard,
    },
    thread,
    time::{Duration, Instant},
};

use getrandom::fill as fill_random;
use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager};

const STARTUP_TIMEOUT: Duration = Duration::from_secs(15);
const POLL_INTERVAL: Duration = Duration::from_millis(250);
const RESTART_DELAY: Duration = Duration::from_millis(500);
const MAX_AUTOMATIC_RESTARTS: u8 = 1;
const LOG_LIMIT: usize = 80;
const LOG_LINE_LIMIT: usize = 500;

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeStatus {
    pub phase: String,
    pub port: Option<u16>,
    pub base_url: Option<String>,
    pub restart_attempts: u8,
    pub error: Option<String>,
    pub log_tail: Vec<String>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeEndpoint {
    pub base_url: String,
    pub access_token: String,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum RuntimePhase {
    Starting,
    Ready,
    Error,
    Stopped,
}

impl RuntimePhase {
    fn as_str(self) -> &'static str {
        match self {
            Self::Starting => "starting",
            Self::Ready => "ready",
            Self::Error => "error",
            Self::Stopped => "stopped",
        }
    }
}

struct RuntimeSnapshot {
    phase: RuntimePhase,
    port: Option<u16>,
    access_token: Option<String>,
    restart_attempts: u8,
    error: Option<String>,
    logs: VecDeque<String>,
}

impl Default for RuntimeSnapshot {
    fn default() -> Self {
        Self {
            phase: RuntimePhase::Stopped,
            port: None,
            access_token: None,
            restart_attempts: 0,
            error: None,
            logs: VecDeque::with_capacity(LOG_LIMIT),
        }
    }
}

struct RuntimeInner {
    snapshot: Mutex<RuntimeSnapshot>,
    child: Mutex<Option<Child>>,
    generation: AtomicU64,
    started: AtomicBool,
    shutdown: AtomicBool,
}

#[derive(Clone)]
pub struct RuntimeSupervisor {
    inner: Arc<RuntimeInner>,
}

impl Default for RuntimeSupervisor {
    fn default() -> Self {
        Self {
            inner: Arc::new(RuntimeInner {
                snapshot: Mutex::new(RuntimeSnapshot::default()),
                child: Mutex::new(None),
                generation: AtomicU64::new(0),
                started: AtomicBool::new(false),
                shutdown: AtomicBool::new(false),
            }),
        }
    }
}

impl RuntimeSupervisor {
    pub fn status(&self) -> RuntimeStatus {
        let snapshot = lock(&self.inner.snapshot);
        RuntimeStatus {
            phase: snapshot.phase.as_str().to_owned(),
            port: snapshot.port,
            base_url: snapshot
                .port
                .map(|port| format!("http://127.0.0.1:{port}")),
            restart_attempts: snapshot.restart_attempts,
            error: snapshot.error.clone(),
            log_tail: snapshot.logs.iter().cloned().collect(),
        }
    }

    pub fn endpoint(&self) -> Result<RuntimeEndpoint, String> {
        let snapshot = lock(&self.inner.snapshot);
        if snapshot.phase != RuntimePhase::Ready {
            return Err("managed FastAPI is not ready yet".to_owned());
        }
        let port = snapshot
            .port
            .ok_or_else(|| "managed FastAPI endpoint is unavailable".to_owned())?;
        let access_token = snapshot
            .access_token
            .clone()
            .ok_or_else(|| "managed FastAPI access token is unavailable".to_owned())?;
        Ok(RuntimeEndpoint {
            base_url: format!("http://127.0.0.1:{port}"),
            access_token,
        })
    }

    pub fn start(&self, app: AppHandle) {
        if self.inner.started.swap(true, Ordering::AcqRel) {
            return;
        }

        self.inner.shutdown.store(false, Ordering::Release);
        let generation = self.inner.generation.fetch_add(1, Ordering::AcqRel) + 1;
        self.set_starting(0);
        self.emit_status(&app);

        let supervisor = self.clone();
        if thread::Builder::new()
            .name("jinx-api-start".to_owned())
            .spawn(move || supervisor.run_generation(app, generation, 0))
            .is_err()
        {
            self.set_error(0, "couldn't start the managed runtime thread".to_owned());
        }
    }

    pub fn restart(&self, app: AppHandle) {
        self.shutdown();
        self.start(app);
    }

    pub fn shutdown(&self) {
        self.inner.shutdown.store(true, Ordering::Release);
        self.inner.generation.fetch_add(1, Ordering::AcqRel);
        self.inner.started.store(false, Ordering::Release);
        self.kill_child();

        let mut snapshot = lock(&self.inner.snapshot);
        snapshot.phase = RuntimePhase::Stopped;
        snapshot.port = None;
        snapshot.access_token = None;
        snapshot.error = None;
    }

    fn run_generation(&self, app: AppHandle, generation: u64, attempt: u8) {
        if !self.is_active(generation) {
            return;
        }
        self.set_starting(attempt);
        self.emit_status(&app);

        let port = match self.spawn_api(&app, generation) {
            Ok(port) => port,
            Err(error) => {
                self.retry_or_fail(app, generation, attempt, error);
                return;
            }
        };

        if let Err(error) = self.wait_for_api(generation, port) {
            self.retry_or_fail(app, generation, attempt, error);
            return;
        }
        if !self.is_active(generation) {
            self.kill_child();
            return;
        }

        self.set_ready(port);
        self.emit_status(&app);
        self.monitor_child(app, generation, attempt);
    }

    fn spawn_api(&self, app: &AppHandle, generation: u64) -> Result<u16, String> {
        let port = allocate_port()?;
        let token = fresh_token()?;
        let spec = BackendSpec::discover(app)?;

        let mut command = Command::new(&spec.program);
        command
            .args(spec.args(port))
            .current_dir(&spec.working_dir)
            .env("API_SHARED_SECRET", &token)
            .env("JINX_DESKTOP_RUNTIME", "1")
            // The static Tauri document uses the canonical Tauri origin; the
            // loopback Vite origin is only for local desktop development. Keep
            // the allow-list narrow and pass the desktop contract versions to
            // the child so the browser can fail closed on mismatched files.
            .env(
                "WEB_ORIGIN",
                "http://tauri.localhost,tauri://localhost,http://127.0.0.1:5173",
            )
            .env("JINX_API_VERSION", env!("CARGO_PKG_VERSION"))
            .env("JINX_RUNTIME_MANIFEST_VERSION", "desktop-v1")
            .env("PYTHONUNBUFFERED", "1")
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        let mut child = command
            .spawn()
            .map_err(|error| format!("couldn't launch managed FastAPI: {error}"))?;
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();

        if !self.is_active(generation) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("managed runtime start was cancelled".to_owned());
        }

        {
            // Keep the child and endpoint update under the same lock order
            // used by shutdown. This closes the race where an exit arrives
            // between checking is_active and storing the child.
            let mut child_slot = lock(&self.inner.child);
            if !self.is_active(generation) {
                drop(child_slot);
                let _ = child.kill();
                let _ = child.wait();
                return Err("managed runtime start was cancelled".to_owned());
            }
            *child_slot = Some(child);
            let mut snapshot = lock(&self.inner.snapshot);
            snapshot.port = Some(port);
            snapshot.access_token = Some(token);
            snapshot.error = None;
        }
        self.append_log(generation, format!("starting managed FastAPI on loopback port {port}"));
        self.emit_status(app);

        if let Some(stdout) = stdout {
            spawn_log_reader(self.clone(), stdout, "api", generation);
        }
        if let Some(stderr) = stderr {
            spawn_log_reader(self.clone(), stderr, "api", generation);
        }

        Ok(port)
    }

    fn wait_for_api(&self, generation: u64, port: u16) -> Result<(), String> {
        let address = SocketAddr::from(([127, 0, 0, 1], port));
        let deadline = Instant::now() + STARTUP_TIMEOUT;
        while Instant::now() < deadline {
            if !self.is_active(generation) {
                return Err("managed runtime start was cancelled".to_owned());
            }
            if TcpStream::connect_timeout(&address, Duration::from_millis(200)).is_ok() {
                return Ok(());
            }
            if let Some(status) = self.child_status()? {
                return Err(format_exit("managed FastAPI exited during startup", status));
            }
            thread::sleep(POLL_INTERVAL);
        }
        Err(format!(
            "managed FastAPI did not open 127.0.0.1:{port} within {} seconds",
            STARTUP_TIMEOUT.as_secs()
        ))
    }

    fn monitor_child(&self, app: AppHandle, generation: u64, attempt: u8) {
        loop {
            if !self.is_active(generation) {
                return;
            }
            match self.child_status() {
                Ok(Some(status)) => {
                    self.kill_child();
                    if self.is_active(generation) {
                        self.retry_or_fail(
                            app,
                            generation,
                            attempt,
                            format_exit("managed FastAPI exited", status),
                        );
                    }
                    return;
                }
                Ok(None) => thread::sleep(POLL_INTERVAL),
                Err(error) => {
                    self.retry_or_fail(app, generation, attempt, error);
                    return;
                }
            }
        }
    }

    fn retry_or_fail(&self, app: AppHandle, generation: u64, attempt: u8, error: String) {
        self.kill_child();
        if !self.is_active(generation) {
            return;
        }
        self.append_log(generation, error.clone());
        if attempt < MAX_AUTOMATIC_RESTARTS {
            let next_attempt = attempt + 1;
            self.append_log(
                generation,
                format!("retrying managed FastAPI once ({next_attempt}/{MAX_AUTOMATIC_RESTARTS})"),
            );
            self.set_starting(next_attempt);
            self.emit_status(&app);
            thread::sleep(RESTART_DELAY);
            self.run_generation(app, generation, next_attempt);
            return;
        }

        self.set_error(attempt, error);
        self.emit_status(&app);
        self.inner.started.store(false, Ordering::Release);
    }

    fn child_status(&self) -> Result<Option<ExitStatus>, String> {
        let mut child_slot = lock(&self.inner.child);
        let Some(child) = child_slot.as_mut() else {
            return Ok(None);
        };
        child
            .try_wait()
            .map_err(|error| format!("couldn't inspect managed FastAPI: {error}"))
    }

    fn kill_child(&self) {
        let child = lock(&self.inner.child).take();
        if let Some(mut child) = child {
            let _ = child.kill();
            let _ = child.wait();
        }
    }

    fn is_active(&self, generation: u64) -> bool {
        !self.inner.shutdown.load(Ordering::Acquire)
            && self.inner.generation.load(Ordering::Acquire) == generation
    }

    fn set_starting(&self, attempt: u8) {
        let mut snapshot = lock(&self.inner.snapshot);
        snapshot.phase = RuntimePhase::Starting;
        snapshot.port = None;
        snapshot.access_token = None;
        snapshot.restart_attempts = attempt;
        snapshot.error = None;
    }

    fn set_ready(&self, port: u16) {
        let mut snapshot = lock(&self.inner.snapshot);
        snapshot.phase = RuntimePhase::Ready;
        snapshot.port = Some(port);
        snapshot.error = None;
    }

    fn set_error(&self, attempt: u8, error: String) {
        let mut snapshot = lock(&self.inner.snapshot);
        snapshot.phase = RuntimePhase::Error;
        snapshot.port = None;
        snapshot.access_token = None;
        snapshot.restart_attempts = attempt;
        snapshot.error = Some(error);
    }

    fn append_log(&self, generation: u64, line: String) {
        if !self.is_active(generation) {
            return;
        }
        let mut snapshot = lock(&self.inner.snapshot);
        // Re-check while holding the snapshot lock. Shutdown clears the token
        // under this same lock, so a late reader cannot append an unredacted
        // line after the endpoint has been invalidated.
        if !self.is_active(generation) {
            return;
        }
        let line = match snapshot.access_token.as_deref() {
            Some(token) => line.replace(token, "[redacted]"),
            None => line,
        };
        let line = line.chars().take(LOG_LINE_LIMIT).collect::<String>();
        if snapshot.logs.len() == LOG_LIMIT {
            snapshot.logs.pop_front();
        }
        snapshot.logs.push_back(line);
    }

    fn emit_status(&self, app: &AppHandle) {
        let _ = app.emit("runtime-status", self.status());
    }
}

struct BackendSpec {
    program: PathBuf,
    working_dir: PathBuf,
}

impl BackendSpec {
    fn discover(app: &AppHandle) -> Result<Self, String> {
        let working_dir = env::var_os("JINX_FASTAPI_WORKDIR")
            .map(PathBuf::from)
            .or_else(|| env::current_dir().ok())
            .unwrap_or_else(|| PathBuf::from("."));

        if let Some(program) = env::var_os("JINX_FASTAPI_EXECUTABLE") {
            return Ok(Self {
                program: PathBuf::from(program),
                working_dir,
            });
        }

        if cfg!(windows) {
            // Managed components belong in the per-user data area so an app
            // update can replace the shell without replacing runtime state.
            let runtime_dir = app
                .path()
                .app_data_dir()
                .map(|path| path.join("runtime"))
                .map_err(|error| format!("couldn't locate Jinx runtime data: {error}"))?;
            let managed_python = runtime_dir.join("python").join("python.exe");
            if managed_python.is_file() {
                let backend_dir = runtime_dir.join("backend");
                return Ok(Self {
                    program: managed_python,
                    working_dir: if backend_dir.is_dir() {
                        backend_dir
                    } else {
                        runtime_dir
                    },
                });
            }
            return Err(
                "managed Python runtime is not installed yet; open onboarding to continue"
                    .to_owned(),
            );
        }

        let local_python = working_dir.join("api").join(".venv").join("bin").join("python");
        if local_python.is_file() {
            return Ok(Self {
                program: local_python,
                working_dir,
            });
        }

        Ok(Self {
            program: PathBuf::from("python3"),
            working_dir,
        })
    }

    fn args(&self, port: u16) -> [PathBuf; 7] {
        [
            PathBuf::from("-m"),
            PathBuf::from("uvicorn"),
            PathBuf::from("api.main:app"),
            PathBuf::from("--host"),
            PathBuf::from("127.0.0.1"),
            PathBuf::from("--port"),
            PathBuf::from(port.to_string()),
        ]
    }
}

fn spawn_log_reader<R>(
    supervisor: RuntimeSupervisor,
    reader: R,
    label: &'static str,
    generation: u64,
) where
    R: Read + Send + 'static,
{
    let _ = thread::Builder::new()
        .name(format!("jinx-api-{label}-log"))
        .spawn(move || {
            for line in BufReader::new(reader).lines() {
                match line {
                    Ok(line) => supervisor.append_log(generation, format!("[{label}] {line}")),
                    Err(error) => {
                        supervisor.append_log(
                            generation,
                            format!("[{label}] log read failed: {error}"),
                        );
                        break;
                    }
                }
            }
        });
}

fn allocate_port() -> Result<u16, String> {
    let listener = TcpListener::bind(("127.0.0.1", 0))
        .map_err(|error| format!("couldn't reserve a loopback port: {error}"))?;
    listener
        .local_addr()
        .map(|address| address.port())
        .map_err(|error| format!("couldn't inspect the reserved loopback port: {error}"))
}

fn fresh_token() -> Result<String, String> {
    let mut bytes = [0_u8; 32];
    fill_random(&mut bytes)
        .map_err(|error| format!("couldn't create a runtime access token: {error}"))?;
    let mut token = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        token.push(char::from(b"0123456789abcdef"[(byte >> 4) as usize]));
        token.push(char::from(b"0123456789abcdef"[(byte & 0x0f) as usize]));
    }
    Ok(token)
}

fn format_exit(prefix: &str, status: ExitStatus) -> String {
    match status.code() {
        Some(code) => format!("{prefix} with exit code {code}"),
        None => format!("{prefix} without an exit code"),
    }
}

fn lock<'a, T>(mutex: &'a Mutex<T>) -> MutexGuard<'a, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}
