//! Durable, non-secret state for the first-run desktop flow.
//!
//! Onboarding owns the user's selected Jinx Library location, the stage they
//! reached, and opaque model/job references needed to resume setup. Runtime
//! downloads and authentication remain owned by their respective managers.
//! This module deliberately performs no recursive filesystem scan and never
//! installs a driver or model.

use std::{
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    sync::{Arc, Mutex, MutexGuard},
    time::{SystemTime, UNIX_EPOCH},
};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, Runtime};

#[cfg(windows)]
use super::manifest::current_compatibility_target;

const STATE_VERSION: u64 = 1;
const MAX_STATE_BYTES: u64 = 64 * 1024;
const STAGES: [&str; 6] = [
    "welcome",
    "preflight",
    "library",
    "runtime",
    "starter",
    "workspace",
];
const COMPLETION_VERSION: u64 = 1;

pub(crate) trait OnboardingApp {
    fn app_data_dir(&self) -> Result<PathBuf, String>;
}

impl<R: Runtime> OnboardingApp for AppHandle<R> {
    fn app_data_dir(&self) -> Result<PathBuf, String> {
        self.path()
            .app_data_dir()
            .map_err(|error| format!("could not locate Jinx application data: {error}"))
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct OnboardingCompletion {
    pub(crate) version: u64,
    pub(crate) session_id: String,
    pub(crate) model_key: String,
    pub(crate) completed_at_unix: u64,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct OnboardingState {
    pub(crate) version: u64,
    pub(crate) stage: String,
    pub(crate) library_path: Option<String>,
    pub(crate) preflight_completed: bool,
    #[serde(default)]
    pub(crate) starter_model_key: Option<String>,
    #[serde(default)]
    pub(crate) starter_download_job_id: Option<String>,
    /// The API session created for the first-chat attempt.  This is an
    /// opaque identifier only; message contents stay in the chat store.
    #[serde(default)]
    pub(crate) first_chat_session_id: Option<String>,
    /// A sanitized receipt proving that the first local chat completed.
    /// It deliberately contains no prompt, reply, or diagnostic text.
    #[serde(default)]
    pub(crate) completion: Option<OnboardingCompletion>,
}

impl Default for OnboardingState {
    fn default() -> Self {
        Self {
            version: STATE_VERSION,
            stage: "welcome".to_owned(),
            library_path: None,
            preflight_completed: false,
            starter_model_key: None,
            starter_download_job_id: None,
            first_chat_session_id: None,
            completion: None,
        }
    }
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct LibraryValidation {
    pub(crate) valid: bool,
    pub(crate) path: String,
    pub(crate) status: String,
    pub(crate) detail: String,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct PreflightReport {
    pub(crate) overall: String,
    pub(crate) selected_library: Option<String>,
    pub(crate) platform: PreflightCheck,
    pub(crate) architecture: PreflightCheck,
    pub(crate) windows_build: PreflightCheck,
    pub(crate) nvidia_driver: PreflightCheck,
    pub(crate) disk: PreflightCheck,
    pub(crate) network: PreflightCheck,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct PreflightCheck {
    pub(crate) status: String,
    pub(crate) detail: String,
    pub(crate) value: Option<String>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct StarterModelStatus {
    pub(crate) status: String,
    pub(crate) capability: String,
    pub(crate) installed: bool,
    pub(crate) model_id: Option<String>,
    pub(crate) detail: String,
}

#[derive(Clone, Default)]
pub(crate) struct OnboardingManager {
    lock: Arc<Mutex<()>>,
}

impl OnboardingManager {
    pub(crate) fn state(&self, app: &impl OnboardingApp) -> Result<OnboardingState, String> {
        let _guard = lock(&self.lock);
        read_state(app).map_err(to_string)
    }

    /// Return the currently selected Library only after re-validating it.
    ///
    /// The native runtime passes this canonical path to FastAPI on every
    /// launch.  A stale, replaced, or symlinked folder therefore blocks the
    /// backend instead of silently moving generated media to another location.
    pub(crate) fn canonical_library_path(
        &self,
        app: &impl OnboardingApp,
    ) -> Result<PathBuf, String> {
        let _guard = lock(&self.lock);
        let state = read_state(app).map_err(to_string)?;
        if !state.preflight_completed {
            return Err(
                "complete the local hardware and storage preflight before starting the local runtime"
                    .to_owned(),
            );
        }
        let path = state
            .library_path
            .ok_or_else(|| "choose a Jinx Library before starting the local runtime".to_owned())?;
        let validation = validate_library_path(app, &path)?;
        if !validation.valid {
            return Err(format!(
                "the selected Jinx Library is unavailable: {}",
                validation.detail
            ));
        }
        Ok(PathBuf::from(validation.path))
    }

    pub(crate) fn set_stage(
        &self,
        app: &impl OnboardingApp,
        stage: String,
    ) -> Result<OnboardingState, String> {
        let _guard = lock(&self.lock);
        let mut state = read_state(app).map_err(to_string)?;
        validate_stage(&stage)?;
        if state.completion.is_some() && stage != "workspace" {
            return Err("onboarding is already complete".to_owned());
        }
        let target_index = stage_index(&stage).expect("stage was validated");
        // Reaching the Library screen is the point at which the user chooses
        // a location; only later stages require a validated selection.
        if target_index > stage_index("library").unwrap_or(2) {
            let Some(path) = state.library_path.as_deref() else {
                return Err("choose a Jinx Library before continuing".to_owned());
            };
            if !validate_library_path(app, path)?.valid {
                return Err("the selected Jinx Library is no longer available".to_owned());
            }
        }
        if target_index >= stage_index("runtime").unwrap_or(3) && !state.preflight_completed {
            return Err("complete the local hardware and storage preflight first".to_owned());
        }
        state.stage = stage;
        write_state(app, &state).map_err(to_string)?;
        Ok(state)
    }

    pub(crate) fn set_library(
        &self,
        app: &impl OnboardingApp,
        path: String,
    ) -> Result<(OnboardingState, LibraryValidation), String> {
        let _guard = lock(&self.lock);
        let validation = validate_library_path(app, &path)?;
        if !validation.valid {
            return Ok((read_state(app).map_err(to_string)?, validation));
        }
        let mut state = read_state(app).map_err(to_string)?;
        let changed = state.library_path.as_deref() != Some(validation.path.as_str());
        state.library_path = Some(validation.path.clone());
        state.preflight_completed = false;
        if changed {
            state.starter_model_key = None;
            state.starter_download_job_id = None;
            state.first_chat_session_id = None;
            state.completion = None;
        }
        if stage_index(&state.stage)
            .is_some_and(|index| index > stage_index("library").unwrap_or(2))
        {
            state.stage = "library".to_owned();
        }
        write_state(app, &state).map_err(to_string)?;
        Ok((state, validation))
    }

    pub(crate) fn preflight(
        &self,
        app: &impl OnboardingApp,
        requested_library: Option<String>,
    ) -> Result<PreflightReport, String> {
        let _guard = lock(&self.lock);
        let mut state = read_state(app).map_err(to_string)?;
        let selected_library = if let Some(path) = requested_library {
            let validation = validate_library_path(app, &path)?;
            if !validation.valid {
                state.preflight_completed = false;
                write_state(app, &state).map_err(to_string)?;
                return Ok(report_with_library_error(Some(path), validation.detail));
            }
            let changed = state.library_path.as_deref() != Some(validation.path.as_str());
            state.library_path = Some(validation.path);
            state.preflight_completed = false;
            if changed {
                state.starter_model_key = None;
                state.starter_download_job_id = None;
                state.first_chat_session_id = None;
                state.completion = None;
            }
            state.library_path.clone()
        } else {
            state.library_path.clone()
        };
        let report = build_preflight(app, selected_library.clone());
        state.preflight_completed = report.overall == "ready";
        write_state(app, &state).map_err(to_string)?;
        Ok(report)
    }

    pub(crate) fn record_starter_model(
        &self,
        app: &impl OnboardingApp,
        key: String,
        first_chat_session_id: Option<String>,
        complete: Option<bool>,
    ) -> Result<OnboardingState, String> {
        let _guard = lock(&self.lock);
        let key = key.trim();
        if !valid_model_key(key) {
            return Err("starter model reference is invalid".to_owned());
        }
        let complete = complete.unwrap_or(false);
        let first_chat_session_id = first_chat_session_id
            .map(|session_id| session_id.trim().to_owned())
            .filter(|session_id| !session_id.is_empty());
        if complete && first_chat_session_id.is_none() {
            return Err("a first chat session is required before completing onboarding".to_owned());
        }
        if let Some(session_id) = first_chat_session_id.as_deref() {
            if !valid_session_id(session_id) {
                return Err("first chat session reference is invalid".to_owned());
            }
        }
        let mut state = read_state(app).map_err(to_string)?;
        if stage_index(&state.stage).unwrap_or(usize::MAX) < stage_index("starter").unwrap_or(4) {
            return Err("reach the starter-model step before recording a model".to_owned());
        }
        if state.library_path.is_none() || !state.preflight_completed {
            return Err(
                "complete the Library and hardware preflight before choosing a starter model"
                    .to_owned(),
            );
        }
        if let Some(existing) = state.completion.as_ref() {
            if complete
                && existing.model_key == key
                && Some(existing.session_id.as_str()) == first_chat_session_id.as_deref()
            {
                return Ok(state);
            }
            if existing.model_key != key {
                return Err("onboarding is already complete with another starter model".to_owned());
            }
            return Err("onboarding is already complete".to_owned());
        }

        if state.starter_model_key.as_deref() != Some(key) {
            state.first_chat_session_id = None;
            state.completion = None;
        }

        if let Some(session_id) = first_chat_session_id.as_deref() {
            if let Some(existing_session_id) = state.first_chat_session_id.as_deref() {
                if complete && existing_session_id != session_id {
                    return Err(
                        "the first chat session changed; retry the first chat from the beginning"
                            .to_owned(),
                    );
                }
            }
            state.first_chat_session_id = Some(session_id.to_owned());
        } else if complete {
            return Err("a first chat session is required before completing onboarding".to_owned());
        }

        state.starter_model_key = Some(key.to_owned());
        state.starter_download_job_id = None;
        state.stage = "workspace".to_owned();
        if complete {
            let session_id = first_chat_session_id.expect("complete requires a first chat session");
            state.completion = Some(OnboardingCompletion {
                version: COMPLETION_VERSION,
                session_id,
                model_key: key.to_owned(),
                completed_at_unix: current_unix_timestamp(),
            });
        }
        write_state(app, &state).map_err(to_string)?;
        Ok(state)
    }

    pub(crate) fn set_starter_download_job(
        &self,
        app: &impl OnboardingApp,
        job_id: String,
        model_key: String,
    ) -> Result<OnboardingState, String> {
        let _guard = lock(&self.lock);
        let job_id = job_id.trim();
        if job_id.is_empty()
            || job_id.len() > 128
            || !job_id
                .chars()
                .all(|character| character.is_ascii_hexdigit())
        {
            return Err("starter download job reference is invalid".to_owned());
        }
        let model_key = model_key.trim();
        if !valid_model_key(model_key) {
            return Err("starter model reference is invalid".to_owned());
        }
        let mut state = read_state(app).map_err(to_string)?;
        if stage_index(&state.stage).unwrap_or(usize::MAX) < stage_index("starter").unwrap_or(4) {
            return Err("reach the starter-model step before starting a model download".to_owned());
        }
        if state.library_path.is_none() || !state.preflight_completed {
            return Err(
                "complete the Library and hardware preflight before starting a model download"
                    .to_owned(),
            );
        }
        if state.starter_model_key.as_deref() != Some(model_key) {
            state.first_chat_session_id = None;
            state.completion = None;
        }
        state.starter_model_key = Some(model_key.to_owned());
        state.starter_download_job_id = Some(job_id.to_owned());
        write_state(app, &state).map_err(to_string)?;
        Ok(state)
    }
}

pub(crate) fn starter_model_status() -> StarterModelStatus {
    StarterModelStatus {
        status: "pending".to_owned(),
        capability: "chat".to_owned(),
        installed: false,
        model_id: None,
        detail: "Choose a verified chat entry from the authenticated Model Library catalog."
            .to_owned(),
    }
}

pub(crate) fn validate_library(
    app: &impl OnboardingApp,
    path: String,
) -> Result<LibraryValidation, String> {
    validate_library_path(app, &path)
}

fn validate_stage(stage: &str) -> Result<(), String> {
    if stage_index(stage).is_some() {
        Ok(())
    } else {
        Err("onboarding stage is not supported".to_owned())
    }
}

fn stage_index(stage: &str) -> Option<usize> {
    STAGES.iter().position(|candidate| *candidate == stage)
}

fn read_state(app: &impl OnboardingApp) -> Result<OnboardingState, String> {
    let path = state_path(app)?;
    reject_path(&path, false)?;
    let raw = match fs::read(&path) {
        Ok(raw) => raw,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Ok(OnboardingState::default())
        }
        Err(error) => return Err(format!("could not read onboarding state: {error}")),
    };
    if raw.len() as u64 > MAX_STATE_BYTES {
        return Err("onboarding state is too large".to_owned());
    }
    let state: OnboardingState =
        serde_json::from_slice(&raw).map_err(|_| "onboarding state is invalid".to_owned())?;
    if state.version != STATE_VERSION {
        return Err("onboarding state version is unsupported".to_owned());
    }
    validate_stage(&state.stage)?;
    if let Some(path) = state.library_path.as_deref() {
        if !Path::new(path).is_absolute() {
            return Err("onboarding state contains a non-absolute Library path".to_owned());
        }
    }
    validate_state_receipt(&state)?;
    Ok(state)
}

fn write_state(app: &impl OnboardingApp, state: &OnboardingState) -> Result<(), String> {
    validate_stage(&state.stage)?;
    if state.version != STATE_VERSION {
        return Err("onboarding state version is unsupported".to_owned());
    }
    validate_state_receipt(state)?;
    let path = state_path(app)?;
    let parent = path
        .parent()
        .ok_or_else(|| "onboarding state has no parent directory".to_owned())?;
    ensure_directory(parent)?;
    let bytes =
        serde_json::to_vec(state).map_err(|_| "could not serialize onboarding state".to_owned())?;
    let temporary = path.with_extension(format!("{}.tmp", std::process::id()));
    reject_path(&temporary, false)?;
    if temporary.exists() {
        remove_file(&temporary)?;
    }
    {
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&temporary)
            .map_err(|error| format!("could not create onboarding state: {error}"))?;
        file.write_all(&bytes)
            .map_err(|error| format!("could not write onboarding state: {error}"))?;
        file.sync_all()
            .map_err(|error| format!("could not sync onboarding state: {error}"))?;
    }
    reject_path(&path, false)?;
    replace_file(&temporary, &path)
}

fn valid_model_key(key: &str) -> bool {
    !key.is_empty()
        && key.len() <= 64
        && key.chars().all(|character| {
            character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | ':' | '-')
        })
}

fn valid_session_id(session_id: &str) -> bool {
    session_id.len() == 32
        && session_id
            .chars()
            .all(|character| character.is_ascii_hexdigit())
}

fn validate_state_receipt(state: &OnboardingState) -> Result<(), String> {
    if let Some(session_id) = state.first_chat_session_id.as_deref() {
        if !valid_session_id(session_id) {
            return Err("onboarding state contains an invalid first chat session".to_owned());
        }
    }
    let Some(completion) = state.completion.as_ref() else {
        return Ok(());
    };
    if completion.version != COMPLETION_VERSION
        || !valid_session_id(&completion.session_id)
        || !valid_model_key(&completion.model_key)
        || completion.completed_at_unix == 0
        || state.stage != "workspace"
        || state.starter_model_key.as_deref() != Some(completion.model_key.as_str())
        || state.first_chat_session_id.as_deref() != Some(completion.session_id.as_str())
    {
        return Err("onboarding state contains an invalid completion receipt".to_owned());
    }
    Ok(())
}

fn current_unix_timestamp() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0)
}

fn state_path(app: &impl OnboardingApp) -> Result<PathBuf, String> {
    app.app_data_dir()
        .map(|path| path.join("onboarding").join("state.json"))
}

fn validate_library_path(
    app: &impl OnboardingApp,
    requested: &str,
) -> Result<LibraryValidation, String> {
    let requested = requested.trim();
    if requested.is_empty() {
        return Ok(LibraryValidation {
            valid: false,
            path: String::new(),
            status: "invalid".to_owned(),
            detail: "Choose a folder for the Jinx Library.".to_owned(),
        });
    }
    let path = PathBuf::from(requested);
    if !path.is_absolute() {
        return Ok(LibraryValidation {
            valid: false,
            path: requested.to_owned(),
            status: "invalid".to_owned(),
            detail: "The Jinx Library path must be an absolute folder.".to_owned(),
        });
    }
    let metadata = match fs::symlink_metadata(&path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Ok(LibraryValidation {
                valid: false,
                path: requested.to_owned(),
                status: "missing".to_owned(),
                detail: "That folder does not exist yet. Create it, then choose it again."
                    .to_owned(),
            })
        }
        Err(error) => {
            return Err(format!(
                "could not inspect the selected Library folder: {error}"
            ))
        }
    };
    if metadata.file_type().is_symlink() {
        return Ok(LibraryValidation {
            valid: false,
            path: requested.to_owned(),
            status: "invalid".to_owned(),
            detail: "Choose a real folder, not a symbolic link.".to_owned(),
        });
    }
    if !metadata.is_dir() {
        return Ok(LibraryValidation {
            valid: false,
            path: requested.to_owned(),
            status: "invalid".to_owned(),
            detail: "The selected path is not a folder.".to_owned(),
        });
    }
    let canonical = fs::canonicalize(&path)
        .map_err(|error| format!("could not resolve the selected Library folder: {error}"))?;
    let app_data = app.app_data_dir()?;
    let app_data = fs::canonicalize(&app_data).unwrap_or(app_data);
    if same_or_child(&canonical, &app_data) {
        return Ok(LibraryValidation {
            valid: false,
            path: canonical.to_string_lossy().into_owned(),
            status: "invalid".to_owned(),
            detail: "Keep the Jinx Library separate from managed application data.".to_owned(),
        });
    }
    Ok(LibraryValidation {
        valid: true,
        path: canonical.to_string_lossy().into_owned(),
        status: "ready".to_owned(),
        detail: "This folder will own generated media and portable Library metadata.".to_owned(),
    })
}

fn report_with_library_error(path: Option<String>, detail: String) -> PreflightReport {
    PreflightReport {
        overall: "attention".to_owned(),
        selected_library: path,
        platform: check("pending", "Choose a valid Jinx Library to continue.", None),
        architecture: check("pending", "Choose a valid Jinx Library to continue.", None),
        windows_build: check("pending", "Choose a valid Jinx Library to continue.", None),
        nvidia_driver: check("pending", "Choose a valid Jinx Library to continue.", None),
        disk: check("attention", &detail, None),
        network: check(
            "pending",
            "Internet is required when the signed runtime and starter model are downloaded.",
            None,
        ),
    }
}

fn build_preflight(app: &impl OnboardingApp, selected_library: Option<String>) -> PreflightReport {
    let network = check(
        "pending",
        "Internet is required when the signed runtime and starter model are downloaded.",
        None,
    );
    #[cfg(not(windows))]
    {
        let _ = app;
        return PreflightReport {
            overall: "unsupported".to_owned(),
            selected_library,
            platform: check(
                "unavailable",
                "The desktop beta currently targets Windows 11.",
                Some("non-windows".to_owned()),
            ),
            architecture: check("unavailable", "Windows architecture will be checked on Windows.", None),
            windows_build: check("unavailable", "Windows build will be checked on Windows.", None),
            nvidia_driver: check(
                "unavailable",
                "NVIDIA driver detection is available on Windows only; Jinx never installs drivers.",
                None,
            ),
            disk: check("unavailable", "Disk free-space detection is available on Windows only.", None),
            network,
        };
    }
    #[cfg(windows)]
    {
        let target = current_compatibility_target();
        let (platform, architecture, windows_build) = match &target {
            Ok(target) => (
                check(
                    "ready",
                    "Windows detected. Jinx keeps inference on this computer.",
                    Some("windows".to_owned()),
                ),
                check(
                    "ready",
                    "Supported Windows architecture detected.",
                    Some(target.arch.clone()),
                ),
                check(
                    "ready",
                    "Windows 11 build meets the desktop target.",
                    Some(target.windows_build.to_string()),
                ),
            ),
            Err(error) => (
                check(
                    "attention",
                    &format!("Could not verify Windows compatibility: {error}"),
                    None,
                ),
                check("attention", "Architecture could not be verified.", None),
                check("attention", "Windows build could not be verified.", None),
            ),
        };
        let driver = match detect_nvidia_driver() {
            Some(version) => check(
                "ready",
                "NVIDIA driver detected. Jinx never installs or changes drivers.",
                Some(version),
            ),
            None => check(
                "unavailable",
                concat!(
                    "No compatible NVIDIA GPU and driver were detected. ",
                    "This desktop beta requires NVIDIA for local runtime staging; ",
                    "Jinx never installs drivers.",
                ),
                None,
            ),
        };
        let disk_path = selected_library
            .as_deref()
            .map(PathBuf::from)
            .or_else(|| app.app_data_dir().ok())
            .unwrap_or_else(|| PathBuf::from("."));
        let disk_path = if disk_path.exists() {
            disk_path
        } else {
            disk_path.parent().unwrap_or(&disk_path).to_path_buf()
        };
        let disk = match disk_free_bytes(&disk_path) {
            Ok(bytes) => check(
                "ready",
                "Free space detected. The exact runtime/model total appears before download.",
                Some(format_bytes(bytes)),
            ),
            Err(error) => check(
                "attention",
                &format!("Could not check free space: {error}"),
                None,
            ),
        };
        let overall =
            preflight_overall(&driver, &[&platform, &architecture, &windows_build, &disk]);
        PreflightReport {
            overall: overall.to_owned(),
            selected_library,
            platform,
            architecture,
            windows_build,
            nvidia_driver: driver,
            disk,
            network,
        }
    }
}

fn check(status: &str, detail: &str, value: Option<String>) -> PreflightCheck {
    PreflightCheck {
        status: status.to_owned(),
        detail: detail.to_owned(),
        value,
    }
}

fn preflight_overall(driver: &PreflightCheck, required_checks: &[&PreflightCheck]) -> &'static str {
    if driver.status == "unavailable" {
        return "unsupported";
    }
    if required_checks.iter().all(|item| item.status == "ready") && driver.status == "ready" {
        "ready"
    } else {
        "attention"
    }
}

