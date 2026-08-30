//! Windows Credential Manager storage for desktop-only user credentials.
//!
//! The public Tauri surface in this module deliberately never returns a
//! credential value.  A webview can call the write, delete, and metadata-list
//! commands, but a secret read is a Rust-only operation for the managed
//! runtime.  This keeps tokens out of JavaScript, the DOM, SQLite, logs, and
//! support bundles.
//!
//! The Windows implementation uses generic credentials in the current user's
//! Credential Manager.  Target names are built from a Jinx-owned namespace
//! and an opaque, validated reference.  Non-Windows builds fail closed rather
//! than silently falling back to a plaintext file or process environment.

use std::{collections::BTreeMap, fmt, ptr};

#[cfg(windows)]
use std::slice;

use serde::{de::Visitor, Deserialize, Serialize};

const TARGET_NAMESPACE: &str = "Jinx\\Credentials\\v1\\";
const TARGET_FILTER: &str = "Jinx\\Credentials\\v1\\*";
/// Native-to-managed-process handoff for opaque MCP credential references.
///
/// The value is intentionally a process-only environment variable rather than
/// a Tauri command result or a SQLite field. FastAPI resolves one requested
/// reference at the authenticated MCP request boundary and never returns this
/// map to the webview.
pub(crate) const MCP_CREDENTIALS_ENV: &str = "JINX_DESKTOP_MCP_CREDENTIALS_JSON";
/// The first desktop release has one well-known opaque reference for the
/// Hugging Face token.  The reference is safe to keep in authored settings;
/// only its value lives in the OS credential store.
pub(crate) const DEFAULT_HUGGING_FACE_CREDENTIAL_ID: &str = "default";
const MAX_REFERENCE_ID_BYTES: usize = 128;
/// WinCred documents `CRED_MAX_CREDENTIAL_BLOB_SIZE` as 2560 bytes.
pub(crate) const MAX_SECRET_BYTES: usize = 2_560;
const MAX_ENUMERATED_CREDENTIALS: usize = 256;
/// Keep the process handoff comfortably below the Windows environment block
/// limit, leaving room for the rest of the managed API contract. A larger
/// handoff fails closed and the affected MCP references remain unavailable
/// until the user removes the excess credentials.
pub(crate) const MAX_MCP_CREDENTIAL_ENV_BYTES: usize = 16 * 1024;
const MAX_TARGET_NAME_CHARS: usize = 512;

const ERROR_NOT_FOUND: i32 = 1_168;
const ERROR_NO_SUCH_LOGON_SESSION: i32 = 1_312;

/// The only credential kinds owned by the desktop edition.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) enum CredentialKind {
    #[serde(rename = "huggingFace")]
    HuggingFace,
    Mcp,
}

impl CredentialKind {
    fn target_tag(self) -> &'static str {
        match self {
            Self::HuggingFace => "hf",
            Self::Mcp => "mcp",
        }
    }

    fn from_target_tag(tag: &str) -> Option<Self> {
        match tag {
            "hf" => Some(Self::HuggingFace),
            "mcp" => Some(Self::Mcp),
            _ => None,
        }
    }
}

/// A stable, non-secret reference suitable for SQLite configuration.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct CredentialReference {
    pub(crate) kind: CredentialKind,
    pub(crate) id: String,
}

impl CredentialReference {
    pub(crate) fn new(kind: CredentialKind, id: impl Into<String>) -> Self {
        Self {
            kind,
            id: id.into(),
        }
    }
}

/// Secret input accepted by the safe write command.
///
/// This type intentionally implements `Deserialize` but not `Serialize`.
/// Its `Debug` implementation is redacted and its allocation is cleared on
/// drop.  The value is only borrowed while the WinCred call is in progress.
pub(crate) struct SensitiveString(String);

impl SensitiveString {
    pub(crate) fn new(value: impl Into<String>) -> Self {
        Self(value.into())
    }

    fn as_bytes(&self) -> &[u8] {
        self.0.as_bytes()
    }
}

impl<'de> Deserialize<'de> for SensitiveString {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        struct SensitiveStringVisitor;

        impl<'de> Visitor<'de> for SensitiveStringVisitor {
            type Value = SensitiveString;

            fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                formatter.write_str("a bounded credential secret string")
            }

            fn visit_str<E>(self, value: &str) -> Result<Self::Value, E>
            where
                E: serde::de::Error,
            {
                if value.len() > MAX_SECRET_BYTES {
                    return Err(E::custom("credential secret is invalid"));
                }
                Ok(SensitiveString::new(value))
            }

            fn visit_string<E>(self, value: String) -> Result<Self::Value, E>
            where
                E: serde::de::Error,
            {
                if value.len() > MAX_SECRET_BYTES {
                    return Err(E::custom("credential secret is invalid"));
                }
                Ok(SensitiveString::new(value))
            }
        }

        deserializer.deserialize_string(SensitiveStringVisitor)
    }
}

impl fmt::Debug for SensitiveString {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("<redacted>")
    }
}

