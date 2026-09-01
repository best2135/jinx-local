//! Managed Ollama and ComfyUI process supervision.
//!
//! The module is deliberately independent of Tauri commands and the backend
//! supervisor.  The parent supplies a [`StagedRuntime`] only after the signed
//! manifest/staging seam has verified and extracted its artifacts.  In return,
//! callers get a small status interface, loopback endpoints, capability
//! gating, and an ordered shutdown operation.  No global installation is ever
//! discovered or used.

use std::{
    collections::VecDeque,
    ffi::OsString,
    net::TcpListener,
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex,
    },
    thread,
    time::Duration,
};

use serde::Serialize;

mod health;
mod process;
mod process_job;

pub(crate) use process_job::ProcessTree;

use health::wait_until_healthy;
use process::{
    append_bounded_log, lock, spawn_child, validate_staged_directory, LogSink, ManagedChild,
    ProcessSpec, StagedFile,
};

const MAX_AUTOMATIC_RESTARTS: u8 = 1;
const DEFAULT_STARTUP_TIMEOUT: Duration = Duration::from_secs(15);
const DEFAULT_HEALTH_POLL_INTERVAL: Duration = Duration::from_millis(250);
const DEFAULT_REQUEST_TIMEOUT: Duration = Duration::from_millis(400);
const DEFAULT_RESTART_DELAY: Duration = Duration::from_millis(500);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) enum ComponentName {
    Ollama,
    ComfyUi,
}

impl ComponentName {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Ollama => "ollama",
            Self::ComfyUi => "comfyui",
        }
    }

    fn index(self) -> usize {
        match self {
            Self::Ollama => 0,
            Self::ComfyUi => 1,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum AuditStatus {
    Audited,
    ExampleOnly,
    Unavailable,
}

impl AuditStatus {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Audited => "audited",
            Self::ExampleOnly => "example-only",
            Self::Unavailable => "unavailable",
        }
    }

    fn launchable(self) -> bool {
        matches!(self, Self::Audited)
    }
}

#[derive(Debug, Clone)]
pub(crate) struct ComponentError(String);

impl ComponentError {
    fn new(message: impl Into<String>) -> Self {
        Self(message.into())
    }
}

impl std::fmt::Display for ComponentError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str(&self.0)
    }
}

impl std::error::Error for ComponentError {}

/// Flags supplied by the manifest/compatibility and hardware probes.
///
/// Defaults are fail-closed.  A caller must explicitly establish that the
/// backend, ComfyUI hardware, and audited video runtime are available before
/// those capabilities can be reported as supported.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct CapabilityInputs {
    pub(crate) backend_available: bool,
    pub(crate) video_artifact_available: bool,
    pub(crate) video_audited: bool,
    pub(crate) hardware_compatible: bool,
}

/// Explicitly staged Ollama executable and optional model storage location.
#[derive(Debug, Clone)]
pub(crate) struct StagedOllama {
    executable: StagedFile,
    working_dir: PathBuf,
    version: String,
    audit: AuditStatus,
    models_dir: Option<PathBuf>,
}