fn same_or_child(path: &Path, parent: &Path) -> bool {
    #[cfg(windows)]
    {
        let normalize = |candidate: &Path| {
            candidate
                .to_string_lossy()
                .replace('\\', "/")
                .trim_end_matches('/')
                .to_ascii_lowercase()
        };
        let path = normalize(path);
        let parent = normalize(parent);
        path == parent || path.starts_with(&(parent + "/"))
    }
    #[cfg(not(windows))]
    {
        path == parent || path.starts_with(parent)
    }
}

fn format_bytes(bytes: u64) -> String {
    const UNITS: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut value = bytes as f64;
    let mut unit = 0;
    while value >= 1024.0 && unit < UNITS.len() - 1 {
        value /= 1024.0;
        unit += 1;
    }
    if unit == 0 {
        format!("{} {} available", bytes, UNITS[unit])
    } else {
        format!("{value:.1} {} available", UNITS[unit])
    }
}

fn ensure_directory(path: &Path) -> Result<(), String> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            Err("onboarding state directory cannot be a symbolic link".to_owned())
        }
        Ok(metadata) if metadata.is_dir() => Ok(()),
        Ok(_) => Err("onboarding state path must be a directory".to_owned()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            fs::create_dir_all(path)
                .map_err(|error| format!("could not create onboarding state directory: {error}"))?;
            ensure_directory(path)
        }
        Err(error) => Err(format!(
            "could not inspect onboarding state directory: {error}"
        )),
    }
}