impl Drop for SensitiveString {
    fn drop(&mut self) {
        zero_string(&mut self.0);
    }
}

/// Secret bytes returned to trusted Rust callers only.
///
/// There is no `Serialize` implementation, so this type cannot cross the
/// Tauri command boundary by accident.  Callers should borrow the bytes for
/// one backend operation and then let this value drop.
pub(crate) struct CredentialSecret(Vec<u8>);

impl CredentialSecret {
    pub(crate) fn new(bytes: Vec<u8>) -> Self {
        Self(bytes)
    }

    pub(crate) fn as_bytes(&self) -> &[u8] {
        &self.0
    }

    /// Return a value safe to pass as a process environment variable.
    ///
    /// Hugging Face tokens are textual.  Refusing invalid UTF-8 or an
    /// embedded NUL makes the process boundary fail closed without ever
    /// formatting the secret into an error message.
    pub(crate) fn as_env_value(&self) -> Option<&str> {
        let value = std::str::from_utf8(&self.0).ok()?;
        (!value.is_empty() && !value.contains('\0')).then_some(value)
    }

    /// Return an MCP credential that can be safely placed in an HTTP header.
    /// Control characters are rejected to prevent header injection; the
    /// original secret remains in the native-only buffer for zeroizing drop.
    pub(crate) fn as_mcp_env_value(&self) -> Option<&str> {
        let value = self.as_env_value()?;
        (!value.chars().any(|character| character.is_control())).then_some(value)
    }
}

impl fmt::Debug for CredentialSecret {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("<redacted>")
    }
}

impl Drop for CredentialSecret {
    fn drop(&mut self) {
        zero_vec(&mut self.0);
    }
}

/// Native-only credentials prepared for the managed FastAPI process.
///
/// This type deliberately has no `Serialize` or `Debug` implementation. The
/// JSON is consumed only by `Command::env`, while the `CredentialSecret`
/// values are retained solely to redact child output and runtime errors.
pub(crate) struct ManagedCredentialEnvironment {
    pub(crate) mcp_json: Option<String>,
    pub(crate) secrets: Vec<CredentialSecret>,
}

impl ManagedCredentialEnvironment {
    fn empty() -> Self {
        Self {
            mcp_json: None,
            secrets: Vec::new(),
        }
    }
}

/// A write payload accepted by the Tauri command.
///
/// It has no `Serialize` or derived `Debug` implementation.  The manual
/// formatter makes accidental diagnostic formatting safe as well.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct CredentialWriteRequest {
    pub(crate) kind: CredentialKind,
    pub(crate) id: String,
    pub(crate) secret: SensitiveString,
}

impl CredentialWriteRequest {
    #[cfg(test)]
    fn new(kind: CredentialKind, id: &str, secret: &str) -> Self {
        Self {
            kind,
            id: id.to_owned(),
            secret: SensitiveString::new(secret),
        }
    }

    fn reference(&self) -> CredentialReference {
        CredentialReference::new(self.kind, self.id.clone())
    }
}

impl fmt::Debug for CredentialWriteRequest {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter
            .debug_struct("CredentialWriteRequest")
            .field("kind", &self.kind)
            .field("id", &self.id)
            .field("secret", &"<redacted>")
            .finish()
    }
}

/// Metadata safe to show in Settings or persist alongside authored config.
///
/// `updated_at_unix_ms` is derived from the WinCred `FILETIME`; no credential
/// blob or OS target name is exposed.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct CredentialMetadata {
    pub(crate) reference: CredentialReference,
    pub(crate) updated_at_unix_ms: Option<i64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum CredentialError {
    Unsupported,
    InvalidReference,
    InvalidSecret,
    NotFound,
    BackendFailure,
    InvalidStoredCredential,
}

impl CredentialError {
    fn command_message(self) -> &'static str {
        match self {
            Self::Unsupported => "Windows Credential Manager is unavailable on this platform",
            Self::InvalidReference => "credential reference is invalid",
            Self::InvalidSecret => "credential secret is invalid",
            Self::NotFound => "credential was not found",
            Self::BackendFailure => "Windows Credential Manager could not complete the operation",
            Self::InvalidStoredCredential => "stored credential metadata is invalid",
        }
    }
}

impl fmt::Display for CredentialError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(self.command_message())
    }
}

impl std::error::Error for CredentialError {}

/// Safe command-level error conversion.  In particular, this never includes
/// `std::io::Error`, a target name, or a Windows error message/code.
fn command_error(error: CredentialError) -> String {
    error.to_string()
}

#[derive(Debug, Clone)]
pub(crate) struct BackendMetadata {
    target_name: String,
    updated_at_filetime: u64,
}

