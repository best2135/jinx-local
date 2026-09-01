//! Privacy-safe native diagnostics for the desktop shell.
//!
//! This module is intentionally a pure merge and sanitization boundary.  The
//! lifecycle managers remain the owners of processes, manifests, updates, and
//! credentials; callers inject their already-available status values here.
//! Nothing in this module reads the filesystem, environment, child-process
//! output, databases, or credential stores.  The resulting DTO is safe to
//! return from a Tauri command and can be explicitly saved as a
//! user-reviewed JSON support bundle named `native-diagnostics.json`.

use std::{
    fs::{self, OpenOptions},
    io::{self, Write},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

use serde::Serialize;
use tauri_plugin_dialog::{DialogExt, FilePath};

use crate::{
    components::{CapabilitiesStatus, ComponentsStatus},
    runtime::RuntimeStatus,
    update::UpdateStatus,
};

pub(crate) const NATIVE_DIAGNOSTICS_CONTRACT_VERSION: u8 = 1;
pub(crate) const SUPPORT_BUNDLE_FILE_NAME: &str = "native-diagnostics.json";
pub(crate) const MAX_LOG_LINES: usize = 40;
pub(crate) const MAX_LOG_LINE_CHARS: usize = 240;
pub(crate) const MAX_ERROR_CHARS: usize = 500;
pub(crate) const MAX_IDENTIFIER_CHARS: usize = 120;
const SUPPORT_BUNDLE_EXTENSION: &str = "json";
const MAX_SUPPORT_BUNDLE_BYTES: usize = 2 * 1024 * 1024;
const MAX_FILENAME_BYTES: usize = 240;
const MAX_COMPONENTS: usize = 16;
const MAX_CAPABILITIES: usize = 16;
// Reject an oversized untrusted value as a whole instead of copying it before
// truncation.  Keeping the fallback also means a secret beyond the limit can
// never survive into the exported snapshot.
const MAX_SANITIZE_INPUT_CHARS: usize = 16 * 1024;

/// Unserialized input copied from native managers.
///
/// These types deliberately do not derive `Serialize`: values may still be
/// raw exception text supplied by a child process or dependency.  Only the
/// sanitized output types below cross the Tauri boundary.
#[derive(Debug, Clone)]
pub(crate) struct NativeDiagnosticsInput {
    pub(crate) collected_at: String,
    pub(crate) app_version: String,
    pub(crate) runtime_manifest_version: Option<String>,
    pub(crate) runtime: NativeRuntimeInput,
    pub(crate) components: Vec<NativeComponentInput>,
    pub(crate) capabilities: Vec<NativeCapabilityInput>,
    pub(crate) updater: NativeUpdaterInput,
}

#[derive(Debug, Clone)]
pub(crate) struct NativeRuntimeInput {
    pub(crate) phase: String,
    pub(crate) restart_attempts: u8,
    pub(crate) error: Option<String>,
    pub(crate) log_tail: Vec<String>,
}

#[derive(Debug, Clone)]
pub(crate) struct NativeComponentInput {
    pub(crate) name: String,
    pub(crate) phase: String,
    pub(crate) version: Option<String>,
    pub(crate) healthy: bool,
    pub(crate) restart_attempts: u8,
    pub(crate) error: Option<String>,
    pub(crate) log_tail: Vec<String>,
}

#[derive(Debug, Clone)]
pub(crate) struct NativeCapabilityInput {
    pub(crate) name: String,
    pub(crate) status: String,
    pub(crate) reason: Option<String>,
}

#[derive(Debug, Clone)]
pub(crate) struct NativeUpdaterInput {
    pub(crate) phase: String,
    pub(crate) channel: String,
    pub(crate) beta_opt_in: bool,
    pub(crate) current_app_version: String,
    pub(crate) current_runtime_manifest_version: String,
    pub(crate) current_catalog_version: String,
    pub(crate) action: Option<String>,
    pub(crate) mandatory: bool,
    pub(crate) requires_restart: bool,
    pub(crate) active_jobs: bool,
    pub(crate) active_transfers: bool,
    pub(crate) pending_apply: bool,
    pub(crate) can_rollback: bool,
    pub(crate) production_trust_ready: bool,
    pub(crate) error: Option<String>,
}

impl NativeDiagnosticsInput {
    /// Copy only non-secret fields from the current native manager status.
    /// Ports, loopback URLs, and the runtime access token are intentionally not
    /// copied even though they are present in the manager status types.
    pub(crate) fn from_statuses(
        collected_at: impl Into<String>,
        app_version: impl Into<String>,
        runtime_manifest_version: Option<String>,
        runtime: &RuntimeStatus,
        components: &ComponentsStatus,
        updater: &UpdateStatus,
    ) -> Self {
        Self {
            collected_at: collected_at.into(),
            app_version: app_version.into(),
            runtime_manifest_version,
            runtime: NativeRuntimeInput {
                phase: runtime.phase.clone(),
                restart_attempts: runtime.restart_attempts,
                error: runtime.error.clone(),
                log_tail: runtime.log_tail.clone(),
            },
            components: components
                .components
                .iter()
                .map(|component| NativeComponentInput {
                    name: component.name.clone(),
                    phase: component.phase.clone(),
                    version: component.version.clone(),
                    healthy: component.healthy,
                    restart_attempts: component.restart_attempts,
                    error: component.error.clone(),
                    log_tail: component.log_tail.clone(),
                })
                .collect(),
            capabilities: capability_inputs(&components.capabilities),
            updater: NativeUpdaterInput {
                phase: updater.phase.clone(),
                channel: updater.channel.clone(),
                beta_opt_in: updater.beta_opt_in,
                current_app_version: updater.current_app_version.clone(),
                current_runtime_manifest_version: updater.current_runtime_manifest_version.clone(),
                current_catalog_version: updater.current_catalog_version.clone(),
                action: updater.action.clone(),
                mandatory: updater.mandatory,
                requires_restart: updater.requires_restart,
                active_jobs: updater.active_jobs,
                active_transfers: updater.active_transfers,
                pending_apply: updater.pending_apply,
                can_rollback: updater.can_rollback,
                production_trust_ready: updater.production_trust_ready,
                error: updater.error.clone(),
            },
        }
    }
}

fn capability_inputs(capabilities: &CapabilitiesStatus) -> Vec<NativeCapabilityInput> {
    [
        ("chat", &capabilities.chat),
        ("image", &capabilities.image),
        ("video", &capabilities.video),
    ]
    .into_iter()
    .map(|(name, capability)| NativeCapabilityInput {
        name: name.to_owned(),
        status: capability.status.clone(),
        reason: capability.reason.clone(),
    })
    .collect()
}

/// Stateless collector.  Injecting `NativeDiagnosticsInput` keeps this module
/// testable and lets the Tauri command choose exactly when to read each native
/// manager, without giving the collector access to secrets or filesystem APIs.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct NativeDiagnosticsCollector;

impl NativeDiagnosticsCollector {
    pub(crate) fn collect(&self, input: NativeDiagnosticsInput) -> NativeDiagnosticsSnapshot {
        let runtime = NativeRuntimeStatus {
            phase: safe_status(&input.runtime.phase, "unknown"),
            restart_attempts: input.runtime.restart_attempts,
            error: input
                .runtime
                .error
                .as_deref()
                .map(|value| safe_error(value, "Runtime failed without additional detail.")),
            log_tail: safe_log_tail(&input.runtime.log_tail),
        };

        let components = input
            .components
            .iter()
            .take(MAX_COMPONENTS)
            .map(|component| NativeComponentStatus {
                name: safe_identifier(&component.name, "local component"),
                phase: safe_status(&component.phase, "unknown"),
                version: component
                    .version
                    .as_deref()
                    .map(|value| safe_version(value)),
                healthy: component.healthy,
                restart_attempts: component.restart_attempts,
                error: component
                    .error
                    .as_deref()
                    .map(|value| safe_error(value, "Component failed without additional detail.")),
                log_tail: safe_log_tail(&component.log_tail),
            })
            .collect::<Vec<_>>();

        let capabilities = input
            .capabilities
            .iter()
            .take(MAX_CAPABILITIES)
            .map(|capability| NativeCapabilityStatus {
                name: safe_identifier(&capability.name, "capability"),
                status: safe_status(&capability.status, "unavailable"),
                reason: capability
                    .reason
                    .as_deref()
                    .map(|value| safe_error(value, "Capability is unavailable.")),
            })
            .collect::<Vec<_>>();

        let updater = NativeUpdaterStatus {
            phase: safe_status(&input.updater.phase, "unknown"),
            channel: safe_status(&input.updater.channel, "unknown"),
            beta_opt_in: input.updater.beta_opt_in,
            current_app_version: safe_version(&input.updater.current_app_version),
            current_runtime_manifest_version: safe_version(
                &input.updater.current_runtime_manifest_version,
            ),
            current_catalog_version: safe_version(&input.updater.current_catalog_version),
            action: input
                .updater
                .action
                .as_deref()
                .map(|value| safe_status(value, "unknown")),
            mandatory: input.updater.mandatory,
            requires_restart: input.updater.requires_restart,
            active_jobs: input.updater.active_jobs,
            active_transfers: input.updater.active_transfers,
            pending_apply: input.updater.pending_apply,
            can_rollback: input.updater.can_rollback,
            production_trust_ready: input.updater.production_trust_ready,
            error: input
                .updater
                .error
                .as_deref()
                .map(|value| safe_error(value, "Updater failed without additional detail.")),
        };

        let repair_actions = repair_actions(&runtime, &components, &updater);

        NativeDiagnosticsSnapshot {
            contract_version: NATIVE_DIAGNOSTICS_CONTRACT_VERSION,
            collected_at: safe_timestamp(&input.collected_at),
            app_version: safe_version(&input.app_version),
            runtime_manifest_version: input.runtime_manifest_version.as_deref().map(safe_version),
            runtime,
            components,
            capabilities,
            updater,
            repair_actions,
        }
    }
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct NativeDiagnosticsSnapshot {
    pub(crate) contract_version: u8,
    pub(crate) collected_at: String,
    pub(crate) app_version: String,
    pub(crate) runtime_manifest_version: Option<String>,
    pub(crate) runtime: NativeRuntimeStatus,
    pub(crate) components: Vec<NativeComponentStatus>,
    pub(crate) capabilities: Vec<NativeCapabilityStatus>,
    pub(crate) updater: NativeUpdaterStatus,
    pub(crate) repair_actions: Vec<NativeRepairAction>,
}

impl NativeDiagnosticsSnapshot {
    /// Serialize the already-sanitized DTO for the user-reviewed support
    /// bundle.  This never writes or uploads anything by itself.
    pub(crate) fn support_bundle_json(&self) -> Result<Vec<u8>, serde_json::Error> {
        serde_json::to_vec_pretty(self)
    }

    pub(crate) fn support_bundle_file_name() -> &'static str {
        SUPPORT_BUNDLE_FILE_NAME
    }
}

/// Prompt for a destination and atomically write the already-sanitized native
/// snapshot as a reviewable JSON support bundle.  The native command owns
/// snapshot collection, so the webview cannot substitute arbitrary content.
/// `Ok(false)` is an intentional no-op for dialog cancellation.
pub(crate) fn save_support_bundle(
    app: &tauri::AppHandle,
    window: &tauri::WebviewWindow,
    snapshot: &NativeDiagnosticsSnapshot,
) -> Result<bool, String> {
    let bytes = snapshot
        .support_bundle_json()
        .map_err(|_| "could not serialize the support bundle".to_owned())?;
    if bytes.len() > MAX_SUPPORT_BUNDLE_BYTES {
        return Err("the support bundle is too large to save".to_owned());
    }

    let selected = app
        .dialog()
        .file()
        .set_parent(window)
        .set_title("Save Jinx support bundle")
        .set_file_name(SUPPORT_BUNDLE_FILE_NAME)
        .add_filter("Jinx support bundle", &[SUPPORT_BUNDLE_EXTENSION])
        .blocking_save_file();
    let Some(selected) = selected else {
        return Ok(false);
    };

    let path = selected_support_bundle_path(selected)?;
    write_support_bundle_atomically(&path, &bytes)?;
    Ok(true)
}

fn selected_support_bundle_path(file_path: FilePath) -> Result<PathBuf, String> {
    let mut path = file_path
        .into_path()
        .map_err(|_| "the selected support-bundle path could not be read".to_owned())?;
    if !path.is_absolute() {
        return Err("the selected support-bundle path must be absolute".to_owned());
    }
    let filename = path
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| "the support-bundle filename is invalid".to_owned())?;
    let normalized = normalize_support_bundle_filename(filename)?;
    if normalized != filename {
        path.set_file_name(normalized);
    }
    validate_support_bundle_destination(&path)?;
    Ok(path)
}