fn reject_path(path: &Path, allow_directory: bool) -> Result<(), String> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            Err("onboarding state path cannot be a symbolic link".to_owned())
        }
        Ok(metadata) if metadata.is_file() || (allow_directory && metadata.is_dir()) => Ok(()),
        Ok(_) => Err("onboarding state path has an unsupported file type".to_owned()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(format!("could not inspect onboarding state path: {error}")),
    }
}

fn remove_file(path: &Path) -> Result<(), String> {
    reject_path(path, false)?;
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(format!("could not remove stale onboarding state: {error}")),
    }
}

#[cfg(not(windows))]
fn replace_file(from: &Path, to: &Path) -> Result<(), String> {
    fs::rename(from, to).map_err(|error| format!("could not promote onboarding state: {error}"))
}

#[cfg(windows)]
fn replace_file(from: &Path, to: &Path) -> Result<(), String> {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Storage::FileSystem::{
        MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH,
    };

    let from: Vec<u16> = from
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let to: Vec<u16> = to
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let result = unsafe {
        MoveFileExW(
            from.as_ptr(),
            to.as_ptr(),
            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
        )
    };
    if result == 0 {
        return Err(format!(
            "could not promote onboarding state: {}",
            std::io::Error::last_os_error()
        ));
    }
    Ok(())
}