/// Injectable boundary around the OS credential store.
///
/// Targets are supplied as UTF-16 with a trailing NUL.  Keeping conversion at
/// this seam makes the Windows ABI explicit and allows tests to exercise the
/// exact namespace without touching a developer's real Credential Manager.
pub(crate) trait CredentialBackend: Send + Sync {
    fn write(&self, target_name: &[u16], secret: &[u8]) -> Result<(), CredentialError>;
    fn read(&self, target_name: &[u16]) -> Result<CredentialSecret, CredentialError>;
    fn delete(&self, target_name: &[u16]) -> Result<(), CredentialError>;
    fn list(&self, filter: &[u16]) -> Result<Vec<BackendMetadata>, CredentialError>;
}

/// Generic store façade shared by the system implementation and tests.
pub(crate) struct CredentialStore<B: CredentialBackend = SystemCredentialBackend> {
    backend: B,
}

impl<B: CredentialBackend> CredentialStore<B> {
    #[cfg(test)]
    fn with_backend(backend: B) -> Self {
        Self { backend }
    }

    pub(crate) fn store(
        &self,
        request: CredentialWriteRequest,
    ) -> Result<CredentialReference, CredentialError> {
        let reference = request.reference();
        validate_reference(&reference)?;
        validate_secret(request.secret.as_bytes())?;

        let target = encode_target_name(&reference)?;
        self.backend.write(&target, request.secret.as_bytes())?;
        Ok(reference)
    }

    /// Read is intentionally a Rust-only method.  Do not add a Tauri command
    /// wrapper that serializes `CredentialSecret` into the webview.
    pub(crate) fn read(
        &self,
        reference: &CredentialReference,
    ) -> Result<CredentialSecret, CredentialError> {
        validate_reference(reference)?;
        let target = encode_target_name(reference)?;
        self.backend.read(&target)
    }

    pub(crate) fn delete(&self, reference: &CredentialReference) -> Result<(), CredentialError> {
        validate_reference(reference)?;
        let target = encode_target_name(reference)?;
        match self.backend.delete(&target) {
            Ok(()) | Err(CredentialError::NotFound) => Ok(()),
            Err(error) => Err(error),
        }
    }

    pub(crate) fn list_metadata(&self) -> Result<Vec<CredentialMetadata>, CredentialError> {
        let filter = encode_filter();
        let records = self.backend.list(&filter)?;
        if records.len() > MAX_ENUMERATED_CREDENTIALS {
            return Err(CredentialError::BackendFailure);
        }

        let mut metadata = BTreeMap::new();
        for record in records {
            let Some(reference) = reference_from_target_name(&record.target_name) else {
                // The filter is a prefix, so ignore malformed entries rather
                // than exposing a target belonging to another application.
                continue;
            };
            let key = format!("{}:{}", reference.kind.target_tag(), reference.id);
            metadata.insert(
                key,
                CredentialMetadata {
                    reference,
                    updated_at_unix_ms: filetime_to_unix_ms(record.updated_at_filetime),
                },
            );
        }
        Ok(metadata.into_values().collect())
    }
}

impl Default for CredentialStore<SystemCredentialBackend> {
    fn default() -> Self {
        Self {
            backend: SystemCredentialBackend::default(),
        }
    }
}

/// Read MCP credentials from the native store for one managed-runtime launch.
///
/// SQLite and the webview hold only the opaque ids. The resulting bounded JSON
/// map is passed to FastAPI through a private child-process environment and is
/// never returned from a Tauri command. Any unsupported backend, missing item,
/// invalid value, or oversized handoff fails closed without exposing a secret.
pub(crate) fn managed_mcp_environment() -> ManagedCredentialEnvironment {
    managed_mcp_environment_from(&CredentialStore::default())
}

fn managed_mcp_environment_from<B: CredentialBackend>(
    store: &CredentialStore<B>,
) -> ManagedCredentialEnvironment {
    let metadata = match store.list_metadata() {
        Ok(metadata) => metadata,
        Err(_) => return ManagedCredentialEnvironment::empty(),
    };

    let mut values = BTreeMap::new();
    let mut secrets = Vec::new();
    for item in metadata {
        if item.reference.kind != CredentialKind::Mcp {
            continue;
        }
        let Ok(secret) = store.read(&item.reference) else {
            continue;
        };
        let Some(value) = secret.as_mcp_env_value() else {
            continue;
        };
        values.insert(item.reference.id, value.to_owned());
        secrets.push(secret);
    }
    if values.is_empty() {
        return ManagedCredentialEnvironment::empty();
    }

    let Ok(mcp_json) = serde_json::to_string(&values) else {
        return ManagedCredentialEnvironment::empty();
    };
    if mcp_json.len() > MAX_MCP_CREDENTIAL_ENV_BYTES {
        return ManagedCredentialEnvironment::empty();
    }
    ManagedCredentialEnvironment {
        mcp_json: Some(mcp_json),
        secrets,
    }
}

/// Safe Tauri command: stores a secret and returns only its opaque reference.
#[tauri::command(rename_all = "camelCase")]
pub(crate) fn credential_store(
    request: CredentialWriteRequest,
) -> Result<CredentialReference, String> {
    CredentialStore::default()
        .store(request)
        .map_err(command_error)
}