fn normalize_support_bundle_filename(filename: &str) -> Result<String, String> {
    let trimmed = filename.trim();
    if filename != trimmed
        || trimmed.is_empty()
        || trimmed.len() > MAX_FILENAME_BYTES
        || trimmed == "."
        || trimmed == ".."
        || trimmed.ends_with('.')
        || trimmed.ends_with(' ')
        || trimmed.contains('/')
        || trimmed.contains('\\')
        || trimmed.contains('\0')
        || trimmed.chars().any(|character| {
            character.is_control() || matches!(character, '<' | '>' | ':' | '"' | '|' | '?' | '*')
        })
    {
        return Err("the support-bundle filename is invalid".to_owned());
    }

    let stem = trimmed.rsplit_once('.').map_or(trimmed, |(stem, _)| stem);
    if stem
        .as_bytes()
        .last()
        .is_some_and(|character| matches!(character, b'.' | b' '))
    {
        return Err("the support-bundle filename is invalid".to_owned());
    }
    let stem = stem.to_ascii_uppercase();
    if matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        || (stem.len() == 4
            && (stem.starts_with("COM") || stem.starts_with("LPT"))
            && stem[3..]
                .chars()
                .all(|character| character.is_ascii_digit()))
    {
        return Err("the support-bundle filename is reserved by Windows".to_owned());
    }

    let mut path = PathBuf::from(trimmed);
    match path.extension().and_then(|extension| extension.to_str()) {
        Some(extension) if extension.eq_ignore_ascii_case(SUPPORT_BUNDLE_EXTENSION) => {}
        None => {
            path.set_extension(SUPPORT_BUNDLE_EXTENSION);
        }
        _ => return Err("the support-bundle filename must use the .json extension".to_owned()),
    }
    path.file_name()
        .and_then(|name| name.to_str())
        .map(str::to_owned)
        .ok_or_else(|| "the support-bundle filename is invalid".to_owned())
}

