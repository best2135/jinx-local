use std::{
    collections::VecDeque,
    ffi::OsString,
    fs,
    io::{BufRead, BufReader, Read},
    net::{SocketAddr, TcpListener, TcpStream},
    path::{Component, Path, PathBuf},
    process::{Command, ExitStatus, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex, MutexGuard,
    },
    thread,
    time::{Duration, Instant},
};

use getrandom::fill as fill_random;
use serde::Serialize;
use tauri::{AppHandle, Emitter};

type DesktopAppHandle = AppHandle<tauri::Wry>;

use crate::{
    components::{
        AuditStatus, CapabilityInputs, ComponentName, ComponentSupervisor, ProcessTree,
        StagedComfyUi, StagedOllama, StagedRuntime,
    },
    credentials::{
        configured_hugging_face_reference, credential_read, managed_mcp_environment,
        CredentialSecret, MCP_CREDENTIALS_ENV,
    },
    manifest_download::VerifiedRuntimePaths,
    update::CatalogRuntimeConfig,
};

const STARTUP_TIMEOUT: Duration = Duration::from_secs(15);
const POLL_INTERVAL: Duration = Duration::from_millis(250);
const RESTART_DELAY: Duration = Duration::from_millis(500);
const MAX_AUTOMATIC_RESTARTS: u8 = 1;
const LOG_LIMIT: usize = 80;
const LOG_LINE_LIMIT: usize = 500;
const UNAVAILABLE_ENDPOINT: &str = "http://127.0.0.1:1";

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

/// Everything needed to launch FastAPI is derived from one verified runtime
/// manifest.  The access token remains per-launch state in `RuntimeSnapshot`;
/// component endpoints are read from the in-memory supervisor whenever the
/// backend is spawned or retried.
#[derive(Clone)]
pub(crate) struct RuntimeLaunch {
    backend: BackendSpec,
    components: ComponentSupervisor,
    library_path: PathBuf,
    comfy_models_dir: PathBuf,
    manifest_version: String,
    catalog: Option<CatalogRuntimeConfig>,
}

impl RuntimeLaunch {
    pub(crate) fn from_verified(
        paths: VerifiedRuntimePaths,
        components: ComponentSupervisor,
        library_path: PathBuf,
        models_root: PathBuf,
        catalog: Option<CatalogRuntimeConfig>,
    ) -> Result<(Self, StagedRuntime), String> {
        if !library_path.is_absolute() {
            return Err("the selected Jinx Library path must be absolute".to_owned());
        }
        if !models_root.is_absolute() {
            return Err("managed model storage path must be absolute".to_owned());
        }

        let backend = BackendSpec::from_verified(&paths)?;
        let ollama_models_dir = managed_data_directory(&models_root.join("ollama"))?;
        let comfy_models_dir = managed_data_directory(&models_root.join("comfyui"))?;
        let ollama = StagedOllama::new_with_models_dir(
            &paths.ollama_root,
            &paths.ollama_executable,
            &paths.ollama_working_dir,
            paths.ollama_version.clone(),
            audit_status(&paths.ollama_audit_status),
            true,
            Some(ollama_models_dir),
        )
        .map_err(|error| format!("verified Ollama runtime is invalid: {error}"))?;
        let comfyui = StagedComfyUi::new_with_models_dir(
            &paths.comfyui_root,
            &paths.comfyui_python,
            &paths.comfyui_entrypoint,
            &paths.comfyui_working_dir,
            paths.comfyui_version.clone(),
            audit_status(&paths.comfyui_audit_status),
            true,
            Some(comfy_models_dir.clone()),
        )
        .map_err(|error| format!("verified ComfyUI runtime is invalid: {error}"))?;
        let staged = StagedRuntime::new(
            Some(ollama),
            Some(comfyui),
            CapabilityInputs {
                backend_available: true,
                video_artifact_available: paths.video_artifact_available,
                video_audited: paths.video_audited,
                hardware_compatible: paths.hardware_compatible,
            },
        );

        Ok((
            Self {
                backend,
                components,
                library_path,
                comfy_models_dir,
                manifest_version: paths.runtime_version,
                catalog,
            },
            staged,
        ))
    }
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
    child: Mutex<Option<ManagedRuntimeChild>>,
    /// Native-only copies of credentials injected into the managed child. They
    /// are used solely to redact child output and are cleared with each
    /// secret's zeroizing `Drop`; they are never part of `RuntimeStatus` or any
    /// serialized DTO.
    credential_secrets: Mutex<Vec<CredentialSecret>>,
    launch: Mutex<Option<RuntimeLaunch>>,
    lifecycle: Mutex<()>,
    generation: AtomicU64,
    started: AtomicBool,
    shutdown: AtomicBool,
}