/// Safe Tauri command: deletes a credential idempotently.
#[tauri::command(rename_all = "camelCase")]
pub(crate) fn credential_delete(reference: CredentialReference) -> Result<(), String> {
    CredentialStore::default()
        .delete(&reference)
        .map_err(command_error)
}

/// Safe Tauri command: lists references and timestamps, never secret values.
#[tauri::command(rename_all = "camelCase")]
pub(crate) fn credential_list_metadata() -> Result<Vec<CredentialMetadata>, String> {
    CredentialStore::default()
        .list_metadata()
        .map_err(command_error)
}

/// Rust-only read seam for the managed FastAPI/model-download integration.
///
/// This is deliberately not annotated with `tauri::command`: returning a
/// `CredentialSecret` over the Tauri bridge would make the secret observable
/// to JavaScript and therefore the DOM.
pub(crate) fn credential_read(
    reference: &CredentialReference,
) -> Result<CredentialSecret, CredentialError> {
    CredentialStore::default().read(reference)
}

/// Return the opaque reference used by the managed model catalog for its
/// optional Hugging Face credential.  Keeping this in the native module makes
/// it impossible for a webview to turn the reference into a secret read.
pub(crate) fn configured_hugging_face_reference() -> CredentialReference {
    CredentialReference::new(
        CredentialKind::HuggingFace,
        DEFAULT_HUGGING_FACE_CREDENTIAL_ID,
    )
}

fn validate_reference(reference: &CredentialReference) -> Result<(), CredentialError> {
    if reference.id.is_empty()
        || reference.id.len() > MAX_REFERENCE_ID_BYTES
        || !reference
            .id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
    {
        return Err(CredentialError::InvalidReference);
    }
    Ok(())
}

fn validate_secret(secret: &[u8]) -> Result<(), CredentialError> {
    if secret.is_empty() || secret.len() > MAX_SECRET_BYTES {
        return Err(CredentialError::InvalidSecret);
    }
    Ok(())
}

fn target_name(reference: &CredentialReference) -> Result<String, CredentialError> {
    validate_reference(reference)?;
    Ok(format!(
        "{}{}\\{}",
        TARGET_NAMESPACE,
        reference.kind.target_tag(),
        reference.id
    ))
}

fn encode_target_name(reference: &CredentialReference) -> Result<Vec<u16>, CredentialError> {
    let target = target_name(reference)?;
    Ok(target.encode_utf16().chain(std::iter::once(0)).collect())
}

fn encode_filter() -> Vec<u16> {
    TARGET_FILTER
        .encode_utf16()
        .chain(std::iter::once(0))
        .collect()
}

fn reference_from_target_name(target: &str) -> Option<CredentialReference> {
    let rest = target.strip_prefix(TARGET_NAMESPACE)?;
    let (kind, id) = rest.split_once('\\')?;
    if id.contains('\\') || id.contains('/') {
        return None;
    }
    let reference = CredentialReference::new(CredentialKind::from_target_tag(kind)?, id);
    validate_reference(&reference).ok().map(|_| reference)
}

fn filetime_to_unix_ms(filetime: u64) -> Option<i64> {
    if filetime == 0 {
        return None;
    }
    // FILETIME counts 100ns ticks since 1601-01-01.  Use i128 for the
    // subtraction so malformed pre-Unix values cannot overflow.
    const WINDOWS_TO_UNIX_SECONDS: i128 = 11_644_473_600;
    let ticks = i128::from(filetime);
    let unix_ms = (ticks / 10_000) - (WINDOWS_TO_UNIX_SECONDS * 1_000);
    i64::try_from(unix_ms).ok()
}

fn zero_bytes(bytes: &mut [u8]) {
    for byte in bytes {
        // Volatile writes prevent the compiler from treating clearing a
        // sensitive buffer as dead code.
        unsafe { ptr::write_volatile(byte as *mut u8, 0) };
    }
}

fn zero_string(value: &mut String) {
    // `capacity` covers bytes that may have held an earlier, longer value in
    // this allocation.  `u8` has no drop glue, so clearing spare capacity is
    // safe even though it is outside the string's current initialized length.
    let bytes = unsafe { std::slice::from_raw_parts_mut(value.as_mut_ptr(), value.capacity()) };
    zero_bytes(bytes);
}

fn zero_vec(value: &mut Vec<u8>) {
    let bytes = unsafe { std::slice::from_raw_parts_mut(value.as_mut_ptr(), value.capacity()) };
    zero_bytes(bytes);
}

#[cfg(windows)]
pub(crate) type SystemCredentialBackend = windows_backend::WindowsCredentialBackend;

#[cfg(not(windows))]
pub(crate) type SystemCredentialBackend = unsupported_backend::UnsupportedCredentialBackend;

#[cfg(not(windows))]
mod unsupported_backend {
    use super::*;

    #[derive(Default)]
    pub(crate) struct UnsupportedCredentialBackend;

    impl CredentialBackend for UnsupportedCredentialBackend {
        fn write(&self, _target_name: &[u16], _secret: &[u8]) -> Result<(), CredentialError> {
            Err(CredentialError::Unsupported)
        }