impl StagedOllama {
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn new(
        root: impl AsRef<Path>,
        executable: impl AsRef<Path>,
        working_dir: impl AsRef<Path>,
        version: impl Into<String>,
        audit: AuditStatus,
        verified: bool,
        models_dir: Option<PathBuf>,
    ) -> Result<Self, ComponentError> {
        Self::new_with_models_dir(
            root,
            executable,
            working_dir,
            version,
            audit,
            verified,
            models_dir,
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub(crate) fn new_with_models_dir(
        root: impl AsRef<Path>,
        executable: impl AsRef<Path>,
        working_dir: impl AsRef<Path>,
        version: impl Into<String>,
        audit: AuditStatus,
        verified: bool,
        models_dir: Option<PathBuf>,
    ) -> Result<Self, ComponentError> {
        let root = root.as_ref().to_path_buf();
        let working_dir = validate_staged_directory(&root, working_dir.as_ref())?;
        let executable = StagedFile::new(root, executable, verified)?;
        validate_data_directory(models_dir.as_deref())?;
        Ok(Self {
            executable,
            working_dir,
            version: version.into(),
            audit,
            models_dir,
        })
    }

    pub(crate) fn version(&self) -> &str {
        &self.version
    }

    pub(crate) fn audit(&self) -> AuditStatus {
        self.audit
    }
}

/// Explicitly staged ComfyUI Python runtime and entrypoint.
#[derive(Debug, Clone)]
pub(crate) struct StagedComfyUi {
    python: StagedFile,
    entrypoint: StagedFile,
    working_dir: PathBuf,
    version: String,
    audit: AuditStatus,
    models_dir: Option<PathBuf>,
}

impl StagedComfyUi {
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn new(
        root: impl AsRef<Path>,
        python: impl AsRef<Path>,
        entrypoint: impl AsRef<Path>,
        working_dir: impl AsRef<Path>,
        version: impl Into<String>,
        audit: AuditStatus,
        verified: bool,
    ) -> Result<Self, ComponentError> {
        Self::new_with_models_dir(
            root,
            python,
            entrypoint,
            working_dir,
            version,
            audit,
            verified,
            None,
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub(crate) fn new_with_models_dir(
        root: impl AsRef<Path>,
        python: impl AsRef<Path>,
        entrypoint: impl AsRef<Path>,
        working_dir: impl AsRef<Path>,
        version: impl Into<String>,
        audit: AuditStatus,
        verified: bool,
        models_dir: Option<PathBuf>,
    ) -> Result<Self, ComponentError> {
        let root = root.as_ref().to_path_buf();
        let working_dir = validate_staged_directory(&root, working_dir.as_ref())?;
        let python = StagedFile::new(root.clone(), python, verified)?;
        let entrypoint = StagedFile::new(root, entrypoint, verified)?;
        validate_data_directory(models_dir.as_deref())?;
        Ok(Self {
            python,
            entrypoint,
            working_dir,
            version: version.into(),
            audit,
            models_dir,
        })
    }

    pub(crate) fn version(&self) -> &str {
        &self.version
    }

    pub(crate) fn audit(&self) -> AuditStatus {
        self.audit
    }
}

/// The only input accepted by [`ComponentSupervisor::start`].
#[derive(Debug, Clone)]
pub(crate) struct StagedRuntime {
    pub(crate) ollama: Option<StagedOllama>,
    pub(crate) comfyui: Option<StagedComfyUi>,
    pub(crate) capabilities: CapabilityInputs,
}

impl StagedRuntime {
    pub(crate) fn new(
        ollama: Option<StagedOllama>,
        comfyui: Option<StagedComfyUi>,
        capabilities: CapabilityInputs,
    ) -> Self {
        Self {
            ollama,
            comfyui,
            capabilities,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ComponentPhase {
    Stopped,
    Starting,
    Ready,
    Restarting,
    Failed,
    Unavailable,
}

impl ComponentPhase {
    fn as_str(self) -> &'static str {
        match self {
            Self::Stopped => "stopped",
            Self::Starting => "starting",
            Self::Ready => "ready",
            Self::Restarting => "restarting",
            Self::Failed => "failed",
            Self::Unavailable => "unavailable",
        }
    }
}

#[derive(Debug, Clone)]
struct ComponentSnapshot {
    phase: ComponentPhase,
    port: Option<u16>,
    version: Option<String>,
    healthy: bool,
    restart_attempts: u8,
    error: Option<String>,
    logs: VecDeque<String>,
}

impl Default for ComponentSnapshot {
    fn default() -> Self {
        Self {
            phase: ComponentPhase::Stopped,
            port: None,
            version: None,
            healthy: false,
            restart_attempts: 0,
            error: None,
            logs: VecDeque::new(),
        }
    }
}

struct ComponentSlot {
    name: ComponentName,
    snapshot: Mutex<ComponentSnapshot>,
    child: Mutex<Option<Arc<ManagedChild>>>,
}

impl ComponentSlot {
    fn new(name: ComponentName) -> Self {
        Self {
            name,
            snapshot: Mutex::new(ComponentSnapshot::default()),
            child: Mutex::new(None),
        }
    }

    fn reset(&self, version: Option<String>) {
        let mut snapshot = lock(&self.snapshot);
        snapshot.phase = ComponentPhase::Stopped;
        snapshot.port = None;
        snapshot.version = version;
        snapshot.healthy = false;
        snapshot.restart_attempts = 0;
        snapshot.error = None;
        // Keep the tail across an explicit restart so Diagnostics can explain
        // why the previous attempt failed.
    }
}

#[derive(Debug, Clone, Copy)]
pub(crate) struct HealthConfig {
    pub(crate) startup_timeout: Duration,
    pub(crate) poll_interval: Duration,
    pub(crate) request_timeout: Duration,
}

impl Default for HealthConfig {
    fn default() -> Self {
        Self {
            startup_timeout: DEFAULT_STARTUP_TIMEOUT,
            poll_interval: DEFAULT_HEALTH_POLL_INTERVAL,
            request_timeout: DEFAULT_REQUEST_TIMEOUT,
        }
    }
}

#[derive(Debug, Clone)]
pub(crate) struct SupervisorConfig {
    pub(crate) health: HealthConfig,
    pub(crate) restart_delay: Duration,
    pub(crate) health_token: Option<String>,
}

impl Default for SupervisorConfig {
    fn default() -> Self {
        Self {
            health: HealthConfig::default(),
            restart_delay: DEFAULT_RESTART_DELAY,
            health_token: None,
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ComponentStatus {
    pub(crate) name: String,
    pub(crate) phase: String,
    pub(crate) port: Option<u16>,
    pub(crate) base_url: Option<String>,
    pub(crate) version: Option<String>,
    pub(crate) healthy: bool,
    pub(crate) restart_attempts: u8,
    pub(crate) error: Option<String>,
    pub(crate) log_tail: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct CapabilityStatus {
    pub(crate) status: String,
    pub(crate) reason: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct CapabilitiesStatus {
    pub(crate) chat: CapabilityStatus,
    pub(crate) image: CapabilityStatus,
    pub(crate) video: CapabilityStatus,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ComponentsStatus {
    pub(crate) running: bool,
    pub(crate) components: Vec<ComponentStatus>,
    pub(crate) capabilities: CapabilitiesStatus,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ComponentEndpoint {
    pub(crate) component: String,
    pub(crate) base_url: String,
    pub(crate) port: u16,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ShutdownReport {
    pub(crate) order: Vec<String>,
    pub(crate) errors: Vec<String>,
}

struct SupervisorInner {
    slots: [Arc<ComponentSlot>; 2],
    generation: AtomicU64,
    running: AtomicBool,
    stopping: AtomicBool,
    lifecycle: Mutex<()>,
    capabilities: Mutex<CapabilityInputs>,
    config: SupervisorConfig,
}

#[derive(Clone)]
pub(crate) struct ComponentSupervisor {
    inner: Arc<SupervisorInner>,
}

impl Default for ComponentSupervisor {
    fn default() -> Self {
        Self::new(SupervisorConfig::default())
    }
}

impl ComponentSupervisor {
    pub(crate) fn new(config: SupervisorConfig) -> Self {
        Self {
            inner: Arc::new(SupervisorInner {
                slots: [
                    Arc::new(ComponentSlot::new(ComponentName::Ollama)),
                    Arc::new(ComponentSlot::new(ComponentName::ComfyUi)),
                ],
                generation: AtomicU64::new(0),
                running: AtomicBool::new(false),
                stopping: AtomicBool::new(false),
                lifecycle: Mutex::new(()),
                capabilities: Mutex::new(CapabilityInputs::default()),
                config,
            }),
        }
    }

    /// Launch the staged components and wait for each available health endpoint.
    ///
    /// Ollama is started before ComfyUI. A component may restart once after a
    /// failed spawn, early exit, or failed health probe. A failed component is
    /// left in Diagnostics-visible state; it is never placed in a restart loop.
    pub(crate) fn start(&self, runtime: StagedRuntime) -> Result<(), ComponentError> {
        self.start_for_lifecycle(runtime).1
    }

    /// Start one component generation and return its ownership token.
    ///
    /// A cancelled lifecycle worker can finish after a newer restart has
    /// already claimed this supervisor. `None` means the caller did not own a
    /// fresh generation and must not shut down whatever is running now.
    pub(crate) fn start_for_lifecycle(
        &self,
        runtime: StagedRuntime,
    ) -> (Option<u64>, Result<(), ComponentError>) {
        let _lifecycle = lock(&self.inner.lifecycle);
        if self.inner.running.swap(true, Ordering::AcqRel) {
            return (
                None,
                Err(ComponentError::new(
                    "managed components are already running",
                )),
            );
        }
        self.inner.stopping.store(false, Ordering::Release);
        let generation = self.inner.generation.fetch_add(1, Ordering::AcqRel) + 1;
        *lock(&self.inner.capabilities) = runtime.capabilities;

        let templates = [
            runtime.ollama.map(LaunchTemplate::Ollama),
            runtime.comfyui.map(LaunchTemplate::ComfyUi),
        ];
        for (index, template) in templates.iter().enumerate() {
            self.inner.slots[index].reset(
                template
                    .as_ref()
                    .map(|template| template.version().to_owned()),
            );
            *lock(&self.inner.slots[index].child) = None;
            match template {
                None => set_unavailable(
                    &self.inner.slots[index],
                    format!(
                        "{} runtime is not staged",
                        self.inner.slots[index].name.as_str()
                    ),
                ),
                Some(template) if !template.audit().launchable() => set_unavailable(
                    &self.inner.slots[index],
                    format!(
                        "{} runtime audit status is {}",
                        self.inner.slots[index].name.as_str(),
                        template.audit().as_str()
                    ),
                ),
                Some(template)
                    if template.name() == ComponentName::ComfyUi
                        && !runtime.capabilities.hardware_compatible =>
                {
                    set_unavailable(
                        &self.inner.slots[index],
                        "ComfyUI hardware compatibility is unavailable".to_owned(),
                    )
                }
                Some(template) => {
                    if let Err(error) = self.start_with_retry(
                        &self.inner.slots[index],
                        (*template).clone(),
                        generation,
                    ) {
                        // Keep trying the other component so Diagnostics can
                        // report independent failures in one launch.
                        first_error(&self.inner.slots[index], &error);
                    }
                }
            }
        }

        let errors = self
            .inner
            .slots
            .iter()
            .filter_map(|slot| {
                let snapshot = lock(&slot.snapshot);
                (snapshot.phase == ComponentPhase::Failed).then(|| {
                    snapshot.error.clone().unwrap_or_else(|| {
                        format!("managed {} failed to start", slot.name.as_str())
                    })
                })
            })
            .collect::<Vec<_>>();
        if let Some(error) = errors.first() {
            return (Some(generation), Err(ComponentError::new(error.clone())));
        }
        (Some(generation), Ok(()))
    }

    fn start_with_retry(
        &self,
        slot: &Arc<ComponentSlot>,
        template: LaunchTemplate,
        generation: u64,
    ) -> Result<(), ComponentError> {
        match self.start_attempt(slot, &template, generation, 0) {
            Ok(child) => {
                self.spawn_monitor(slot.clone(), template, child, generation);
                Ok(())
            }
            Err(error) => {
                first_error(slot, &error);
                if !restart_allowed(0) || !self.is_active(generation) {
                    set_failed(slot, error.clone());
                    return Err(error);
                }
                set_restarting(slot, error.clone());
                thread::sleep(self.inner.config.restart_delay);
                match self.start_attempt(slot, &template, generation, 1) {
                    Ok(child) => {
                        self.spawn_monitor(slot.clone(), template, child, generation);
                        Ok(())
                    }
                    Err(retry_error) => {
                        first_error(slot, &retry_error);
                        set_failed(slot, retry_error.clone());
                        Err(retry_error)
                    }
                }
            }
        }
    }

    fn start_attempt(
        &self,
        slot: &Arc<ComponentSlot>,
        template: &LaunchTemplate,
        generation: u64,
        attempt: u8,
    ) -> Result<Arc<ManagedChild>, ComponentError> {
        if !self.is_active(generation) {
            return Err(ComponentError::new("managed component start was cancelled"));
        }
        set_starting(slot, template.version().to_owned(), attempt);
        let port = allocate_port()?;
        let spec = template.spec(port)?;
        let sink = self.log_sink();
        let child = spawn_child(spec, sink)?;
        if !self.is_active(generation) {
            child.stop();
            return Err(ComponentError::new("managed component start was cancelled"));
        }
        {
            let mut slot_child = lock(&slot.child);
            *slot_child = Some(Arc::clone(&child));
        }
        {
            let mut snapshot = lock(&slot.snapshot);
            snapshot.port = Some(port);
            snapshot.error = None;
        }
        let auth = self.inner.config.health_token.as_deref();
        let health = self.inner.config.health;
        let result = wait_until_healthy(slot.name, port, auth, health, || {
            Ok(child.try_wait()?.is_none())
        });
        if let Err(error) = result {
            self.clear_child(slot, &child);
            child.stop();
            return Err(error);
        }
        if !self.is_active(generation) {
            self.clear_child(slot, &child);
            child.stop();
            return Err(ComponentError::new("managed component start was cancelled"));
        }
        set_ready(slot);
        Ok(child)
    }

    fn spawn_monitor(
        &self,
        slot: Arc<ComponentSlot>,
        template: LaunchTemplate,
        child: Arc<ManagedChild>,
        generation: u64,
    ) {
        let supervisor = self.clone();
        let _ = thread::Builder::new()
            .name(format!("jinx-{}-monitor", slot.name.as_str()))
            .spawn(move || supervisor.monitor(slot, template, child, generation));
    }

    fn monitor(
        &self,
        slot: Arc<ComponentSlot>,
        template: LaunchTemplate,
        mut child: Arc<ManagedChild>,
        generation: u64,
    ) {
        loop {
            if !self.is_active(generation) {
                return;
            }
            match child.try_wait() {
                Ok(None) => thread::sleep(self.inner.config.health.poll_interval),
                Ok(Some(status)) => {
                    self.clear_child(&slot, &child);
                    // The direct process has exited, but a helper may still
                    // be alive in the owned Job Object. Release the whole
                    // tree before the one bounded restart can launch.
                    child.stop();
                    let exit = exit_message(slot.name, status);
                    append_error_log(&slot, &exit);
                    let attempt = lock(&slot.snapshot).restart_attempts;
                    if !restart_allowed(attempt) || !self.is_active(generation) {
                        set_failed(&slot, ComponentError::new(exit));
                        return;
                    }
                    set_restarting(&slot, ComponentError::new(exit));
                    thread::sleep(self.inner.config.restart_delay);
                    match self.start_attempt(&slot, &template, generation, attempt + 1) {
                        Ok(restarted) => {
                            child = restarted;
                        }
                        Err(error) => {
                            append_error_log(&slot, &error.to_string());
                            set_failed(&slot, error);
                            return;
                        }
                    }
                }
                Err(error) => {
                    append_error_log(&slot, &error.to_string());
                    set_failed(&slot, error);
                    return;
                }
            }
        }
    }

    fn clear_child(&self, slot: &ComponentSlot, expected: &Arc<ManagedChild>) {
        let mut child = lock(&slot.child);
        if child
            .as_ref()
            .is_some_and(|current| Arc::ptr_eq(current, expected))
        {
            *child = None;
        }
    }

    fn log_sink(&self) -> LogSink {
        let weak = Arc::downgrade(&self.inner);
        Arc::new(move |component, line| {
            if let Some(inner) = weak.upgrade() {
                append_log(&inner, component, line);
            }
        })
    }

    fn is_active(&self, generation: u64) -> bool {
        self.inner.running.load(Ordering::Acquire)
            && !self.inner.stopping.load(Ordering::Acquire)
            && self.inner.generation.load(Ordering::Acquire) == generation
    }

    pub(crate) fn status(&self) -> ComponentsStatus {
        let components = self
            .inner
            .slots
            .iter()
            .map(|slot| status_for(slot))
            .collect::<Vec<_>>();
        let readiness = ComponentReadiness {
            ollama_ready: components.iter().any(|item| {
                item.name == ComponentName::Ollama.as_str()
                    && item.phase == ComponentPhase::Ready.as_str()
                    && item.healthy
            }),
            comfyui_ready: components.iter().any(|item| {
                item.name == ComponentName::ComfyUi.as_str()
                    && item.phase == ComponentPhase::Ready.as_str()
                    && item.healthy
            }),
        };
        let capabilities = evaluate_capabilities(*lock(&self.inner.capabilities), readiness);
        ComponentsStatus {
            running: self.inner.running.load(Ordering::Acquire),
            components,
            capabilities,
        }
    }

    pub(crate) fn endpoint(&self, component: ComponentName) -> Option<ComponentEndpoint> {
        let snapshot = lock(&self.inner.slots[component.index()].snapshot);
        if snapshot.phase != ComponentPhase::Ready || !snapshot.healthy {
            return None;
        }
        let port = snapshot.port?;
        Some(ComponentEndpoint {
            component: component.as_str().to_owned(),
            base_url: format!("http://127.0.0.1:{port}"),
            port,
        })
    }

    /// Stop ComfyUI before Ollama so GPU memory is released before the chat
    /// service exits. Failure/log state is intentionally retained.
    pub(crate) fn shutdown(&self) -> ShutdownReport {
        let _lifecycle = lock(&self.inner.lifecycle);
        self.shutdown_locked()
    }

    /// Shut down only the component generation owned by one lifecycle worker.
    /// This prevents a worker cancelled during restart from killing components
    /// that a newer lifecycle has already started.
    pub(crate) fn shutdown_if_generation(&self, generation: u64) -> Option<ShutdownReport> {
        let _lifecycle = lock(&self.inner.lifecycle);
        if self.inner.generation.load(Ordering::Acquire) != generation {
            return None;
        }
        Some(self.shutdown_locked())
    }

    fn shutdown_locked(&self) -> ShutdownReport {
        self.inner.stopping.store(true, Ordering::Release);
        self.inner.generation.fetch_add(1, Ordering::AcqRel);
        self.inner.running.store(false, Ordering::Release);
        let mut errors = Vec::new();
        let order = shutdown_order()
            .into_iter()
            .map(|component| {
                let slot = &self.inner.slots[component.index()];
                let child = lock(&slot.child).take();
                if let Some(child) = child {
                    child.stop();
                }
                let mut snapshot = lock(&slot.snapshot);
                snapshot.phase = ComponentPhase::Stopped;
                snapshot.port = None;
                snapshot.healthy = false;
                component.as_str().to_owned()
            })
            .collect::<Vec<_>>();
        for slot in &self.inner.slots {
            if let Some(error) = lock(&slot.snapshot).error.clone() {
                errors.push(format!("{}: {error}", slot.name.as_str()));
            }
        }
        ShutdownReport { order, errors }
    }
}

#[derive(Debug, Clone)]
enum LaunchTemplate {
    Ollama(StagedOllama),
    ComfyUi(StagedComfyUi),
}

impl LaunchTemplate {
    fn name(&self) -> ComponentName {
        match self {
            Self::Ollama(_) => ComponentName::Ollama,
            Self::ComfyUi(_) => ComponentName::ComfyUi,
        }
    }

    fn version(&self) -> &str {
        match self {
            Self::Ollama(runtime) => runtime.version(),
            Self::ComfyUi(runtime) => runtime.version(),
        }
    }

    fn audit(&self) -> AuditStatus {
        match self {
            Self::Ollama(runtime) => runtime.audit(),
            Self::ComfyUi(runtime) => runtime.audit(),
        }
    }

    fn spec(&self, port: u16) -> Result<ProcessSpec, ComponentError> {
        if port == 0 {
            return Err(ComponentError::new("managed component port is invalid"));
        }
        match self {
            Self::Ollama(runtime) => {
                let mut environment = vec![(
                    OsString::from("OLLAMA_HOST"),
                    OsString::from(format!("127.0.0.1:{port}")),
                )];
                if let Some(models_dir) = &runtime.models_dir {
                    environment.push((
                        OsString::from("OLLAMA_MODELS"),
                        models_dir.as_os_str().to_owned(),
                    ));
                }
                Ok(ProcessSpec {
                    component: ComponentName::Ollama,
                    program: runtime.executable.clone(),
                    args: vec![OsString::from("serve")],
                    working_dir: runtime.working_dir.clone(),
                    environment,
                    native_dll_dirs: vec![
                        runtime.executable.root().to_path_buf(),
                        runtime
                            .executable
                            .path()
                            .parent()
                            .unwrap_or_else(|| runtime.executable.root())
                            .to_path_buf(),
                        runtime.working_dir.clone(),
                    ],
                    redactions: Vec::new(),
                    port,
                })
            }
            Self::ComfyUi(runtime) => {
                let python_root = runtime.python.root();
                let python_dir = runtime
                    .python
                    .path()
                    .parent()
                    .unwrap_or(python_root)
                    .to_path_buf();
                let mut environment = vec![
                    (OsString::from("PYTHONUNBUFFERED"), OsString::from("1")),
                    (OsString::from("PYTHONNOUSERSITE"), OsString::from("1")),
                ];
                if let Some(models_dir) = &runtime.models_dir {
                    environment.push((
                        OsString::from("COMFYUI_MODELS_DIR"),
                        models_dir.as_os_str().to_owned(),
                    ));
                }
                Ok(ProcessSpec {
                    component: ComponentName::ComfyUi,
                    program: runtime.python.clone(),
                    args: vec![
                        runtime.entrypoint.path().as_os_str().to_owned(),
                        OsString::from("--listen"),
                        OsString::from("127.0.0.1"),
                        OsString::from("--port"),
                        OsString::from(port.to_string()),
                        OsString::from("--disable-auto-launch"),
                    ],
                    working_dir: runtime.working_dir.clone(),
                    environment,
                    // CPython's embedded distribution resolves extension and
                    // CUDA DLLs from these staged directories. `ProcessSpec`
                    // validates and applies them without inheriting PATH.
                    native_dll_dirs: vec![
                        python_root.to_path_buf(),
                        python_dir,
                        runtime.working_dir.clone(),
                        python_root.join("python").join("DLLs"),
                        python_root
                            .join("python")
                            .join("Lib")
                            .join("site-packages")
                            .join("torch")
                            .join("lib"),
                        python_root
                            .join("python")
                            .join("Lib")
                            .join("site-packages")
                            .join("nvidia")
                            .join("cublas")
                            .join("bin"),
                        python_root
                            .join("python")
                            .join("Lib")
                            .join("site-packages")
                            .join("nvidia")
                            .join("cuda_runtime")
                            .join("bin"),
                        python_root
                            .join("python")
                            .join("Lib")
                            .join("site-packages")
                            .join("nvidia")
                            .join("cudnn")
                            .join("bin"),
                    ],
                    redactions: Vec::new(),
                    port,
                })
            }
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub(crate) struct ComponentReadiness {
    pub(crate) ollama_ready: bool,
    pub(crate) comfyui_ready: bool,
}

pub(crate) fn evaluate_capabilities(
    inputs: CapabilityInputs,
    readiness: ComponentReadiness,
) -> CapabilitiesStatus {
    let chat = if !inputs.backend_available {
        unavailable("managed backend is unavailable")
    } else if !readiness.ollama_ready {
        unavailable("Ollama is not healthy")
    } else {
        supported()
    };
    let image = if !inputs.backend_available {
        unavailable("managed backend is unavailable")
    } else if !inputs.hardware_compatible {
        unavailable("ComfyUI hardware compatibility is unavailable")
    } else if !readiness.comfyui_ready {
        unavailable("ComfyUI is not healthy")
    } else {
        supported()
    };
    let video = if image.status != "supported" {
        unavailable(
            image
                .reason
                .as_deref()
                .unwrap_or("Image capability is unavailable"),
        )
    } else if !inputs.video_artifact_available {
        unavailable("video runtime artifact is unavailable")
    } else if !inputs.video_audited {
        unavailable("video runtime audit is incomplete")
    } else if !inputs.hardware_compatible {
        unavailable("video hardware compatibility is unavailable")
    } else {
        supported()
    };
    CapabilitiesStatus { chat, image, video }
}

fn supported() -> CapabilityStatus {
    CapabilityStatus {
        status: "supported".to_owned(),
        reason: None,
    }
}

fn unavailable(reason: &str) -> CapabilityStatus {
    CapabilityStatus {
        status: "unavailable".to_owned(),
        reason: Some(reason.to_owned()),
    }
}

fn status_for(slot: &ComponentSlot) -> ComponentStatus {
    let snapshot = lock(&slot.snapshot);
    ComponentStatus {
        name: slot.name.as_str().to_owned(),
        phase: snapshot.phase.as_str().to_owned(),
        port: snapshot.port,
        base_url: snapshot.port.map(|port| format!("http://127.0.0.1:{port}")),
        version: snapshot.version.clone(),
        healthy: snapshot.healthy,
        restart_attempts: snapshot.restart_attempts,
        error: snapshot.error.clone(),
        log_tail: snapshot.logs.iter().cloned().collect(),
    }
}

fn set_starting(slot: &ComponentSlot, version: String, attempt: u8) {
    let mut snapshot = lock(&slot.snapshot);
    snapshot.phase = ComponentPhase::Starting;
    snapshot.port = None;
    snapshot.version = Some(version);
    snapshot.healthy = false;
    snapshot.restart_attempts = attempt;
    snapshot.error = None;
}

fn set_restarting(slot: &ComponentSlot, error: ComponentError) {
    let mut snapshot = lock(&slot.snapshot);
    snapshot.phase = ComponentPhase::Restarting;
    snapshot.healthy = false;
    snapshot.error = Some(error.to_string());
    snapshot.restart_attempts = snapshot
        .restart_attempts
        .saturating_add(1)
        .min(MAX_AUTOMATIC_RESTARTS);
}

fn set_ready(slot: &ComponentSlot) {
    let mut snapshot = lock(&slot.snapshot);
    snapshot.phase = ComponentPhase::Ready;
    snapshot.healthy = true;
    snapshot.error = None;
}

fn set_failed(slot: &ComponentSlot, error: ComponentError) {
    let mut snapshot = lock(&slot.snapshot);
    snapshot.phase = ComponentPhase::Failed;
    snapshot.port = None;
    snapshot.healthy = false;
    snapshot.error = Some(error.to_string());
}

fn set_unavailable(slot: &ComponentSlot, reason: String) {
    let mut snapshot = lock(&slot.snapshot);
    snapshot.phase = ComponentPhase::Unavailable;
    snapshot.port = None;
    snapshot.healthy = false;
    snapshot.error = Some(reason);
}

fn first_error(slot: &ComponentSlot, error: &ComponentError) {
    let mut snapshot = lock(&slot.snapshot);
    snapshot.error = Some(error.to_string());
}

fn append_error_log(slot: &ComponentSlot, line: &str) {
    let mut snapshot = lock(&slot.snapshot);
    append_bounded_log(&mut snapshot.logs, line.to_owned());
}

fn append_log(inner: &SupervisorInner, component: ComponentName, line: String) {
    let slot = &inner.slots[component.index()];
    let mut snapshot = lock(&slot.snapshot);
    append_bounded_log(&mut snapshot.logs, line);
}

fn exit_message(component: ComponentName, status: std::process::ExitStatus) -> String {
    match status.code() {
        Some(code) => format!("managed {} exited with code {code}", component.as_str()),
        None => format!("managed {} exited without an exit code", component.as_str()),
    }
}

fn allocate_port() -> Result<u16, ComponentError> {
    TcpListener::bind(("127.0.0.1", 0))
        .map_err(|error| {
            ComponentError::new(format!("could not reserve a loopback port: {error}"))
        })?
        .local_addr()
        .map(|address| address.port())
        .map_err(|error| {
            ComponentError::new(format!("could not inspect the loopback port: {error}"))
        })
}

fn validate_data_directory(path: Option<&Path>) -> Result<(), ComponentError> {
    let Some(path) = path else {
        return Ok(());
    };
    if !path.is_absolute() {
        return Err(ComponentError::new(
            "managed model storage directory must be absolute",
        ));
    }
    match std::fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() || !metadata.is_dir() => {
            return Err(ComponentError::new(
                "managed model storage directory must be a real directory",
            ));
        }
        Ok(_) => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(error) => {
            return Err(ComponentError::new(format!(
                "could not inspect model storage directory: {error}"
            )))
        }
    }
    Ok(())
}

fn restart_allowed(attempt: u8) -> bool {
    attempt < MAX_AUTOMATIC_RESTARTS
}

pub(crate) fn shutdown_order() -> [ComponentName; 2] {
    [ComponentName::ComfyUi, ComponentName::Ollama]
}

#[cfg(test)]
mod tests {
    use std::{
        fs::{self, File},
        io::Write,
        path::PathBuf,
        time::{SystemTime, UNIX_EPOCH},
    };

    use super::*;
    use crate::components::health::{build_request, HealthPath};
    use crate::components::process::redact_log_line;

    fn temp_root(label: &str) -> PathBuf {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("clock")
            .as_nanos();
        let path = std::env::temp_dir().join(format!("jinx-components-{label}-{stamp}"));
        fs::create_dir_all(&path).expect("root");
        path
    }

    fn staged_file(root: &Path, name: &str) -> PathBuf {
        let path = root.join(name);
        let mut file = File::create(&path).expect("file");
        file.write_all(b"test executable").expect("write");
        path
    }

    #[test]
    fn staged_paths_require_verification_and_stay_under_root() {
        let root = temp_root("path");
        let executable = staged_file(&root, "ollama.exe");
        let accepted = StagedFile::new(&root, &executable, true);
        assert!(accepted.is_ok());
        assert!(StagedFile::new(&root, &executable, false).is_err());
        let outside = staged_file(&std::env::temp_dir(), "jinx-outside.exe");
        assert!(StagedFile::new(&root, &outside, true).is_err());
        let _ = fs::remove_file(outside);
        let _ = fs::remove_dir_all(root);
    }

    #[cfg(unix)]
    #[test]
    fn staged_paths_reject_symlinks() {
        std::os::unix::fs::symlink("/bin/sh", std::env::temp_dir().join("jinx-component-link"))
            .ok();
        let link = std::env::temp_dir().join("jinx-component-link");
        let root = temp_root("symlink");
        assert!(StagedFile::new(&root, &link, true).is_err());
        let _ = fs::remove_file(link);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn launch_arguments_bind_children_to_loopback() {
        let root = temp_root("args");
        let ollama_path = staged_file(&root, "ollama.exe");
        let comfy_python = staged_file(&root, "python.exe");
        let entrypoint = staged_file(&root, "main.py");
        let models_dir = root.join("models");
        let ollama = StagedOllama::new_with_models_dir(
            &root,
            &ollama_path,
            &root,
            "1.0.0",
            AuditStatus::Audited,
            true,
            Some(models_dir.clone()),
        )
        .expect("ollama");
        let comfy = StagedComfyUi::new(
            &root,
            &comfy_python,
            &entrypoint,
            &root,
            "1.0.0",
            AuditStatus::Audited,
            true,
        )
        .expect("comfy");
        let ollama_spec = LaunchTemplate::Ollama(ollama).spec(45123).expect("spec");
        assert_eq!(ollama_spec.args, vec![OsString::from("serve")]);
        assert_eq!(
            ollama_spec.environment[0].1,
            OsString::from("127.0.0.1:45123")
        );
        assert!(ollama_spec
            .environment
            .iter()
            .all(|(_, value)| !value.to_string_lossy().contains("0.0.0.0")));
        let model_value = models_dir.as_os_str().to_owned();
        assert_eq!(
            ollama_spec
                .environment
                .iter()
                .find(|(key, _)| key == &OsString::from("OLLAMA_MODELS"))
                .map(|(_, value)| value),
            Some(&model_value)
        );
        let comfy_spec = LaunchTemplate::ComfyUi(comfy).spec(45124).expect("spec");
        let args = comfy_spec
            .args
            .iter()
            .map(|arg| arg.to_string_lossy().into_owned())
            .collect::<Vec<_>>();
        assert!(args
            .windows(2)
            .any(|window| window[0] == "--listen" && window[1] == "127.0.0.1"));
        assert!(args
            .windows(2)
            .any(|window| window[0] == "--port" && window[1] == "45124"));
        assert!(!args.iter().any(|arg| arg == "0.0.0.0"));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn redaction_removes_explicit_and_bearer_secrets() {
        let line = "Authorization: Bearer abc123 X-Internal-Secret: xyz789";
        let redacted = redact_log_line(line, &["abc123".to_owned(), "xyz789".to_owned()]);
        assert!(!redacted.contains("abc123"));
        assert!(!redacted.contains("xyz789"));
        assert!(redacted.contains("[redacted]"));
    }

    #[test]
    fn logs_are_bounded_by_lines_and_characters() {
        let mut logs = VecDeque::new();
        for index in 0..(process::MAX_LOG_LINES + 4) {
            append_bounded_log(&mut logs, format!("{index}:{}", "x".repeat(700)));
        }
        assert_eq!(logs.len(), process::MAX_LOG_LINES);
        assert!(logs.front().is_some_and(|line| line.starts_with("4:")));
        assert!(logs
            .iter()
            .all(|line| line.chars().count() <= process::MAX_LOG_LINE_CHARS));
    }

    #[test]
    fn restart_budget_is_one() {
        assert!(restart_allowed(0));
        assert!(!restart_allowed(1));
        assert!(!restart_allowed(2));
    }

    #[test]
    fn capability_gating_fails_closed_for_video_inputs() {
        let ready = ComponentReadiness {
            ollama_ready: true,
            comfyui_ready: true,
        };
        let supported_inputs = CapabilityInputs {
            backend_available: true,
            video_artifact_available: true,
            video_audited: true,
            hardware_compatible: true,
        };
        assert_eq!(
            evaluate_capabilities(supported_inputs, ready).video.status,
            "supported"
        );
        for inputs in [
            CapabilityInputs {
                video_artifact_available: false,
                ..supported_inputs
            },
            CapabilityInputs {
                video_audited: false,
                ..supported_inputs
            },
            CapabilityInputs {
                hardware_compatible: false,
                ..supported_inputs
            },
        ] {
            assert_eq!(
                evaluate_capabilities(inputs, ready).video.status,
                "unavailable"
            );
        }
    }

    #[test]
    fn lifecycle_transitions_are_observable_in_status() {
        let slot = ComponentSlot::new(ComponentName::Ollama);
        set_unavailable(&slot, "not staged".to_owned());
        assert_eq!(status_for(&slot).phase, "unavailable");
        set_starting(&slot, "1.0.0".to_owned(), 0);
        assert_eq!(status_for(&slot).phase, "starting");
        set_ready(&slot);
        assert_eq!(status_for(&slot).phase, "ready");
        set_restarting(&slot, ComponentError::new("crashed"));
        assert_eq!(status_for(&slot).phase, "restarting");
        set_failed(&slot, ComponentError::new("retry failed"));
        let status = status_for(&slot);
        assert_eq!(status.phase, "failed");
        assert_eq!(status.restart_attempts, 1);
        assert_eq!(status.error.as_deref(), Some("retry failed"));
    }

    #[test]
    fn shutdown_plan_releases_comfyui_before_ollama() {
        assert_eq!(
            shutdown_order(),
            [ComponentName::ComfyUi, ComponentName::Ollama]
        );
    }

    #[test]
    fn stale_component_generation_cannot_shutdown_newer_owner() {
        let supervisor = ComponentSupervisor::default();
        let (generation, result) = supervisor.start_for_lifecycle(StagedRuntime::new(
            None,
            None,
            CapabilityInputs::default(),
        ));
        assert!(result.is_ok());
        let generation = generation.expect("first lifecycle owns the supervisor");
        assert!(supervisor.shutdown_if_generation(generation + 1).is_none());
        assert!(supervisor.status().running);
        assert!(supervisor.shutdown_if_generation(generation).is_some());
        assert!(!supervisor.status().running);
    }

    #[test]
    fn health_request_is_authenticated_and_narrow() {
        let request =
            build_request(42111, HealthPath::ComfyUi, Some("token")).expect("health request");
        assert!(request.contains("GET /system_stats HTTP/1.1"));
        assert!(request.contains("Host: 127.0.0.1:42111"));
        assert!(request.contains("Authorization: Bearer token"));
        assert!(!request.contains("0.0.0.0"));
    }
}