fn to_string(error: String) -> String {
    error
}

#[cfg(windows)]
fn detect_nvidia_driver() -> Option<String> {
    let executable = [
        Path::new(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"),
        Path::new(r"C:\Windows\System32\nvidia-smi.exe"),
    ]
    .into_iter()
    .find(|path| path.is_file())?;
    let output = std::process::Command::new(executable)
        .args([
            "--query-gpu=driver_version",
            "--format=csv,noheader,nounits",
        ])
        .output()
        .ok()?;
    if !output.status.success() {
        return None;
    }
    let output_text = String::from_utf8_lossy(&output.stdout);
    let version = output_text
        .lines()
        .next()
        .map(str::trim)
        .filter(|version| !version.is_empty())?;
    Some(version.to_owned())
}

fn lock<'a, T>(mutex: &'a Mutex<T>) -> MutexGuard<'a, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

#[cfg(windows)]
fn disk_free_bytes(path: &Path) -> Result<u64, String> {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Storage::FileSystem::GetDiskFreeSpaceExW;

    let path: Vec<u16> = path
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let mut available = 0_u64;
    let mut total = 0_u64;
    let mut free = 0_u64;
    let result =
        unsafe { GetDiskFreeSpaceExW(path.as_ptr(), &mut available, &mut total, &mut free) };
    if result == 0 {
        return Err(std::io::Error::last_os_error().to_string());
    }
    Ok(available)
}