        fn read(&self, _target_name: &[u16]) -> Result<CredentialSecret, CredentialError> {
            Err(CredentialError::Unsupported)
        }

        fn delete(&self, _target_name: &[u16]) -> Result<(), CredentialError> {
            Err(CredentialError::Unsupported)
        }

        fn list(&self, _filter: &[u16]) -> Result<Vec<BackendMetadata>, CredentialError> {
            Err(CredentialError::Unsupported)
        }
    }
}

#[cfg(windows)]
mod windows_backend {
    use super::*;
    use windows_sys::Win32::Security::Credentials::{
        CredDeleteW, CredEnumerateW, CredFree, CredReadW, CredWriteW, CREDENTIALW,
        CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC,
    };

    #[derive(Default)]
    pub(crate) struct WindowsCredentialBackend;

    impl CredentialBackend for WindowsCredentialBackend {
        fn write(&self, target_name: &[u16], secret: &[u8]) -> Result<(), CredentialError> {
            if target_name.last().copied() != Some(0) {
                return Err(CredentialError::InvalidReference);
            }
            validate_secret(secret)?;
            let mut credential = CREDENTIALW {
                Flags: 0,
                Type: CRED_TYPE_GENERIC,
                TargetName: target_name.as_ptr() as *mut u16,
                Comment: ptr::null_mut(),
                LastWritten: unsafe { std::mem::zeroed() },
                CredentialBlobSize: secret.len() as u32,
                CredentialBlob: secret.as_ptr() as *mut u8,
                Persist: CRED_PERSIST_LOCAL_MACHINE,
                AttributeCount: 0,
                Attributes: ptr::null_mut(),
                TargetAlias: ptr::null_mut(),
                UserName: ptr::null_mut(),
            };

            // The caller owns both buffers and keeps them alive for this call.
            let ok = unsafe { CredWriteW(&mut credential, 0) };
            if ok == 0 {
                return Err(map_last_error());
            }
            Ok(())
        }

        fn read(&self, target_name: &[u16]) -> Result<CredentialSecret, CredentialError> {
            if target_name.last().copied() != Some(0) {
                return Err(CredentialError::InvalidReference);
            }
            let mut credential: *mut CREDENTIALW = ptr::null_mut();
            let ok =
                unsafe { CredReadW(target_name.as_ptr(), CRED_TYPE_GENERIC, 0, &mut credential) };
            if ok == 0 {
                return Err(map_last_error());
            }
            let guard = CredentialBuffer::new(credential);
            let credential = guard.as_ref()?;
            let size = credential.CredentialBlobSize as usize;
            if size == 0 || size > MAX_SECRET_BYTES || credential.CredentialBlob.is_null() {
                return Err(CredentialError::InvalidStoredCredential);
            }
            let bytes = unsafe { slice::from_raw_parts(credential.CredentialBlob, size) };
            Ok(CredentialSecret::new(bytes.to_vec()))
        }

        fn delete(&self, target_name: &[u16]) -> Result<(), CredentialError> {
            if target_name.last().copied() != Some(0) {
                return Err(CredentialError::InvalidReference);
            }
            let ok = unsafe { CredDeleteW(target_name.as_ptr(), CRED_TYPE_GENERIC, 0) };
            if ok == 0 {
                return Err(map_last_error());
            }
            Ok(())
        }

        fn list(&self, filter: &[u16]) -> Result<Vec<BackendMetadata>, CredentialError> {
            if filter.last().copied() != Some(0) {
                return Err(CredentialError::InvalidReference);
            }
            let mut count = 0_u32;
            let mut credentials: *mut *mut CREDENTIALW = ptr::null_mut();
            let ok = unsafe { CredEnumerateW(filter.as_ptr(), 0, &mut count, &mut credentials) };
            if ok == 0 {
                return match map_last_error() {
                    CredentialError::NotFound => Ok(Vec::new()),
                    error => Err(error),
                };
            }
            if credentials.is_null() {
                if count == 0 {
                    return Ok(Vec::new());
                }
                return Err(CredentialError::BackendFailure);
            }

            let guard = CredentialEnumeration::new(
                credentials,
                (count as usize).min(MAX_ENUMERATED_CREDENTIALS),
            );
            if count as usize > MAX_ENUMERATED_CREDENTIALS {
                return Err(CredentialError::BackendFailure);
            }
            let pointers = unsafe { slice::from_raw_parts(credentials, count as usize) };
            let mut records = Vec::with_capacity(pointers.len());
            for &pointer in pointers {
                if pointer.is_null() {
                    continue;
                }
                let credential = unsafe { &*pointer };
                if credential.Type != CRED_TYPE_GENERIC || credential.TargetName.is_null() {
                    continue;
                }
                let target =
                    unsafe { wide_ptr_to_string(credential.TargetName, MAX_TARGET_NAME_CHARS) }?;
                let updated_at_filetime = (u64::from(credential.LastWritten.dwHighDateTime) << 32)
                    | u64::from(credential.LastWritten.dwLowDateTime);
                records.push(BackendMetadata {
                    target_name: target,
                    updated_at_filetime,
                });
            }
            drop(guard);
            Ok(records)
        }
    }