fn validate_support_bundle_destination(path: &Path) -> Result<(), String> {
    if !path.is_absolute() {
        return Err("the support-bundle destination must be absolute".to_owned());
    }
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .ok_or_else(|| "the support-bundle destination is invalid".to_owned())?;
    validate_real_parent(parent)?;
    if let Ok(metadata) = fs::symlink_metadata(path) {
        if is_reparse_point(path, &metadata) || !metadata.is_file() {
            return Err("the support-bundle destination is not a regular file".to_owned());
        }
    }
    Ok(())
}

fn validate_real_parent(parent: &Path) -> Result<(), String> {
    let mut current = parent;
    loop {
        let metadata = fs::symlink_metadata(current)
            .map_err(|_| "the support-bundle destination folder could not be read".to_owned())?;
        if is_reparse_point(current, &metadata) || !metadata.is_dir() {
            return Err("the support-bundle destination folder is not a real folder".to_owned());
        }

        let Some(next) = current.parent() else {
            break;
        };
        if next == current {
            break;
        }
        current = next;
    }
    Ok(())
}

#[cfg(windows)]
fn is_reparse_point(path: &Path, metadata: &fs::Metadata) -> bool {
    use std::os::windows::ffi::OsStrExt;

    use windows_sys::Win32::Storage::FileSystem::{
        GetFileAttributesW, FILE_ATTRIBUTE_REPARSE_POINT, INVALID_FILE_ATTRIBUTES,
    };

    if metadata.file_type().is_symlink() {
        return true;
    }
    let wide = path
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect::<Vec<_>>();
    let attributes = unsafe { GetFileAttributesW(wide.as_ptr()) };
    attributes != INVALID_FILE_ATTRIBUTES && attributes & FILE_ATTRIBUTE_REPARSE_POINT != 0
}

#[cfg(not(windows))]
fn is_reparse_point(_path: &Path, metadata: &fs::Metadata) -> bool {
    metadata.file_type().is_symlink()
}

fn write_support_bundle_atomically(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let nonce = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or_default();
    let temporary =
        path.with_file_name(format!(".jinx-support-{}-{nonce}.part", std::process::id()));
    let result = (|| {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temporary)
            .map_err(|_| "could not stage the support bundle".to_owned())?;
        file.write_all(bytes)
            .and_then(|_| file.sync_all())
            .map_err(|_| "could not write the support bundle".to_owned())?;
        drop(file);
        replace_file_atomically(&temporary, path)
            .map_err(|_| "could not finish saving the support bundle".to_owned())
    })();
    if result.is_err() {
        let _ = fs::remove_file(&temporary);
    }
    result
}