#[cfg(test)]
mod tests {
    use super::*;

    struct TestApp {
        app_data_dir: PathBuf,
    }

    impl OnboardingApp for TestApp {
        fn app_data_dir(&self) -> Result<PathBuf, String> {
            Ok(self.app_data_dir.clone())
        }
    }

    #[test]
    fn stages_are_ordered_and_unknown_values_reject() {
        assert_eq!(stage_index("welcome"), Some(0));
        assert_eq!(stage_index("workspace"), Some(5));
        assert!(validate_stage("not-a-stage").is_err());
    }

    #[test]
    fn starter_model_never_claims_installation_without_catalog() {
        let status = starter_model_status();
        assert_eq!(status.status, "pending");
        assert!(!status.installed);
        assert!(status.model_id.is_none());
    }

    #[test]
    fn byte_format_is_human_readable() {
        assert_eq!(format_bytes(512), "512 B available");
        assert!(format_bytes(1024 * 1024 * 1024).contains("GB available"));
    }

    #[test]
    fn missing_nvidia_driver_is_explicitly_unsupported() {
        let driver = check(
            "unavailable",
            "No compatible NVIDIA GPU was detected.",
            None,
        );
        let platform = check("ready", "Windows detected.", None);
        let architecture = check("ready", "Supported architecture.", None);
        let windows_build = check("ready", "Supported Windows build.", None);
        let disk = check("ready", "Free space detected.", None);

        assert_eq!(
            preflight_overall(&driver, &[&platform, &architecture, &windows_build, &disk]),
            "unsupported"
        );
    }