    struct CredentialBuffer(*mut CREDENTIALW);

    impl CredentialBuffer {
        fn new(pointer: *mut CREDENTIALW) -> Self {
            Self(pointer)
        }

        fn as_ref(&self) -> Result<&CREDENTIALW, CredentialError> {
            if self.0.is_null() {
                return Err(CredentialError::InvalidStoredCredential);
            }
            Ok(unsafe { &*self.0 })
        }
    }

    impl Drop for CredentialBuffer {
        fn drop(&mut self) {
            if self.0.is_null() {
                return;
            }
            unsafe {
                let credential = &*self.0;
                if !credential.CredentialBlob.is_null() {
                    clear_blob(credential.CredentialBlob, credential.CredentialBlobSize);
                }
                CredFree(self.0 as *const _);
            }
        }
    }

    struct CredentialEnumeration {
        pointer: *mut *mut CREDENTIALW,
        count: usize,
    }

    impl CredentialEnumeration {
        fn new(pointer: *mut *mut CREDENTIALW, count: usize) -> Self {
            Self { pointer, count }
        }
    }

    impl Drop for CredentialEnumeration {
        fn drop(&mut self) {
            if self.pointer.is_null() {
                return;
            }
            unsafe {
                let pointers = slice::from_raw_parts(self.pointer, self.count);
                for &pointer in pointers {
                    if pointer.is_null() {
                        continue;
                    }
                    let credential = &*pointer;
                    if !credential.CredentialBlob.is_null() {
                        clear_blob(credential.CredentialBlob, credential.CredentialBlobSize);
                    }
                }
                CredFree(self.pointer as *const _);
            }
        }
    }

    unsafe fn clear_blob(pointer: *mut u8, size: u32) {
        let size = (size as usize).min(MAX_SECRET_BYTES);
        if !pointer.is_null() && size > 0 {
            ptr::write_bytes(pointer, 0, size);
        }
    }

    unsafe fn wide_ptr_to_string(
        pointer: *const u16,
        max_chars: usize,
    ) -> Result<String, CredentialError> {
        if pointer.is_null() {
            return Err(CredentialError::InvalidStoredCredential);
        }
        let mut values = Vec::new();
        for index in 0..=max_chars {
            let value = pointer.add(index).read();
            if value == 0 {
                return String::from_utf16(&values)
                    .map_err(|_| CredentialError::InvalidStoredCredential);
            }
            values.push(value);
        }
        Err(CredentialError::InvalidStoredCredential)
    }