#[cfg(windows)]
fn replace_file_atomically(from: &Path, to: &Path) -> io::Result<()> {
    use std::os::windows::ffi::OsStrExt;

    use windows_sys::Win32::Storage::FileSystem::{
        MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH,
    };

    let from_wide = from
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect::<Vec<_>>();
    let to_wide = to
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect::<Vec<_>>();
    let moved = unsafe {
        MoveFileExW(
            from_wide.as_ptr(),
            to_wide.as_ptr(),
            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
        )
    };
    if moved == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

#[cfg(not(windows))]
fn replace_file_atomically(from: &Path, to: &Path) -> io::Result<()> {
    fs::rename(from, to)
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct NativeRuntimeStatus {
    pub(crate) phase: String,
    pub(crate) restart_attempts: u8,
    pub(crate) error: Option<String>,
    pub(crate) log_tail: Vec<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct NativeComponentStatus {
    pub(crate) name: String,
    pub(crate) phase: String,
    pub(crate) version: Option<String>,
    pub(crate) healthy: bool,
    pub(crate) restart_attempts: u8,
    pub(crate) error: Option<String>,
    pub(crate) log_tail: Vec<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct NativeCapabilityStatus {
    pub(crate) name: String,
    pub(crate) status: String,
    pub(crate) reason: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct NativeUpdaterStatus {
    pub(crate) phase: String,
    pub(crate) channel: String,
    pub(crate) beta_opt_in: bool,
    pub(crate) current_app_version: String,
    pub(crate) current_runtime_manifest_version: String,
    pub(crate) current_catalog_version: String,
    pub(crate) action: Option<String>,
    pub(crate) mandatory: bool,
    pub(crate) requires_restart: bool,
    pub(crate) active_jobs: bool,
    pub(crate) active_transfers: bool,
    pub(crate) pending_apply: bool,
    pub(crate) can_rollback: bool,
    pub(crate) production_trust_ready: bool,
    pub(crate) error: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub(crate) struct NativeRepairAction {
    pub(crate) id: String,
    pub(crate) command: String,
    pub(crate) label: String,
    pub(crate) status: String,
    pub(crate) description: String,
    pub(crate) reason: Option<String>,
}

fn repair_actions(
    runtime: &NativeRuntimeStatus,
    components: &[NativeComponentStatus],
    updater: &NativeUpdaterStatus,
) -> Vec<NativeRepairAction> {
    let runtime_needs_repair = runtime.phase == "error"
        || runtime.phase == "stopped"
        || components.iter().any(|component| {
            !component.healthy || matches!(component.phase.as_str(), "failed" | "unavailable")
        });

    let restart_status = if runtime.phase == "starting" {
        (
            "unavailable",
            Some("Wait for the current runtime start attempt to finish."),
        )
    } else if runtime_needs_repair {
        ("supported", None)
    } else {
        (
            "unavailable",
            Some("The local runtime is healthy; no restart is needed."),
        )
    };

    let rollback_status =
        if updater.can_rollback && !updater.active_jobs && !updater.active_transfers {
            ("supported", None)
        } else if updater.active_jobs || updater.active_transfers {
            (
                "unavailable",
                Some("Finish active local work before rolling back an update."),
            )
        } else if !updater.can_rollback {
            (
                "unavailable",
                Some("No verified rollback release is available."),
            )
        } else {
            ("unavailable", Some("Rollback is not currently available."))
        };

    let manifest_repair_status = if runtime.phase == "starting" {
        (
            "unavailable",
            Some("Wait for the current runtime start attempt to finish."),
        )
    } else if runtime_needs_repair {
        ("supported", None)
    } else {
        (
            "unavailable",
            Some("The staged runtime is healthy; no file repair is needed."),
        )
    };

    vec![
        action(
            "check-again",
            "native_diagnostics_snapshot",
            "Check again",
            "Run a fresh native diagnostics snapshot.",
            "supported",
            None,
        ),
        action(
            "restart-runtime",
            "runtime_restart",
            "Restart local AI",
            "Restart the Jinx-managed local runtime after a failed start.",
            restart_status.0,
            restart_status.1,
        ),
        action(
            "repair-runtime-manifest",
            "runtime_manifest_repair",
            "Repair runtime files",
            "Reconcile staged runtime files against the signed manifest.",
            manifest_repair_status.0,
            manifest_repair_status.1,
        ),
        action(
            "rollback-update",
            "update_rollback",
            "Roll back update",
            "Prepare the last verified compatible release for restart.",
            rollback_status.0,
            rollback_status.1,
        ),
    ]
}

fn action(
    id: &str,
    command: &str,
    label: &str,
    description: &str,
    status: &str,
    reason: Option<&str>,
) -> NativeRepairAction {
    NativeRepairAction {
        id: id.to_owned(),
        command: command.to_owned(),
        label: label.to_owned(),
        status: status.to_owned(),
        description: description.to_owned(),
        reason: reason.map(str::to_owned),
    }
}

fn safe_log_tail(lines: &[String]) -> Vec<String> {
    let start = lines.len().saturating_sub(MAX_LOG_LINES);
    lines[start..]
        .iter()
        .filter_map(|line| {
            if looks_like_command_line(line) {
                return Some("<redacted command line>".to_owned());
            }
            let value = safe_text(line, "", MAX_LOG_LINE_CHARS);
            (!value.is_empty()).then_some(value)
        })
        .collect()
}

fn safe_identifier(value: &str, fallback: &str) -> String {
    safe_token(value, fallback, MAX_IDENTIFIER_CHARS)
}

fn safe_status(value: &str, fallback: &str) -> String {
    safe_token(value, fallback, 80)
}

fn safe_version(value: &str) -> String {
    safe_token(value, "unknown", 120)
}

fn safe_error(value: &str, fallback: &str) -> String {
    safe_text(value, fallback, MAX_ERROR_CHARS)
}

fn safe_timestamp(value: &str) -> String {
    let sanitized = safe_text(value, "unknown time", 40);
    if sanitized.chars().all(|character| {
        character.is_ascii_digit() || matches!(character, 'T' | 'Z' | '-' | ':' | '+' | '.')
    }) {
        sanitized
    } else {
        "unknown time".to_owned()
    }
}

fn safe_token(value: &str, fallback: &str, limit: usize) -> String {
    let sanitized = safe_text(value, fallback, limit);
    if sanitized.chars().all(|character| {
        character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-' | ':' | '+')
    }) {
        sanitized
    } else {
        fallback.to_owned()
    }
}

/// Remove secrets, user-content assignments, absolute paths, and quoted
/// literals from untrusted native text before it enters the DTO.
fn safe_text(value: &str, fallback: &str, limit: usize) -> String {
    if value.chars().nth(MAX_SANITIZE_INPUT_CHARS).is_some() {
        return fallback.to_owned();
    }
    let mut text = value
        .chars()
        .map(|character| {
            if character.is_control() {
                ' '
            } else {
                character
            }
        })
        .collect::<String>();

    // Redact bearer tokens before option sanitization can replace the
    // `Bearer` marker and leave the token as an otherwise ordinary argument.
    text = redact_bearer(&text);

    for key in [
        "api_shared_secret",
        "api-shared-secret",
        "api_key",
        "api-key",
        "api_secret",
        "api-secret",
        "client_secret",
        "client-secret",
        "access_token",
        "access-token",
        "refresh_token",
        "refresh-token",
        "internal_secret",
        "internal-secret",
        "authorization",
        "cookie",
        "hf_token",
        "hf-token",
        "password",
        "secret",
        "token",
    ] {
        // Sensitive assignments may contain schemes (for example
        // `Authorization: Basic <value>`) or delimiters that are not safely
        // tokenized here.  Once a secret marker is present, discard the rest
        // of that diagnostic line rather than risk preserving a credential.
        text = redact_assignment(&text, key, true);
        text = redact_cli_option(&text, key, true);
    }
    for key in [
        "prompt",
        "message",
        "conversation",
        "content",
        "attachment",
        "params_json",
        "system_prompt",
        "backstory",
    ] {
        text = redact_assignment(&text, key, true);
        text = redact_cli_option(&text, key, true);
        text = redact_cli_option(&text, &key.replace('_', "-"), true);
    }

    text = redact_absolute_paths(&text);
    text = redact_quoted_literals(&text);
    text = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if text.is_empty() {
        return fallback.to_owned();
    }
    truncate(&text, limit)
}

fn redact_assignment(input: &str, key: &str, consume_to_end: bool) -> String {
    let lower = input.to_ascii_lowercase();
    let key_lower = key.to_ascii_lowercase();
    let mut cursor = 0;
    let mut output_cursor = 0;
    let mut redacted = String::with_capacity(input.len());
    while let Some(relative) = lower[cursor..].find(&key_lower) {
        let start = cursor + relative;
        let end = start + key_lower.len();
        let is_cli_option = is_cli_option_start(input, start);
        let boundary_before = start == 0
            || !input[..start]
                .chars()
                .next_back()
                .is_some_and(|character| character.is_ascii_alphanumeric() || character == '_');
        let boundary_after = end == input.len()
            || !input[end..]
                .chars()
                .next()
                .is_some_and(|character| character.is_ascii_alphanumeric() || character == '_');
        if is_cli_option || !boundary_before || !boundary_after {
            cursor = end;
            continue;
        }
        let mut value_start = end;
        while value_start < input.len()
            && input[value_start..]
                .chars()
                .next()
                .map_or(false, |character| character.is_whitespace())
        {
            value_start += input[value_start..].chars().next().unwrap().len_utf8();
        }
        if !matches!(input[value_start..].chars().next(), Some('=' | ':')) {
            cursor = end;
            continue;
        }
        value_start += 1;
        while value_start < input.len()
            && input[value_start..]
                .chars()
                .next()
                .map_or(false, |character| character.is_whitespace())
        {
            value_start += input[value_start..].chars().next().unwrap().len_utf8();
        }
        let value_end = if consume_to_end {
            input.len()
        } else if let Some(quote) = input[value_start..]
            .chars()
            .next()
            .filter(|c| *c == '\'' || *c == '"')
        {
            input[value_start + quote.len_utf8()..]
                .find(quote)
                .map(|offset| value_start + quote.len_utf8() + offset + quote.len_utf8())
                .unwrap_or(input.len())
        } else {
            input[value_start..]
                .char_indices()
                .find(|(_, character)| {
                    character.is_whitespace() || matches!(*character, ',' | ';' | ')' | ']' | '}')
                })
                .map(|(offset, _)| value_start + offset)
                .unwrap_or(input.len())
        };
        redacted.push_str(&input[output_cursor..value_start]);
        redacted.push_str("<redacted>");
        output_cursor = value_end;
        if consume_to_end {
            // The rest of a secret assignment is untrusted, but retain only
            // placeholders already produced for paths.
            let placeholders = preserved_redaction_placeholders(&input[value_start..]);
            if !placeholders.is_empty() {
                redacted.push(' ');
                redacted.push_str(&placeholders);
            }
            break;
        }
        cursor = value_end;
    }
    if output_cursor == 0 {
        input.to_owned()
    } else {
        redacted.push_str(&input[output_cursor..]);
        redacted
    }
}

fn redact_cli_option(input: &str, key: &str, consume_to_end: bool) -> String {
    let needle = format!("--{key}");
    let lower = input.to_ascii_lowercase();
    let needle_lower = needle.to_ascii_lowercase();
    let mut cursor = 0;
    let mut output_cursor = 0;
    let mut redacted = String::with_capacity(input.len());
    while let Some(relative) = lower[cursor..].find(&needle_lower) {
        let start = cursor + relative;
        let end = start + needle.len();
        let boundary_before = start == 0
            || !input[..start]
                .chars()
                .next_back()
                .is_some_and(|character| character.is_ascii_alphanumeric() || character == '_');
        let boundary_after = end == input.len()
            || !input[end..]
                .chars()
                .next()
                .is_some_and(|character| character.is_ascii_alphanumeric() || character == '_');
        if !boundary_before || !boundary_after {
            cursor = end;
            continue;
        }
        let mut value_start = end;
        while value_start < input.len()
            && input[value_start..]
                .chars()
                .next()
                .map_or(false, |character| character.is_whitespace())
        {
            value_start += input[value_start..].chars().next().unwrap().len_utf8();
        }
        if value_start < input.len()
            && matches!(input[value_start..].chars().next(), Some('=' | ':'))
        {
            value_start += input[value_start..].chars().next().unwrap().len_utf8();
            while value_start < input.len()
                && input[value_start..]
                    .chars()
                    .next()
                    .is_some_and(|character| character.is_whitespace())
            {
                value_start += input[value_start..].chars().next().unwrap().len_utf8();
            }
        }
        if value_start == end {
            cursor = end;
            continue;
        }
        let (value_end, separator_start) = if consume_to_end {
            next_redactable_cli_option(input, value_start).map_or(
                (input.len(), input.len()),
                |(separator_start, option_start)| (option_start, separator_start),
            )
        } else {
            (
                input[value_start..]
                    .char_indices()
                    .find(|(_, character)| {
                        character.is_whitespace()
                            || matches!(*character, ',' | ';' | ')' | ']' | '}')
                    })
                    .map(|(offset, _)| value_start + offset)
                    .unwrap_or(input.len()),
                input.len(),
            )
        };
        redacted.push_str(&input[output_cursor..value_start]);
        redacted.push_str("<redacted>");
        if consume_to_end && value_end != input.len() {
            redacted.push_str(&input[separator_start..value_end]);
        }
        output_cursor = value_end;
        if consume_to_end {
            // A CLI value may contain spaces; stop at the next recognized
            // sensitive/content option so repeated options retain their
            // deterministic redacted shape without exposing unknown suffixes.
            if value_end == input.len() {
                let placeholders = preserved_redaction_placeholders(&input[value_start..]);
                if !placeholders.is_empty() {
                    redacted.push(' ');
                    redacted.push_str(&placeholders);
                }
            }
            if value_end == input.len() {
                break;
            }
        }
        cursor = value_end;
    }
    if output_cursor == 0 {
        input.to_owned()
    } else {
        redacted.push_str(&input[output_cursor..]);
        redacted
    }
}

fn next_redactable_cli_option(input: &str, value_start: usize) -> Option<(usize, usize)> {
    input[value_start..]
        .char_indices()
        .find_map(|(offset, character)| {
            let option_start = value_start + offset;
            if character != '-'
                || option_start <= value_start
                || !input[option_start..].starts_with("--")
                || !is_cli_option_start(input, option_start + 2)
                || !is_redactable_cli_option(input, option_start)
            {
                return None;
            }
            let mut separator_start = option_start;
            while separator_start > value_start {
                let previous = input[..separator_start].chars().next_back();
                let Some(previous) = previous else {
                    break;
                };
                if !previous.is_whitespace()
                    && !matches!(previous, ',' | ';' | '(' | ')' | '[' | ']' | '{' | '}')
                {
                    break;
                }
                separator_start -= previous.len_utf8();
            }
            Some((separator_start, option_start))
        })
}

fn is_cli_option_start(input: &str, start: usize) -> bool {
    start >= 2
        && input[..start].ends_with("--")
        && (start == 2
            || input[..start - 2]
                .chars()
                .next_back()
                .is_some_and(|character| {
                    character.is_whitespace()
                        || matches!(character, ',' | ';' | '(' | ')' | '[' | ']' | '{' | '}')
                }))
}

fn is_redactable_cli_option(input: &str, start: usize) -> bool {
    let key_start = start + 2;
    let key_end = input[key_start..]
        .char_indices()
        .find(|(_, character)| character.is_whitespace() || matches!(*character, '=' | ':'))
        .map(|(offset, _)| key_start + offset)
        .unwrap_or(input.len());
    let key = &input[key_start..key_end];
    [
        "api_shared_secret",
        "api-shared-secret",
        "api_key",
        "api-key",
        "api_secret",
        "api-secret",
        "client_secret",
        "client-secret",
        "access_token",
        "access-token",
        "refresh_token",
        "refresh-token",
        "internal_secret",
        "internal-secret",
        "authorization",
        "cookie",
        "hf_token",
        "hf-token",
        "password",
        "secret",
        "token",
        "prompt",
        "message",
        "conversation",
        "content",
        "attachment",
        "params_json",
        "params-json",
        "system_prompt",
        "system-prompt",
        "backstory",
    ]
    .iter()
    .any(|candidate| candidate.eq_ignore_ascii_case(key))
}

/// Keep deterministic markers from text discarded after a secret.  Re-running
/// path redaction here lets Windows paths remain represented without retaining
/// any surrounding user content.
fn preserved_redaction_placeholders(value: &str) -> String {
    let sanitized_paths = redact_absolute_paths(value);
    let mut cursor = 0;
    let mut placeholders = Vec::new();
    while let Some((offset, marker)) = ["<path>"]
        .into_iter()
        .filter_map(|marker| {
            sanitized_paths[cursor..]
                .find(marker)
                .map(|relative| (cursor + relative, marker))
        })
        .min_by_key(|(offset, _)| *offset)
    {
        placeholders.push(marker);
        cursor = offset + marker.len();
    }
    placeholders.join(" ")
}

fn redact_bearer(input: &str) -> String {
    let lower = input.to_ascii_lowercase();
    let marker = "bearer ";
    let mut cursor = 0;
    let mut output_cursor = 0;
    let mut redacted = String::with_capacity(input.len());
    while let Some(relative) = lower[cursor..].find(marker) {
        let start = cursor + relative;
        let token_start = start + marker.len();
        let token_end = input[token_start..]
            .char_indices()
            .find(|(_, character)| {
                character.is_whitespace() || matches!(*character, ',' | ';' | ')' | ']' | '}')
            })
            .map(|(offset, _)| token_start + offset)
            .unwrap_or(input.len());
        redacted.push_str(&input[output_cursor..token_start]);
        redacted.push_str("<redacted>");
        output_cursor = token_end;
        cursor = token_end.max(token_start);
    }
    if output_cursor == 0 {
        input.to_owned()
    } else {
        redacted.push_str(&input[output_cursor..]);
        redacted
    }
}

fn looks_like_command_line(value: &str) -> bool {
    let value = value.trim_start();
    [
        "python ",
        "python.exe ",
        "ollama ",
        "ollama.exe ",
        "comfyui ",
        "comfyui.exe ",
        "cmd.exe ",
        "powershell ",
        "powershell.exe ",
        "pwsh ",
        "bash ",
        "sh ",
    ]
    .iter()
    .any(|prefix| {
        value
            .get(..prefix.len())
            .is_some_and(|head| head.eq_ignore_ascii_case(prefix))
    })
}

fn redact_absolute_paths(input: &str) -> String {
    let characters = input.char_indices().collect::<Vec<_>>();
    let mut output = String::with_capacity(input.len());
    let mut cursor = 0;
    let mut index = 0;
    while index < characters.len() {
        let (byte, character) = characters[index];
        let previous = index
            .checked_sub(1)
            .and_then(|value| characters.get(value))
            .map(|(_, c)| *c);
        let windows_drive = character.is_ascii_alphabetic()
            && characters.get(index + 1).is_some_and(|(_, c)| *c == ':')
            && characters
                .get(index + 2)
                .is_some_and(|(_, c)| *c == '/' || *c == '\\');
        let unc = character == '\\' && characters.get(index + 1).is_some_and(|(_, c)| *c == '\\');
        let posix = character == '/'
            && !characters.get(index + 1).is_some_and(|(_, c)| *c == '/')
            && previous.map_or(true, |c| {
                c.is_whitespace() || matches!(c, '(' | '[' | '{' | '=' | ':')
            });
        if windows_drive || unc || posix {
            output.push_str(&input[cursor..byte]);
            output.push_str("<path>");
            let mut end = index
                + if unc {
                    2
                } else if windows_drive {
                    3
                } else {
                    1
                };
            while let Some((_, value)) = characters.get(end) {
                if ((!windows_drive && !unc) && value.is_whitespace())
                    || matches!(*value, ',' | ';' | ')' | ']' | '}' | '"' | '\'')
                {
                    break;
                }
                end += 1;
            }
            cursor = characters
                .get(end)
                .map(|(value, _)| *value)
                .unwrap_or(input.len());
            index = end;
            continue;
        }
        index += 1;
    }
    output.push_str(&input[cursor..]);
    output
}

fn redact_quoted_literals(input: &str) -> String {
    let mut output = String::with_capacity(input.len());
    let mut chars = input.char_indices().peekable();
    let mut cursor = 0;
    while let Some((start, character)) = chars.next() {
        if character != '\'' && character != '"' {
            continue;
        }
        output.push_str(&input[cursor..start]);
        output.push_str("<redacted>");
        let mut escaped = false;
        let mut end = input.len();
        for (offset, value) in chars.by_ref() {
            if escaped {
                escaped = false;
                continue;
            }
            if value == '\\' {
                escaped = true;
            } else if value == character {
                end = offset + value.len_utf8();
                break;
            }
        }
        cursor = end;
        if end == input.len() {
            break;
        }
    }
    output.push_str(&input[cursor..]);
    output
}

fn truncate(value: &str, limit: usize) -> String {
    if value.chars().count() <= limit {
        return value.to_owned();
    }
    let truncated = value
        .chars()
        .take(limit.saturating_sub(1))
        .collect::<String>();
    format!("{truncated}…")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input_with(
        runtime: NativeRuntimeInput,
        updater: NativeUpdaterInput,
    ) -> NativeDiagnosticsInput {
        NativeDiagnosticsInput {
            collected_at: "2026-08-29T00:00:00Z".to_owned(),
            app_version: "0.1.0".to_owned(),
            runtime_manifest_version: Some("runtime-2026.08".to_owned()),
            runtime,
            components: vec![NativeComponentInput {
                name: "ollama".to_owned(),
                phase: "ready".to_owned(),
                version: Some("0.12.3".to_owned()),
                healthy: true,
                restart_attempts: 0,
                error: None,
                log_tail: Vec::new(),
            }],
            capabilities: vec![NativeCapabilityInput {
                name: "chat".to_owned(),
                status: "supported".to_owned(),
                reason: None,
            }],
            updater,
        }
    }

    fn updater() -> NativeUpdaterInput {
        NativeUpdaterInput {
            phase: "up-to-date".to_owned(),
            channel: "stable".to_owned(),
            beta_opt_in: false,
            current_app_version: "0.1.0".to_owned(),
            current_runtime_manifest_version: "runtime-2026.08".to_owned(),
            current_catalog_version: "catalog-1".to_owned(),
            action: None,
            mandatory: false,
            requires_restart: false,
            active_jobs: false,
            active_transfers: false,
            pending_apply: false,
            can_rollback: false,
            production_trust_ready: true,
            error: None,
        }
    }

    #[test]
    fn redacts_secrets_paths_and_user_content() {
        let runtime = NativeRuntimeInput {
            phase: "error".to_owned(),
            restart_attempts: 1,
            error: Some(
                "Authorization: Bearer abc123 token=secret-value at C:\\Users\\Alice\\Jinx"
                    .to_owned(),
            ),
            log_tail: vec![
                "message: PRIVATE CHAT /home/alice/jinx".to_owned(),
                "python --prompt PRIVATE PROMPT --token secret /home/alice/jinx".to_owned(),
            ],
        };
        let snapshot = NativeDiagnosticsCollector.collect(input_with(runtime, updater()));
        let json = String::from_utf8(snapshot.support_bundle_json().unwrap()).unwrap();

        assert!(!json.contains("abc123"));
        assert!(!json.contains("secret-value"));
        assert!(!json.contains("PRIVATE PROMPT"));
        assert!(!json.contains("PRIVATE CHAT"));
        assert!(!json.contains("C:\\\\Users") && !json.contains("/home/alice"));
        assert!(!json.contains("PRIVATE PROMPT"));
        assert!(!json.contains("secret /home"));
        assert!(json.contains("<redacted>"));
        assert!(json.contains("<path>"));
    }

    #[test]
    fn redacts_bearer_tokens_before_cli_option_sanitization() {
        let sanitized = safe_text(
            "python --token Bearer bearer-secret-value",
            "fallback",
            MAX_ERROR_CHARS,
        );

        assert!(!sanitized.contains("bearer-secret-value"));
        assert!(sanitized.contains("<redacted>"));
    }

    #[test]
    fn redacts_non_bearer_authorization_values() {
        let sanitized = safe_text(
            "Authorization: Basic dXNlcjpwYXNz request failed",
            "fallback",
            MAX_ERROR_CHARS,
        );

        assert!(!sanitized.contains("dXNlcjpwYXNz"));
        assert!(!sanitized.contains("request failed"));
        assert!(sanitized.contains("<redacted>"));
    }

    #[test]
    fn redacts_repeated_bearer_tokens() {
        assert_eq!(
            redact_bearer("Bearer first-token; bEaReR second-token"),
            "Bearer <redacted>; bEaReR <redacted>"
        );
    }

    #[test]
    fn redacts_repeated_secret_assignments() {
        assert_eq!(
            redact_assignment("secret=first secret=second keep=visible", "secret", false),
            "secret=<redacted> secret=<redacted> keep=visible"
        );
    }

    #[test]
    fn redacts_repeated_cli_options() {
        assert_eq!(
            redact_cli_option(
                "cmd --token first --token second --keep visible",
                "token",
                false
            ),
            "cmd --token <redacted> --token <redacted> --keep visible"
        );
    }

    #[test]
    fn redacts_equals_form_cli_options() {
        assert_eq!(
            redact_cli_option(
                "cmd --token=first --prompt=private words --keep visible",
                "token",
                false
            ),
            "cmd --token=<redacted> --prompt=private words --keep visible"
        );
        assert_eq!(
            safe_text(
                "cmd --prompt=PRIVATE PROMPT --token=secret",
                "fallback",
                MAX_ERROR_CHARS
            ),
            "cmd --prompt=<redacted> --token=<redacted>"
        );
    }

    #[test]
    fn redacts_equals_cli_options_with_stable_separators() {
        for (input, expected) in [
            (
                "cmd --prompt=PRIVATE PROMPT --token=secret",
                "cmd --prompt=<redacted> --token=<redacted>",
            ),
            (
                "cmd --token=first --token=second --prompt=private words",
                "cmd --token=<redacted> --token=<redacted> --prompt=<redacted>",
            ),
            ("cmd --token=secret", "cmd --token=<redacted>"),
            (
                "cmd --prompt=PRIVATE PROMPT --token=secret\n",
                "cmd --prompt=<redacted> --token=<redacted>",
            ),
            (
                "cmd,--token=first,--token=second",
                "cmd,--token=<redacted>,--token=<redacted>",
            ),
            ("healthy status", "healthy status"),
        ] {
            assert_eq!(
                safe_text(input, "fallback", MAX_ERROR_CHARS),
                expected,
                "{input}"
            );
        }
    }

    #[test]
    fn preserves_path_placeholders_across_authorization_forms() {
        for (input, secret, path) in [
            (
                "Authorization: Bearer abc123 at C:\\Users\\Alice\\Jinx",
                "abc123",
                "C:\\Users\\Alice",
            ),
            (
                "authorization=Basic dXNlcjpwYXNz; path C:\\Program Files\\Jinx",
                "dXNlcjpwYXNz",
                "C:\\Program Files\\Jinx",
            ),
        ] {
            let sanitized = safe_text(input, "fallback", MAX_ERROR_CHARS);
            assert!(!sanitized.contains(secret), "{sanitized}");
            assert!(!sanitized.contains(path), "{sanitized}");
            assert!(sanitized.contains("<path>"), "{sanitized}");
        }
    }

    #[test]
    fn rejects_oversized_untrusted_text_without_copying_or_exporting_it() {
        let secret = format!("{} PRIVATE_SECRET", "x".repeat(MAX_SANITIZE_INPUT_CHARS));
        assert_eq!(safe_text(&secret, "fallback", MAX_ERROR_CHARS), "fallback");
    }

    #[test]
    fn bounds_logs_by_lines_and_characters() {
        let runtime = NativeRuntimeInput {
            phase: "error".to_owned(),
            restart_attempts: 1,
            error: None,
            log_tail: (0..(MAX_LOG_LINES + 7))
                .map(|index| format!("line-{index}-{}", "x".repeat(MAX_LOG_LINE_CHARS + 40)))
                .collect(),
        };
        let snapshot = NativeDiagnosticsCollector.collect(input_with(runtime, updater()));

        assert_eq!(snapshot.runtime.log_tail.len(), MAX_LOG_LINES);
        assert!(snapshot
            .runtime
            .log_tail
            .iter()
            .all(|line| line.chars().count() <= MAX_LOG_LINE_CHARS));
        assert!(snapshot.runtime.log_tail[0].starts_with("line-7-"));
    }

    #[test]
    fn export_is_deterministic_and_has_stable_file_name() {
        let input = input_with(
            NativeRuntimeInput {
                phase: "ready".to_owned(),
                restart_attempts: 0,
                error: None,
                log_tail: vec!["healthy".to_owned()],
            },
            updater(),
        );
        let collector = NativeDiagnosticsCollector;
        let left = collector.collect(input.clone());
        let right = collector.collect(input);

        assert_eq!(left, right);
        assert_eq!(
            left.support_bundle_json().unwrap(),
            right.support_bundle_json().unwrap()
        );
        assert_eq!(
            NativeDiagnosticsSnapshot::support_bundle_file_name(),
            SUPPORT_BUNDLE_FILE_NAME
        );
    }

    #[test]
    fn maps_repair_action_availability_without_exposing_native_paths() {
        let mut updater = updater();
        updater.can_rollback = true;
        let runtime = NativeRuntimeInput {
            phase: "error".to_owned(),
            restart_attempts: 1,
            error: Some("failed at /private/user/runtime".to_owned()),
            log_tail: Vec::new(),
        };
        let snapshot = NativeDiagnosticsCollector.collect(input_with(runtime, updater));

        let restart = snapshot
            .repair_actions
            .iter()
            .find(|action| action.id == "restart-runtime")
            .unwrap();
        let rollback = snapshot
            .repair_actions
            .iter()
            .find(|action| action.id == "rollback-update")
            .unwrap();
        assert_eq!(restart.status, "supported");
        assert_eq!(restart.command, "runtime_restart");
        assert_eq!(rollback.status, "supported");
        assert_eq!(rollback.command, "update_rollback");
        assert!(!snapshot
            .support_bundle_json()
            .unwrap()
            .windows(8)
            .any(|window| window == b"/private"));
    }

    #[test]
    fn keeps_user_content_out_of_all_serialized_fields() {
        let runtime = NativeRuntimeInput {
            phase: "error".to_owned(),
            restart_attempts: 1,
            error: Some("content=secret content conversation: PRIVATE".to_owned()),
            log_tail: vec!["system_prompt=do not export".to_owned()],
        };
        let snapshot = NativeDiagnosticsCollector.collect(input_with(runtime, updater()));
        let json = String::from_utf8(snapshot.support_bundle_json().unwrap()).unwrap();
        assert!(!json.contains("secret content"));
        assert!(!json.contains("PRIVATE"));
        assert!(!json.contains("do not export"));
    }

    #[test]
    fn validates_support_bundle_names_for_windows_and_normalizes_json() {
        assert_eq!(
            normalize_support_bundle_filename("jinx-support"),
            Ok("jinx-support.json".to_owned())
        );
        assert_eq!(
            normalize_support_bundle_filename("JINX-SUPPORT.JSON"),
            Ok("JINX-SUPPORT.JSON".to_owned())
        );
        for invalid in [
            "../support.json",
            "support.zip",
            "CON.json",
            "support?.json",
            "support.json ",
            "CON .json",
        ] {
            assert!(
                normalize_support_bundle_filename(invalid).is_err(),
                "{invalid}"
            );
        }
    }

    #[test]
    fn writes_support_bundle_through_a_replaceable_atomic_staging_file() {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let directory = std::env::temp_dir().join(format!(
            "jinx-native-diagnostics-{}-{nonce}",
            std::process::id()
        ));
        fs::create_dir(&directory).unwrap();
        let path = directory.join("support.json");

        write_support_bundle_atomically(&path, br#"{"version":1}"#).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), r#"{"version":1}"#);
        write_support_bundle_atomically(&path, br#"{"version":2}"#).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), r#"{"version":2}"#);
        assert_eq!(fs::read_dir(&directory).unwrap().count(), 1);

        fs::remove_file(path).unwrap();
        fs::remove_dir(directory).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn rejects_symlinked_destination_ancestors() {
        use std::os::unix::fs::symlink;

        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let directory = std::env::temp_dir().join(format!(
            "jinx-native-diagnostics-symlink-{}-{nonce}",
            std::process::id()
        ));
        let real = directory.join("real");
        let link = directory.join("link");
        fs::create_dir_all(&real).unwrap();
        symlink(&real, &link).unwrap();

        assert!(validate_support_bundle_destination(&link.join("support.json")).is_err());

        fs::remove_file(link).unwrap();
        fs::remove_dir(real).unwrap();
        fs::remove_dir(directory).unwrap();
    }
}