/// A backend process is owned by exactly one lifecycle generation. Keeping
/// the generation beside the Job Object prevents a stale monitor from
/// killing a replacement process after restart.
struct ManagedRuntimeChild {
    generation: u64,
    tree: ProcessTree,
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
                credential_secrets: Mutex::new(Vec::new()),
                launch: Mutex::new(None),
                lifecycle: Mutex::new(()),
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
            base_url: snapshot.port.map(|port| format!("http://127.0.0.1:{port}")),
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

    pub(crate) fn start(&self, app: DesktopAppHandle, launch: RuntimeLaunch) {
        let _ = self.start_for_lifecycle(app, launch);
    }

    /// Start one backend generation and return its ownership token.
    ///
    /// A stale lifecycle worker may finish after an explicit restart has
    /// already started a newer backend. Returning `None` when this supervisor
    /// was already running lets that stale worker avoid shutting down the new
    /// generation. The lifecycle mutex makes the ownership check and startup
    /// atomic with generation-aware shutdown.
    pub(crate) fn start_for_lifecycle(
        &self,
        app: DesktopAppHandle,
        launch: RuntimeLaunch,
    ) -> Option<u64> {
        let _lifecycle = lock(&self.inner.lifecycle);
        if self.inner.started.swap(true, Ordering::AcqRel) {
            return None;
        }

        self.inner.shutdown.store(false, Ordering::Release);
        *lock(&self.inner.launch) = Some(launch);
        let generation = self.inner.generation.fetch_add(1, Ordering::AcqRel) + 1;
        self.set_starting(0);
        self.emit_status(&app);

        let supervisor = self.clone();
        if thread::Builder::new()
            .name("jinx-api-start".to_owned())
            .spawn(move || supervisor.run_generation(app, generation, 0))
            .is_err()
        {
            self.inner.started.store(false, Ordering::Release);
            *lock(&self.inner.launch) = None;
            self.set_error(0, "couldn't start the managed runtime thread".to_owned());
        }
        Some(generation)
    }

    /// Publish a startup failure only while the backend is idle. A cancelled
    /// lifecycle worker can finish after a newer worker has already started a
    /// backend; in that case it must not invalidate the newer child.
    pub(crate) fn fail_startup_if_idle(&self, app: &DesktopAppHandle, error: String) -> bool {
        let _lifecycle = lock(&self.inner.lifecycle);
        if self.inner.started.load(Ordering::Acquire) {
            return false;
        }
        self.fail_startup_locked(app, error);
        true
    }

    fn fail_startup_locked(&self, app: &DesktopAppHandle, error: String) {
        self.inner.generation.fetch_add(1, Ordering::AcqRel);
        self.inner.started.store(false, Ordering::Release);
        self.kill_child(None);
        *lock(&self.inner.launch) = None;
        self.set_error(0, error);
        self.emit_status(app);
    }

    pub(crate) fn shutdown(&self) {
        let _lifecycle = lock(&self.inner.lifecycle);
        self.shutdown_locked();
    }