    fn map_last_error() -> CredentialError {
        // Read the code only to distinguish a missing item.  Never format or
        // return it; OS details can reveal account/profile state and are not
        // useful to the UI.
        let code = std::io::Error::last_os_error()
            .raw_os_error()
            .unwrap_or_default();
        match code {
            ERROR_NOT_FOUND => CredentialError::NotFound,
            ERROR_NO_SUCH_LOGON_SESSION => CredentialError::BackendFailure,
            _ => CredentialError::BackendFailure,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{collections::HashMap, sync::Mutex};

    #[derive(Default)]
    struct MemoryBackend {
        values: Mutex<HashMap<String, MemoryRecord>>,
        failure: Mutex<Option<CredentialError>>,
    }

    struct MemoryRecord {
        secret: CredentialSecret,
        updated_at_filetime: u64,
    }

    impl CredentialBackend for MemoryBackend {
        fn write(&self, target_name: &[u16], secret: &[u8]) -> Result<(), CredentialError> {
            if let Some(error) = *self.failure.lock().expect("failure lock") {
                return Err(error);
            }
            let target = decode_target(target_name)?;
            self.values.lock().expect("values lock").insert(
                target,
                MemoryRecord {
                    secret: CredentialSecret::new(secret.to_vec()),
                    updated_at_filetime: 116_444_736_000_000_000,
                },
            );
            Ok(())
        }

        fn read(&self, target_name: &[u16]) -> Result<CredentialSecret, CredentialError> {
            if let Some(error) = *self.failure.lock().expect("failure lock") {
                return Err(error);
            }
            let target = decode_target(target_name)?;
            self.values
                .lock()
                .expect("values lock")
                .get(&target)
                .map(|record| CredentialSecret::new(record.secret.as_bytes().to_vec()))
                .ok_or(CredentialError::NotFound)
        }

        fn delete(&self, target_name: &[u16]) -> Result<(), CredentialError> {
            if let Some(error) = *self.failure.lock().expect("failure lock") {
                return Err(error);
            }
            let target = decode_target(target_name)?;
            if self
                .values
                .lock()
                .expect("values lock")
                .remove(&target)
                .is_some()
            {
                Ok(())
            } else {
                Err(CredentialError::NotFound)
            }
        }

        fn list(&self, filter: &[u16]) -> Result<Vec<BackendMetadata>, CredentialError> {
            if let Some(error) = *self.failure.lock().expect("failure lock") {
                return Err(error);
            }
            let filter = decode_target(filter)?;
            let prefix = filter.trim_end_matches('*');
            Ok(self
                .values
                .lock()
                .expect("values lock")
                .iter()
                .filter(|(target, _)| target.starts_with(prefix))
                .map(|(target, record)| BackendMetadata {
                    target_name: target.clone(),
                    updated_at_filetime: record.updated_at_filetime,
                })
                .collect())
        }
    }

    fn decode_target(values: &[u16]) -> Result<String, CredentialError> {
        if values.last().copied() != Some(0) {
            return Err(CredentialError::InvalidReference);
        }
        String::from_utf16(&values[..values.len() - 1])
            .map_err(|_| CredentialError::InvalidReference)
    }

    fn reference(kind: CredentialKind, id: &str) -> CredentialReference {
        CredentialReference::new(kind, id)
    }

    #[test]
    fn target_names_are_namespaced_and_utf16_terminated() {
        let value = reference(CredentialKind::Mcp, "server-東京");
        assert_eq!(
            validate_reference(&value),
            Err(CredentialError::InvalidReference)
        );

        let value = reference(CredentialKind::Mcp, "server-01");
        let encoded = encode_target_name(&value).expect("target");
        assert_eq!(encoded.last(), Some(&0));
        assert_eq!(
            decode_target(&encoded).expect("utf16"),
            "Jinx\\Credentials\\v1\\mcp\\server-01"
        );
        assert!(target_name(&value)
            .expect("target")
            .starts_with(TARGET_NAMESPACE));
    }

    #[test]
    fn reference_validation_rejects_namespace_escape_and_oversize_ids() {
        for id in [
            "",
            "../outside",
            "mcp\\other",
            "mcp/other",
            "mcp:other",
            "bad space",
        ] {
            assert_eq!(
                validate_reference(&reference(CredentialKind::Mcp, id)),
                Err(CredentialError::InvalidReference),
                "{id:?}"
            );
        }
        let too_long = "a".repeat(MAX_REFERENCE_ID_BYTES + 1);
        assert_eq!(
            validate_reference(&reference(CredentialKind::Mcp, &too_long)),
            Err(CredentialError::InvalidReference)
        );
        assert!(validate_reference(&reference(CredentialKind::HuggingFace, "default-01")).is_ok());
    }

    #[test]
    fn secret_validation_enforces_windows_blob_bound() {
        assert_eq!(validate_secret(b""), Err(CredentialError::InvalidSecret));
        assert!(validate_secret(&vec![b'x'; MAX_SECRET_BYTES]).is_ok());
        assert_eq!(
            validate_secret(&vec![b'x'; MAX_SECRET_BYTES + 1]),
            Err(CredentialError::InvalidSecret)
        );
    }

    #[test]
    fn metadata_mapping_exposes_only_owned_references_and_timestamp() {
        let backend = MemoryBackend::default();
        let store = CredentialStore::with_backend(backend);
        store
            .store(CredentialWriteRequest::new(
                CredentialKind::HuggingFace,
                "default",
                "hf-not-for-logs",
            ))
            .expect("store");
        store
            .store(CredentialWriteRequest::new(
                CredentialKind::Mcp,
                "docs-01",
                "mcp-not-for-logs",
            ))
            .expect("store");

        let metadata = store.list_metadata().expect("metadata");
        assert_eq!(metadata.len(), 2);
        assert!(metadata
            .iter()
            .all(|item| item.updated_at_unix_ms == Some(0)));
        assert!(metadata
            .iter()
            .any(|item| { item.reference == reference(CredentialKind::HuggingFace, "default") }));
        assert!(metadata
            .iter()
            .any(|item| item.reference == reference(CredentialKind::Mcp, "docs-01")));
        let serialized = serde_json::to_string(&metadata).expect("metadata JSON");
        assert!(!serialized.contains("hf-not-for-logs"));
        assert!(!serialized.contains("mcp-not-for-logs"));
    }

    #[test]
    fn managed_mcp_environment_contains_only_native_mcp_values() {
        let store = CredentialStore::with_backend(MemoryBackend::default());
        store
            .store(CredentialWriteRequest::new(
                CredentialKind::HuggingFace,
                "default",
                "hf-not-for-process",
            ))
            .expect("store HF credential");
        store
            .store(CredentialWriteRequest::new(
                CredentialKind::Mcp,
                "docs-01",
                "mcp-docs-secret",
            ))
            .expect("store MCP credential");
        store
            .store(CredentialWriteRequest::new(
                CredentialKind::Mcp,
                "issue-tracker",
                "mcp-issues-secret",
            ))
            .expect("store second MCP credential");

        let environment = managed_mcp_environment_from(&store);
        let json = environment.mcp_json.as_deref().expect("MCP handoff");
        let values: BTreeMap<String, String> = serde_json::from_str(json).expect("handoff JSON");
        assert_eq!(values.get("docs-01"), Some(&"mcp-docs-secret".to_owned()));
        assert_eq!(
            values.get("issue-tracker"),
            Some(&"mcp-issues-secret".to_owned())
        );
        assert!(!values.contains_key("default"));
        assert_eq!(environment.secrets.len(), 2);
        assert!(environment
            .secrets
            .iter()
            .all(|secret| secret.as_mcp_env_value().is_some()));
    }

    #[test]
    fn managed_mcp_environment_skips_header_unsafe_values() {
        let store = CredentialStore::with_backend(MemoryBackend::default());
        store
            .store(CredentialWriteRequest::new(
                CredentialKind::Mcp,
                "unsafe",
                "secret\nwith-control",
            ))
            .expect("store MCP credential");

        let environment = managed_mcp_environment_from(&store);
        assert!(environment.mcp_json.is_none());
        assert!(environment.secrets.is_empty());
    }

    #[test]
    fn overwrite_replaces_value_and_delete_is_idempotent() {
        let store = CredentialStore::with_backend(MemoryBackend::default());
        let request = reference(CredentialKind::HuggingFace, "default");
        store
            .store(CredentialWriteRequest::new(
                request.kind,
                &request.id,
                "first-secret",
            ))
            .expect("first store");
        store
            .store(CredentialWriteRequest::new(
                request.kind,
                &request.id,
                "second-secret",
            ))
            .expect("overwrite");
        let value = store.read(&request).expect("read");
        assert_eq!(value.as_bytes(), b"second-secret");
        drop(value);
        store.delete(&request).expect("delete");
        assert!(matches!(
            store.read(&request),
            Err(CredentialError::NotFound)
        ));
        store.delete(&request).expect("second delete");
    }

    #[test]
    fn backend_failures_are_redacted_to_stable_messages() {
        let backend = MemoryBackend::default();
        *backend.failure.lock().expect("failure lock") = Some(CredentialError::BackendFailure);
        let store = CredentialStore::with_backend(backend);
        let error = store
            .store(CredentialWriteRequest::new(
                CredentialKind::Mcp,
                "docs",
                "super-secret-value",
            ))
            .expect_err("backend failure");
        assert_eq!(
            error.to_string(),
            "Windows Credential Manager could not complete the operation"
        );
        assert!(!error.to_string().contains("super-secret-value"));
        assert!(!error.to_string().contains("Jinx\\Credentials"));
    }

    #[test]
    fn secret_debug_is_redacted_and_write_payload_cannot_serialize() {
        let request = CredentialWriteRequest::new(
            CredentialKind::HuggingFace,
            "default",
            "super-secret-value",
        );
        let debug = format!("{request:?}");
        assert!(!debug.contains("super-secret-value"));
        assert!(debug.contains("redacted"));

        let secret = CredentialSecret::new(b"another-secret".to_vec());
        assert!(!format!("{secret:?}").contains("another-secret"));
        // CredentialSecret and CredentialWriteRequest intentionally have no
        // Serialize impl.  Metadata is the only serializable result.
        let metadata = CredentialMetadata {
            reference: reference(CredentialKind::Mcp, "docs"),
            updated_at_unix_ms: None,
        };
        assert!(!serde_json::to_string(&metadata)
            .expect("metadata JSON")
            .contains("another-secret"));
    }

    #[test]
    fn configured_hugging_face_reference_is_opaque_and_env_values_are_textual() {
        let reference = configured_hugging_face_reference();
        assert_eq!(reference.kind, CredentialKind::HuggingFace);
        assert_eq!(reference.id, DEFAULT_HUGGING_FACE_CREDENTIAL_ID);

        let secret = CredentialSecret::new(b"hf-example".to_vec());
        assert_eq!(secret.as_env_value(), Some("hf-example"));
        let empty = CredentialSecret::new(Vec::new());
        assert_eq!(empty.as_env_value(), None);
        let binary = CredentialSecret::new(vec![0xff, 0x00]);
        assert_eq!(binary.as_env_value(), None);
        let header_unsafe = CredentialSecret::new(b"hf\nexample".to_vec());
        assert_eq!(header_unsafe.as_mcp_env_value(), None);
    }

    #[cfg(not(windows))]
    #[test]
    fn system_backend_is_explicitly_unsupported_without_plaintext_fallback() {
        let store = CredentialStore::default();
        let reference = reference(CredentialKind::Mcp, "docs");
        assert!(matches!(
            store.read(&reference),
            Err(CredentialError::Unsupported)
        ));
        assert_eq!(store.delete(&reference), Err(CredentialError::Unsupported));
        assert_eq!(store.list_metadata(), Err(CredentialError::Unsupported));
        assert_eq!(
            store.store(CredentialWriteRequest::new(
                CredentialKind::Mcp,
                "docs",
                "secret",
            )),
            Err(CredentialError::Unsupported)
        );
    }
}
