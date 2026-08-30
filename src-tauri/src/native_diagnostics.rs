//! Privacy-safe native diagnostics for the desktop shell.
//!
//! This module is intentionally a pure merge and sanitization boundary.  The
//! lifecycle managers remain the owners of processes, manifests, updates, and
//! credentials; callers inject their already-available status values here.
//! Nothing in this module reads the filesystem, environment, child-process
//! output, databases, or credential stores.  The resulting DTO is safe to
//! return from a Tauri command and its exported JSON can later be added to the
//! user-reviewed API support bundle as `native-diagnostics.json`.

use serde::Serialize;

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
            runtime_manifest_version: input
                .runtime_manifest_version
                .as_deref()
                .map(safe_version),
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
    /// Serialize the already-sanitized DTO for a later user-reviewed support
    /// bundle.  This never writes or uploads anything by itself.
    pub(crate) fn support_bundle_json(&self) -> Result<Vec<u8>, serde_json::Error> {
        serde_json::to_vec_pretty(self)
    }

    pub(crate) fn support_bundle_file_name() -> &'static str {
        SUPPORT_BUNDLE_FILE_NAME
    }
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
        || components
            .iter()
            .any(|component| !component.healthy || matches!(component.phase.as_str(), "failed" | "unavailable"));

    let restart_status = if runtime.phase == "starting" {
        ("unavailable", Some("Wait for the current runtime start attempt to finish."))
    } else if runtime_needs_repair {
        ("supported", None)
    } else {
        ("unavailable", Some("The local runtime is healthy; no restart is needed."))
    };

    let rollback_status = if updater.can_rollback && !updater.active_jobs && !updater.active_transfers {
        ("supported", None)
    } else if updater.active_jobs || updater.active_transfers {
        ("unavailable", Some("Finish active local work before rolling back an update."))
    } else if !updater.can_rollback {
        ("unavailable", Some("No verified rollback release is available."))
    } else {
        ("unavailable", Some("Rollback is not currently available."))
    };

    let manifest_repair_status = if runtime.phase == "starting" {
        ("unavailable", Some("Wait for the current runtime start attempt to finish."))
    } else if runtime_needs_repair {
        ("supported", None)
    } else {
        ("unavailable", Some("The staged runtime is healthy; no file repair is needed."))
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
        character.is_ascii_digit()
            || matches!(character, 'T' | 'Z' | '-' | ':' | '+' | '.' )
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
    let mut text = value
        .chars()
        .map(|character| if character.is_control() { ' ' } else { character })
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
        text = redact_assignment(&text, key, false);
        text = redact_cli_option(&text, key, false);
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
        } else if let Some(quote) = input[value_start..].chars().next().filter(|c| *c == '\'' || *c == '"') {
            input[value_start + quote.len_utf8()..]
                .find(quote)
                .map(|offset| value_start + quote.len_utf8() + offset + quote.len_utf8())
                .unwrap_or(input.len())
        } else {
            input[value_start..]
                .char_indices()
                .find(|(_, character)| character.is_whitespace() || matches!(*character, ',' | ';' | ')' | ']' | '}'))
                .map(|(offset, _)| value_start + offset)
                .unwrap_or(input.len())
        };
        redacted.push_str(&input[output_cursor..value_start]);
        redacted.push_str("<redacted>");
        output_cursor = value_end;
        if consume_to_end {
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
        if value_start == end {
            cursor = end;
            continue;
        }
        let value_end = if consume_to_end {
            input.len()
        } else {
            input[value_start..]
                .char_indices()
                .find(|(_, character)| character.is_whitespace() || matches!(*character, ',' | ';' | ')' | ']' | '}'))
                .map(|(offset, _)| value_start + offset)
                .unwrap_or(input.len())
        };
        redacted.push_str(&input[output_cursor..value_start]);
        redacted.push_str("<redacted>");
        output_cursor = value_end;
        if consume_to_end {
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
            .find(|(_, character)| character.is_whitespace() || matches!(*character, ',' | ';' | ')' | ']' | '}'))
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
    let lower = value.trim_start().to_ascii_lowercase();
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
    .any(|prefix| lower.starts_with(prefix))
}

fn redact_absolute_paths(input: &str) -> String {
    let characters = input.char_indices().collect::<Vec<_>>();
    let mut output = String::with_capacity(input.len());
    let mut cursor = 0;
    let mut index = 0;
    while index < characters.len() {
        let (byte, character) = characters[index];
        let previous = index.checked_sub(1).and_then(|value| characters.get(value)).map(|(_, c)| *c);
        let windows_drive = character.is_ascii_alphabetic()
            && characters.get(index + 1).is_some_and(|(_, c)| *c == ':')
            && characters.get(index + 2).is_some_and(|(_, c)| *c == '/' || *c == '\\');
        let unc = character == '\\' && characters.get(index + 1).is_some_and(|(_, c)| *c == '\\');
        let posix = character == '/'
            && !characters.get(index + 1).is_some_and(|(_, c)| *c == '/')
            && previous.map_or(true, |c| c.is_whitespace() || matches!(c, '(' | '[' | '{' | '=' | ':'));
        if windows_drive || unc || posix {
            output.push_str(&input[cursor..byte]);
            output.push_str("<path>");
            let mut end = index + if unc { 2 } else if windows_drive { 3 } else { 1 };
            while let Some((_, value)) = characters.get(end) {
                if value.is_whitespace() || matches!(*value, ',' | ';' | ')' | ']' | '}' | '"' | '\'') {
                    break;
                }
                end += 1;
            }
            cursor = characters.get(end).map(|(value, _)| *value).unwrap_or(input.len());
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
    let truncated = value.chars().take(limit.saturating_sub(1)).collect::<String>();
    format!("{truncated}…")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input_with(runtime: NativeRuntimeInput, updater: NativeUpdaterInput) -> NativeDiagnosticsInput {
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
            error: Some("Authorization: Bearer abc123 token=secret-value at C:\\Users\\Alice\\Jinx".to_owned()),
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
        assert_eq!(left.support_bundle_json().unwrap(), right.support_bundle_json().unwrap());
        assert_eq!(NativeDiagnosticsSnapshot::support_bundle_file_name(), SUPPORT_BUNDLE_FILE_NAME);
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
        assert!(!snapshot.support_bundle_json().unwrap().windows(8).any(|window| window == b"/private"));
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
}