    /// Shut down only the generation owned by one lifecycle worker. This
    /// prevents a worker cancelled during restart from killing a newer backend
    /// that has already claimed the supervisor.
    pub(crate) fn shutdown_if_generation(&self, generation: u64) -> bool {
        let _lifecycle = lock(&self.inner.lifecycle);
        if self.inner.generation.load(Ordering::Acquire) != generation {
            return false;
        }
        self.shutdown_locked();
        true
    }

    fn shutdown_locked(&self) {
        self.inner.shutdown.store(true, Ordering::Release);
        self.inner.generation.fetch_add(1, Ordering::AcqRel);
        self.inner.started.store(false, Ordering::Release);
        self.kill_child(None);
        *lock(&self.inner.launch) = None;
        {
            let mut snapshot = lock(&self.inner.snapshot);
            snapshot.phase = RuntimePhase::Stopped;
            snapshot.port = None;
            snapshot.access_token = None;
            snapshot.error = None;
        }
        self.replace_credential_secrets(Vec::new());
    }

    fn run_generation(&self, app: DesktopAppHandle, generation: u64, attempt: u8) {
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
            self.kill_child(Some(generation));
            return;
        }

        self.set_ready(port);
        self.emit_status(&app);
        self.monitor_child(app, generation, attempt);
    }

    fn spawn_api(&self, app: &DesktopAppHandle, generation: u64) -> Result<u16, String> {
        let port = allocate_port()?;
        let token = fresh_token()?;
        let launch = lock(&self.inner.launch)
            .clone()
            .ok_or_else(|| "verified managed runtime launch is unavailable".to_owned())?;
        launch.backend.verify_current()?;
        let spec = &launch.backend;
        // Read opaque references on every generation. Missing, deleted,
        // unsupported, or malformed credentials fail closed: FastAPI simply
        // starts without the corresponding optional credential environment.
        let hf_secret = credential_read(&configured_hugging_face_reference())
            .ok()
            .filter(|secret| secret.as_env_value().is_some());
        // MCP references are opaque in SQLite and are resolved only by the
        // native credential store at managed-runtime launch. FastAPI receives
        // this bounded process-only handoff and selects one value per request.
        let mcp_environment = managed_mcp_environment();
        let ollama_url = launch
            .components
            .endpoint(ComponentName::Ollama)
            .map(|endpoint| endpoint.base_url)
            .unwrap_or_else(|| UNAVAILABLE_ENDPOINT.to_owned());
        let comfyui_url = launch
            .components
            .endpoint(ComponentName::ComfyUi)
            .map(|endpoint| endpoint.base_url)
            .unwrap_or_else(|| UNAVAILABLE_ENDPOINT.to_owned());

        let mut command = Command::new(&spec.program);
        command
            .args(spec.args(port))
            .current_dir(&spec.working_dir)
            // FastAPI receives only the desktop contract. In particular, it
            // must not inherit a developer's ambient Ollama/ComfyUI URLs,
            // proxy, credentials, or PATH-based runtime configuration.
            .env_clear();
        for (key, value) in compose_api_environment(
            &token,
            &launch.manifest_version,
            &launch.library_path,
            &launch.comfy_models_dir,
            &ollama_url,
            &comfyui_url,
            launch.catalog.as_ref(),
            mcp_environment.mcp_json.as_deref(),
        ) {
            command.env(key, value);
        }
        if let Some(secret) = hf_secret.as_ref().and_then(CredentialSecret::as_env_value) {
            command.env("JINX_DESKTOP_HF_TOKEN", secret);
        }
        if let Some(path) = native_dll_search_path(&spec.root, &spec.program, &spec.working_dir)? {
            command.env("PATH", path);
        }
        command.stdout(Stdio::piped()).stderr(Stdio::piped());

        let mut child = command
            .spawn()
            .map_err(|error| format!("couldn't launch managed FastAPI: {error}"))?;
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let tree = ProcessTree::attach(child)
            .map_err(|error| format!("couldn't attach managed FastAPI process tree: {error}"))?;

        if !self.is_active(generation) {
            tree.stop();
            return Err("managed runtime start was cancelled".to_owned());
        }

        {
            // Keep the child and endpoint update under the same lock order
            // used by shutdown. This closes the race where an exit arrives
            // between checking is_active and storing the child.
            let mut child_slot = lock(&self.inner.child);
            if !self.is_active(generation) {
                drop(child_slot);
                tree.stop();
                return Err("managed runtime start was cancelled".to_owned());
            }
            *child_slot = Some(ManagedRuntimeChild { generation, tree });
            let mut snapshot = lock(&self.inner.snapshot);
            snapshot.port = Some(port);
            snapshot.access_token = Some(token);
            snapshot.error = None;
        }
        let mut credential_secrets = mcp_environment.secrets;
        if let Some(secret) = hf_secret {
            credential_secrets.push(secret);
        }
        self.replace_credential_secrets(credential_secrets);
        self.append_log(
            generation,
            format!("starting managed FastAPI on loopback port {port}"),
        );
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
            if let Some(status) = self.child_status(generation)? {
                return Err(format_exit("managed FastAPI exited during startup", status));
            }
            thread::sleep(POLL_INTERVAL);
        }
        Err(format!(
            "managed FastAPI did not open 127.0.0.1:{port} within {} seconds",
            STARTUP_TIMEOUT.as_secs()
        ))
    }

    fn monitor_child(&self, app: DesktopAppHandle, generation: u64, attempt: u8) {
        loop {
            if !self.is_active(generation) {
                return;
            }
            match self.child_status(generation) {
                Ok(Some(status)) => {
                    self.kill_child(Some(generation));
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

    fn retry_or_fail(&self, app: DesktopAppHandle, generation: u64, attempt: u8, error: String) {
        self.kill_child(Some(generation));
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

    fn child_status(&self, generation: u64) -> Result<Option<ExitStatus>, String> {
        let mut child_slot = lock(&self.inner.child);
        let Some(child) = child_slot.as_mut() else {
            return Ok(None);
        };
        if !owns_generation(child.generation, Some(generation)) {
            return Ok(None);
        }
        child.tree.try_wait()
    }

    fn kill_child(&self, generation: Option<u64>) {
        let child = {
            let mut child_slot = lock(&self.inner.child);
            if child_slot
                .as_ref()
                .is_some_and(|child| !owns_generation(child.generation, generation))
            {
                None
            } else {
                child_slot.take()
            }
        };
        if let Some(child) = child {
            child.tree.stop();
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
        // Retire this generation before clearing its native credential copies.
        // Late child-output readers then fail the second `is_active` check and
        // cannot append a line after redaction state has been released.
        self.inner.generation.fetch_add(1, Ordering::AcqRel);
        let error = {
            let credentials = lock(&self.inner.credential_secrets);
            redact_credentials(error, &credentials)
        };
        {
            let mut snapshot = lock(&self.inner.snapshot);
            snapshot.phase = RuntimePhase::Error;
            snapshot.port = None;
            snapshot.access_token = None;
            snapshot.restart_attempts = attempt;
            snapshot.error = Some(error);
        }
        self.replace_credential_secrets(Vec::new());
    }

    fn append_log(&self, generation: u64, line: String) {
        if !self.is_active(generation) {
            return;
        }
        // Keep the native credential lock first, then the status lock. Shutdown
        // invalidates the generation before clearing either value, so a late
        // reader cannot append an unredacted line after the endpoint is gone.
        let credentials = lock(&self.inner.credential_secrets);
        let line = redact_credentials(line, &credentials);
        let mut snapshot = lock(&self.inner.snapshot);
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

    fn emit_status(&self, app: &DesktopAppHandle) {
        let _ = app.emit("runtime-status", self.status());
    }

    fn replace_credential_secrets(&self, secrets: Vec<CredentialSecret>) {
        *lock(&self.inner.credential_secrets) = secrets;
    }
}

fn redact_credentials(mut value: String, secrets: &[CredentialSecret]) -> String {
    let mut values = secrets
        .iter()
        .filter_map(CredentialSecret::as_env_value)
        .collect::<Vec<_>>();
    // Redact longer values first so one credential that is a prefix of another
    // cannot leave the suffix of the longer value in a log or error message.
    values.sort_unstable_by_key(|secret| std::cmp::Reverse(secret.len()));
    for secret in values {
        value = value.replace(secret, "[redacted]");
    }
    value
}

fn compose_api_environment(
    token: &str,
    manifest_version: &str,
    library_path: &Path,
    comfy_models_dir: &Path,
    ollama_url: &str,
    comfyui_url: &str,
    catalog: Option<&CatalogRuntimeConfig>,
    mcp_credentials_json: Option<&str>,
) -> Vec<(String, String)> {
    let mut environment = vec![
        ("API_SHARED_SECRET".to_owned(), token.to_owned()),
        ("JINX_DESKTOP_RUNTIME".to_owned(), "1".to_owned()),
        // The static Tauri document uses the canonical Tauri origin; the
        // loopback Vite origin is only for local desktop development. Keep
        // the allow-list narrow and pass the desktop contract versions to
        // the child so the browser can fail closed on mismatched files.
        (
            "WEB_ORIGIN".to_owned(),
            "http://tauri.localhost,tauri://localhost,http://127.0.0.1:5173".to_owned(),
        ),
        (
            "JINX_API_VERSION".to_owned(),
            env!("CARGO_PKG_VERSION").to_owned(),
        ),
        (
            "JINX_RUNTIME_MANIFEST_VERSION".to_owned(),
            manifest_version.to_owned(),
        ),
        (
            "JINX_LIBRARY_PATH".to_owned(),
            library_path.to_string_lossy().into_owned(),
        ),
        ("LOCAL_LLM_URL".to_owned(), ollama_url.to_owned()),
        ("COMFYUI_URL".to_owned(), comfyui_url.to_owned()),
        (
            "COMFYUI_MODELS_DIR".to_owned(),
            comfy_models_dir.to_string_lossy().into_owned(),
        ),
        ("PYTHONUNBUFFERED".to_owned(), "1".to_owned()),
    ];
    if let Some(catalog) = catalog {
        environment.extend([
            (
                "JINX_MODEL_CATALOG_PATH".to_owned(),
                catalog.path.to_string_lossy().into_owned(),
            ),
            (
                "JINX_MODEL_CATALOG_PUBLIC_KEY".to_owned(),
                catalog.public_key_path.to_string_lossy().into_owned(),
            ),
            (
                "JINX_MODEL_CATALOG_KEY_ID".to_owned(),
                catalog.key_id.clone(),
            ),
            (
                "JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT".to_owned(),
                if catalog.allow_development { "1" } else { "0" }.to_owned(),
            ),
        ]);
    }
    if let Some(credentials) = mcp_credentials_json {
        // This is a private native-to-child handoff, not a serialized API or
        // webview DTO. FastAPI consumes it only to build the required MCP
        // Authorization header for a configured opaque reference.
        environment.push((MCP_CREDENTIALS_ENV.to_owned(), credentials.to_owned()));
    }
    environment
}

fn owns_generation(child_generation: u64, expected_generation: Option<u64>) -> bool {
    expected_generation.map_or(true, |expected| expected == child_generation)
}

#[derive(Clone)]
struct BackendSpec {
    root: PathBuf,
    program: PathBuf,
    working_dir: PathBuf,
}

impl BackendSpec {
    fn from_verified(paths: &VerifiedRuntimePaths) -> Result<Self, String> {
        let root = verified_directory(&paths.backend_root, "backend runtime root")?;
        let program = verified_file(&root, &paths.backend_python, "backend Python")?;
        let working_dir =
            verified_directory(&paths.backend_working_dir, "backend working directory")?;
        if !is_descendant(&root, &working_dir) {
            return Err(
                "verified backend working directory is outside the managed runtime".to_owned(),
            );
        }
        Ok(Self {
            root,
            program,
            working_dir,
        })
    }

    fn verify_current(&self) -> Result<(), String> {
        let root = verified_directory(&self.root, "backend runtime root")?;
        let program = verified_file(&root, &self.program, "backend Python")?;
        let working_dir = verified_directory(&self.working_dir, "backend working directory")?;
        if !is_descendant(&root, &working_dir) {
            return Err(
                "verified backend working directory is outside the managed runtime".to_owned(),
            );
        }
        if root != self.root || program != self.program || working_dir != self.working_dir {
            return Err("verified backend runtime paths changed after staging".to_owned());
        }
        Ok(())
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

fn native_dll_search_path(
    root: &Path,
    program: &Path,
    working_dir: &Path,
) -> Result<Option<OsString>, String> {
    #[cfg(not(windows))]
    {
        let _ = (root, program, working_dir);
        return Ok(None);
    }

    #[cfg(windows)]
    {
        let python_root = root.join("python");
        let candidates = [
            root.to_path_buf(),
            program.parent().unwrap_or(root).to_path_buf(),
            working_dir.to_path_buf(),
            python_root.clone(),
            python_root.join("DLLs"),
            python_root
                .join("Lib")
                .join("site-packages")
                .join("torch")
                .join("lib"),
            python_root
                .join("Lib")
                .join("site-packages")
                .join("nvidia")
                .join("cublas")
                .join("bin"),
            python_root
                .join("Lib")
                .join("site-packages")
                .join("nvidia")
                .join("cuda_runtime")
                .join("bin"),
            python_root
                .join("Lib")
                .join("site-packages")
                .join("nvidia")
                .join("cudnn")
                .join("bin"),
        ];
        let mut directories = Vec::new();
        for candidate in candidates {
            if !candidate.is_absolute() || path_has_symlink(&candidate)? {
                return Err("managed native DLL directory must be absolute and real".to_owned());
            }
            let metadata = match fs::symlink_metadata(&candidate) {
                Ok(metadata) => metadata,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
                Err(error) => {
                    return Err(format!(
                        "could not inspect managed native DLL directory: {error}"
                    ))
                }
            };
            if !metadata.is_dir() {
                return Err("managed native DLL path is not a directory".to_owned());
            }
            let canonical = fs::canonicalize(&candidate).map_err(|error| {
                format!("could not canonicalize managed native DLL directory: {error}")
            })?;
            if !is_descendant(root, &canonical) {
                return Err(
                    "managed native DLL directory is outside the verified runtime".to_owned(),
                );
            }
            if !directories.iter().any(|existing| existing == &canonical) {
                directories.push(canonical);
            }
        }
        std::env::join_paths(directories)
            .map(Some)
            .map_err(|_| "managed native DLL path contains an invalid value".to_owned())
    }
}

fn audit_status(value: &str) -> AuditStatus {
    match value {
        "audited" => AuditStatus::Audited,
        "example-only" => AuditStatus::ExampleOnly,
        _ => AuditStatus::Unavailable,
    }
}

fn managed_data_directory(path: &Path) -> Result<PathBuf, String> {
    fs::create_dir_all(path)
        .map_err(|error| format!("could not create managed model directory: {error}"))?;
    let metadata = fs::symlink_metadata(path)
        .map_err(|error| format!("could not inspect managed model directory: {error}"))?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err("managed model directory must be a real directory".to_owned());
    }
    fs::canonicalize(path)
        .map_err(|error| format!("could not canonicalize managed model directory: {error}"))
}

fn verified_directory(path: &Path, label: &str) -> Result<PathBuf, String> {
    if !path.is_absolute() || path_has_symlink(path)? {
        return Err(format!(
            "verified {label} must be an absolute, real directory"
        ));
    }
    let metadata = fs::symlink_metadata(path)
        .map_err(|error| format!("could not inspect verified {label}: {error}"))?;
    if !metadata.is_dir() {
        return Err(format!("verified {label} is not a directory"));
    }
    fs::canonicalize(path)
        .map_err(|error| format!("could not canonicalize verified {label}: {error}"))
}

fn verified_file(root: &Path, path: &Path, label: &str) -> Result<PathBuf, String> {
    if !path.is_absolute() || path_has_symlink(path)? {
        return Err(format!("verified {label} must be an absolute, real file"));
    }
    let metadata = fs::symlink_metadata(path)
        .map_err(|error| format!("could not inspect verified {label}: {error}"))?;
    if !metadata.is_file() {
        return Err(format!("verified {label} is not a regular file"));
    }
    let canonical = fs::canonicalize(path)
        .map_err(|error| format!("could not canonicalize verified {label}: {error}"))?;
    if !is_descendant(root, &canonical) {
        return Err(format!("verified {label} is outside the managed runtime"));
    }
    Ok(canonical)
}

fn path_has_symlink(path: &Path) -> Result<bool, String> {
    let mut current = PathBuf::new();
    for component in path.components() {
        match component {
            Component::Prefix(_) | Component::RootDir => {
                current.push(Path::new(component.as_os_str()))
            }
            Component::CurDir => {}
            Component::ParentDir => current.push(Path::new(component.as_os_str())),
            Component::Normal(value) => current.push(Path::new(value)),
        }
        match fs::symlink_metadata(&current) {
            Ok(metadata) if metadata.file_type().is_symlink() => return Ok(true),
            Ok(_) => {}
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(false),
            Err(error) => return Err(format!("could not inspect verified runtime path: {error}")),
        }
    }
    Ok(false)
}

fn is_descendant(root: &Path, path: &Path) -> bool {
    #[cfg(windows)]
    {
        let normalize = |candidate: &Path| {
            candidate
                .to_string_lossy()
                .replace('\\', "/")
                .trim_end_matches('/')
                .to_ascii_lowercase()
        };
        let root = normalize(root);
        let path = normalize(path);
        path == root || path.starts_with(&(root + "/"))
    }
    #[cfg(not(windows))]
    {
        path == root || path.strip_prefix(root).is_ok()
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
                        supervisor
                            .append_log(generation, format!("[{label}] log read failed: {error}"));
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

#[cfg(test)]
mod tests {
    use super::*;

    fn value(environment: &[(String, String)], key: &str) -> String {
        environment
            .iter()
            .find(|(candidate, _)| candidate == key)
            .map(|(_, value)| value.clone())
            .unwrap_or_default()
    }

    #[test]
    fn api_environment_propagates_canonical_library_and_managed_endpoints() {
        let environment = compose_api_environment(
            "fresh-token",
            "2026.08.0",
            Path::new("C:\\Users\\demo\\Jinx Library"),
            Path::new("C:\\Users\\demo\\AppData\\Local\\Jinx\\models\\comfyui"),
            "http://127.0.0.1:41001",
            "http://127.0.0.1:41002",
            None,
            None,
        );
        assert_eq!(value(&environment, "API_SHARED_SECRET"), "fresh-token");
        assert_eq!(
            value(&environment, "JINX_LIBRARY_PATH"),
            "C:\\Users\\demo\\Jinx Library"
        );
        assert_eq!(
            value(&environment, "LOCAL_LLM_URL"),
            "http://127.0.0.1:41001"
        );
        assert_eq!(value(&environment, "COMFYUI_URL"), "http://127.0.0.1:41002");
        assert_eq!(
            value(&environment, "JINX_RUNTIME_MANIFEST_VERSION"),
            "2026.08.0"
        );
        assert!(!environment.iter().any(|(key, _)| key == "PATH"));
    }

    #[test]
    fn unavailable_components_use_loopback_sentinel_instead_of_global_defaults() {
        let environment = compose_api_environment(
            "token",
            "2026.08.0",
            Path::new("C:\\Library"),
            Path::new("C:\\models"),
            UNAVAILABLE_ENDPOINT,
            UNAVAILABLE_ENDPOINT,
            None,
            None,
        );
        assert_eq!(value(&environment, "LOCAL_LLM_URL"), UNAVAILABLE_ENDPOINT);
        assert_eq!(value(&environment, "COMFYUI_URL"), UNAVAILABLE_ENDPOINT);
    }

    #[test]
    fn api_environment_injects_only_verified_catalog_configuration() {
        let catalog = CatalogRuntimeConfig {
            path: PathBuf::from(
                "C:\\Users\\demo\\AppData\\Local\\Jinx\\updates\\staged\\release\\catalog.json",
            ),
            public_key_path: PathBuf::from(
                "C:\\Users\\demo\\AppData\\Local\\Jinx\\updates\\catalog-public-key.bin",
            ),
            key_id: "catalog-2026".to_owned(),
            allow_development: false,
        };
        let environment = compose_api_environment(
            "token",
            "2026.08.0",
            Path::new("C:\\Library"),
            Path::new("C:\\models"),
            UNAVAILABLE_ENDPOINT,
            UNAVAILABLE_ENDPOINT,
            Some(&catalog),
            None,
        );
        assert_eq!(
            value(&environment, "JINX_MODEL_CATALOG_PATH"),
            catalog.path.to_string_lossy().to_string()
        );
        assert_eq!(
            value(&environment, "JINX_MODEL_CATALOG_PUBLIC_KEY"),
            catalog.public_key_path.to_string_lossy().to_string()
        );
        assert_eq!(
            value(&environment, "JINX_MODEL_CATALOG_KEY_ID"),
            "catalog-2026"
        );
        assert_eq!(
            value(&environment, "JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT"),
            "0"
        );
    }

    #[test]
    fn api_environment_handoffs_mcp_credentials_only_to_the_child_process() {
        let environment = compose_api_environment(
            "token",
            "2026.08.0",
            Path::new("C:\\Library"),
            Path::new("C:\\models"),
            UNAVAILABLE_ENDPOINT,
            UNAVAILABLE_ENDPOINT,
            None,
            Some(r#"{"docs":"mcp-secret"}"#),
        );
        assert_eq!(
            value(&environment, MCP_CREDENTIALS_ENV),
            r#"{"docs":"mcp-secret"}"#
        );
    }

    #[test]
    fn runtime_redaction_covers_all_injected_credentials_and_longer_prefixes() {
        let secrets = vec![
            CredentialSecret::new(b"mcp-secret".to_vec()),
            CredentialSecret::new(b"mcp-secret-longer".to_vec()),
        ];
        let redacted = redact_credentials(
            "MCP mcp-secret-longer and mcp-secret appeared in output".to_owned(),
            &secrets,
        );
        assert_eq!(redacted, "MCP [redacted] and [redacted] appeared in output");
        assert!(!redacted.contains("mcp-secret"));
    }

    #[test]
    fn runtime_status_serialization_never_exposes_injected_credentials() {
        let supervisor = RuntimeSupervisor::default();
        supervisor
            .replace_credential_secrets(vec![CredentialSecret::new(b"mcp-status-secret".to_vec())]);
        supervisor.set_error(0, "MCP Authorization: Bearer mcp-status-secret".to_owned());

        let status = supervisor.status();
        assert_eq!(
            status.error.as_deref(),
            Some("MCP Authorization: Bearer [redacted]")
        );
        assert!(!serde_json::to_string(&status)
            .expect("runtime status JSON")
            .contains("mcp-status-secret"));
    }

    #[test]
    fn backend_restart_budget_is_one() {
        assert_eq!(MAX_AUTOMATIC_RESTARTS, 1);
    }

    #[test]
    fn stale_generation_cannot_take_a_replacement_backend() {
        assert!(owns_generation(7, Some(7)));
        assert!(!owns_generation(7, Some(8)));
        assert!(owns_generation(7, None));
    }
}