    #[test]
    fn invalid_library_preflight_clears_persisted_readiness() {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("system clock is after the Unix epoch")
            .as_nanos();
        let app_data = std::env::temp_dir().join(format!(
            "jinx-onboarding-test-{}-{}",
            std::process::id(),
            nonce
        ));
        let app = TestApp {
            app_data_dir: app_data.clone(),
        };
        let initial = OnboardingState {
            preflight_completed: true,
            ..OnboardingState::default()
        };
        write_state(&app, &initial).expect("initial onboarding state writes");

        let missing_library = app_data.join("missing-library");
        let report = OnboardingManager::default()
            .preflight(&app, Some(missing_library.to_string_lossy().into_owned()))
            .expect("invalid Library returns a report");
        assert_eq!(report.overall, "attention");
        let reloaded = read_state(&app).expect("onboarding state reloads");
        assert!(!reloaded.preflight_completed);

        fs::remove_dir_all(app_data).expect("test app data is removed");
    }

    #[test]
    fn first_chat_receipt_accepts_only_opaque_identifiers() {
        assert!(valid_model_key("qwen3:8b"));
        assert!(valid_session_id("0123456789abcdef0123456789abcdef"));
        assert!(!valid_session_id("first-chat"));
        assert!(!valid_model_key("model with spaces"));
    }

    #[test]
    fn completion_receipt_contains_no_prompt_or_reply_content() {
        let state = OnboardingState {
            version: STATE_VERSION,
            stage: "workspace".to_owned(),
            library_path: Some("C:\\Jinx Library".to_owned()),
            preflight_completed: true,
            starter_model_key: Some("qwen3:8b".to_owned()),
            starter_download_job_id: None,
            first_chat_session_id: Some("0123456789abcdef0123456789abcdef".to_owned()),
            completion: Some(OnboardingCompletion {
                version: COMPLETION_VERSION,
                session_id: "0123456789abcdef0123456789abcdef".to_owned(),
                model_key: "qwen3:8b".to_owned(),
                completed_at_unix: 1,
            }),
        };
        let encoded = serde_json::to_string(&state).expect("state serializes");
        assert!(encoded.contains("firstChatSessionId"));
        assert!(encoded.contains("completedAtUnix"));
        assert!(!encoded.contains("prompt"));
        assert!(!encoded.contains("reply"));
        assert!(!encoded.contains("message"));
    }

    #[test]
    fn completion_validation_rejects_invalid_opaque_session_reference() {
        let state = OnboardingState {
            first_chat_session_id: Some("first-chat".to_owned()),
            ..OnboardingState::default()
        };
        assert_eq!(
            validate_state_receipt(&state),
            Err("onboarding state contains an invalid first chat session".to_owned())
        );
    }

    #[test]
    fn legacy_state_deserializes_without_completion_fields() {
        let state: OnboardingState = serde_json::from_value(serde_json::json!({
            "version": 1,
            "stage": "starter",
            "libraryPath": "C:\\Jinx Library",
            "preflightCompleted": true,
            "starterModelKey": "qwen3:8b",
            "starterDownloadJobId": null
        }))
        .expect("legacy state remains readable");
        assert!(state.first_chat_session_id.is_none());
        assert!(state.completion.is_none());
    }
}
