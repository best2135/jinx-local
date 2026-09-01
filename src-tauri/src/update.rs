//! Signed application update planning and staging.
//!
//! The update index is metadata only.  This module authenticates it before it
//! can influence any download, keeps the selected release channel in durable
//! state, and stages the installer/runtime/catalog as one hash-checked set.
//! Applying a set is deliberately a restart-boundary operation: this module
//! records an apply marker, but never replaces a running executable.

use std::{
    collections::{BTreeMap, BTreeSet},
    env, fmt,
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex, MutexGuard,
    },
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use base64::{engine::general_purpose, Engine as _};
use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use reqwest::{blocking::Client, redirect::Policy, StatusCode};
use serde::{de, Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Manager};
use url::Url;

const SCHEMA_NAME: &str = "jinx.update-channel-index";
const SCHEMA_VERSION: u64 = 1;
const ENVELOPE_VERSION: u64 = 1;
const SIGNATURE_ALGORITHM: &str = "Ed25519";
const CHANNELS: [&str; 2] = ["stable", "beta"];
const UPDATE_ACTIONS: [&str; 5] = [
    "download",
    "wait-for-restart",
    "snapshot-required",
    "refuse",
    "rollback",
];
const MIGRATION_MODES: [&str; 3] = ["none", "forward-compatible", "requires-snapshot"];
const MAX_ENVELOPE_BYTES: u64 = 4 * 1024 * 1024;
const MAX_STATE_BYTES: u64 = 4 * 1024 * 1024;
const REQUEST_TIMEOUT: Duration = Duration::from_secs(30 * 60);
const CONNECT_TIMEOUT: Duration = Duration::from_secs(15);
const COPY_BUFFER_SIZE: usize = 1024 * 1024;
const STATE_VERSION: u64 = 1;
const MAX_INTEGER: u64 = i64::MAX as u64;
const CATALOG_BOOTSTRAP_URL_ENV: &str = "JINX_MODEL_CATALOG_BOOTSTRAP_URL";
const CATALOG_BOOTSTRAP_SHA256_ENV: &str = "JINX_MODEL_CATALOG_BOOTSTRAP_SHA256";
const CATALOG_BOOTSTRAP_ID_ENV: &str = "JINX_MODEL_CATALOG_BOOTSTRAP_ID";
const CATALOG_BOOTSTRAP_VERSION_ENV: &str = "JINX_MODEL_CATALOG_BOOTSTRAP_VERSION";
const CATALOG_BOOTSTRAP_KEY_ID_ENV: &str = "JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID";
const CATALOG_BOOTSTRAP_CACHE_NAME: &str = "bootstrap-catalog-envelope.json";

// build.rs validates protected release keys and emits this module under
// OUT_DIR. The update verifier and nested runtime/catalog verifiers consume
// the same generated IDs and key bytes as the first-run bootstrap pin gate.
mod generated_trust {
    include!(concat!(env!("OUT_DIR"), "/jinx_trust_keys.rs"));
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct CatalogBootstrapPins {
    url: Url,
    envelope_sha256: String,
    catalog_id: String,
    catalog_version: String,
    key_id: String,
}

impl CatalogBootstrapPins {
    fn from_values(
        url: Option<&str>,
        envelope_sha256: Option<&str>,
        catalog_id: Option<&str>,
        catalog_version: Option<&str>,
        key_id: Option<&str>,
    ) -> Result<Self, UpdateError> {
        let url = required_catalog_bootstrap_value(url, CATALOG_BOOTSTRAP_URL_ENV)?;
        expect_url(&url, CATALOG_BOOTSTRAP_URL_ENV, false)?;
        let url = Url::parse(&url)
            .map_err(|_| UpdateError::new("model-catalog bootstrap URL is malformed"))?;

        let envelope_sha256 =
            required_catalog_bootstrap_value(envelope_sha256, CATALOG_BOOTSTRAP_SHA256_ENV)?;
        expect_sha256(&envelope_sha256, CATALOG_BOOTSTRAP_SHA256_ENV)?;

        let catalog_id = required_catalog_bootstrap_value(catalog_id, CATALOG_BOOTSTRAP_ID_ENV)?;
        expect_id(&catalog_id, CATALOG_BOOTSTRAP_ID_ENV, 3, 128)?;

        let catalog_version =
            required_catalog_bootstrap_value(catalog_version, CATALOG_BOOTSTRAP_VERSION_ENV)?;
        expect_version(&catalog_version, CATALOG_BOOTSTRAP_VERSION_ENV)?;

        let key_id = required_catalog_bootstrap_value(key_id, CATALOG_BOOTSTRAP_KEY_ID_ENV)?;
        expect_key_id(&key_id, CATALOG_BOOTSTRAP_KEY_ID_ENV)?;
        Ok(Self {
            url,
            envelope_sha256,
            catalog_id,
            catalog_version,
            key_id,
        })
    }
}

// Keep the native update planner tied to the schema that the managed API
// actually applies.  This source is compiled into the desktop shell so a
// missing or malformed migration table fails closed instead of silently
// falling back to an older schema number.
const AUTHORITATIVE_DB_SOURCE: &str = include_str!("../../api/db.py");

#[cfg(debug_assertions)]
const DEVELOPMENT_UPDATE_PUBLIC_KEY: [u8; 32] = [
    0x48, 0xcf, 0x74, 0xe4, 0x4e, 0xfc, 0x2f, 0x85, 0x9a, 0x49, 0x12, 0x42, 0xea, 0xc7, 0x1b, 0x91,
    0xc5, 0x20, 0x71, 0xad, 0xa9, 0xb9, 0xdb, 0xc3, 0x93, 0x9f, 0x1e, 0x32, 0xde, 0x79, 0xc1, 0x43,
];
#[cfg(debug_assertions)]
const DEVELOPMENT_RUNTIME_PUBLIC_KEY: [u8; 32] = [
    0xc0, 0x0f, 0x8e, 0x1b, 0xa4, 0xe0, 0xc9, 0xd8, 0x67, 0xf2, 0xe0, 0x08, 0xff, 0xf4, 0xa6, 0x22,
    0xf1, 0x5c, 0xe2, 0x0a, 0xae, 0xde, 0xab, 0x5d, 0xaf, 0xce, 0x8a, 0x46, 0xc5, 0x60, 0x38, 0x4e,
];
#[cfg(debug_assertions)]
const DEVELOPMENT_CATALOG_PUBLIC_KEY: [u8; 32] = [
    0x1f, 0x36, 0x2a, 0x84, 0xbc, 0x27, 0x6d, 0x2c, 0x68, 0x6a, 0x38, 0x3e, 0x66, 0x2d, 0xd9, 0xcd,
    0x74, 0x81, 0x91, 0xbb, 0x02, 0x5c, 0x6e, 0xe0, 0x07, 0xbf, 0x87, 0x81, 0xd8, 0x37, 0x15, 0xde,
];

#[derive(Debug, Clone)]
struct UpdateError(String);

impl UpdateError {
    fn new(message: impl Into<String>) -> Self {
        Self(message.into())
    }
}

impl fmt::Display for UpdateError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.0)
    }
}

impl std::error::Error for UpdateError {}

/// JSON values retained from the strict parser so signed canonical bytes are
/// independent of serde map insertion order.
#[derive(Debug, Clone)]
enum StrictJson {
    Null,
    Bool(bool),
    Signed(i64),
    Unsigned(u64),
    String(String),
    Array(Vec<StrictJson>),
    Object(BTreeMap<String, StrictJson>),
}

impl StrictJson {
    fn into_value(self) -> Value {
        match self {
            Self::Null => Value::Null,
            Self::Bool(value) => Value::Bool(value),
            Self::Signed(value) => Value::Number(value.into()),
            Self::Unsigned(value) => Value::Number(value.into()),
            Self::String(value) => Value::String(value),
            Self::Array(values) => Value::Array(values.into_iter().map(Self::into_value).collect()),
            Self::Object(values) => Value::Object(
                values
                    .into_iter()
                    .map(|(key, value)| (key, value.into_value()))
                    .collect(),
            ),
        }
    }
}

impl<'de> Deserialize<'de> for StrictJson {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: de::Deserializer<'de>,
    {
        struct Visitor;

        impl<'de> de::Visitor<'de> for Visitor {
            type Value = StrictJson;

            fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                formatter.write_str("strict JSON without floating-point values")
            }

            fn visit_unit<E>(self) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                Ok(StrictJson::Null)
            }

            fn visit_bool<E>(self, value: bool) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                Ok(StrictJson::Bool(value))
            }

            fn visit_i64<E>(self, value: i64) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                Ok(StrictJson::Signed(value))
            }

            fn visit_u64<E>(self, value: u64) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                Ok(StrictJson::Unsigned(value))
            }

            fn visit_i128<E>(self, value: i128) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                i64::try_from(value)
                    .map(StrictJson::Signed)
                    .map_err(|_| E::custom("integer is outside the supported range"))
            }

            fn visit_u128<E>(self, value: u128) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                u64::try_from(value)
                    .map(StrictJson::Unsigned)
                    .map_err(|_| E::custom("integer is outside the supported range"))
            }

            fn visit_f32<E>(self, value: f32) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                Err(E::custom(format!(
                    "floating-point JSON values are not allowed: {value}"
                )))
            }

            fn visit_f64<E>(self, value: f64) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                Err(E::custom(format!(
                    "floating-point JSON values are not allowed: {value}"
                )))
            }

            fn visit_str<E>(self, value: &str) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                if !value.is_ascii() {
                    return Err(E::custom("JSON strings must contain ASCII text"));
                }
                Ok(StrictJson::String(value.to_owned()))
            }

            fn visit_string<E>(self, value: String) -> Result<Self::Value, E>
            where
                E: de::Error,
            {
                self.visit_str(&value)
            }

            fn visit_seq<A>(self, mut access: A) -> Result<Self::Value, A::Error>
            where
                A: de::SeqAccess<'de>,
            {
                let mut values = Vec::new();
                while let Some(value) = access.next_element::<StrictJson>()? {
                    values.push(value);
                }
                Ok(StrictJson::Array(values))
            }

            fn visit_map<A>(self, mut access: A) -> Result<Self::Value, A::Error>
            where
                A: de::MapAccess<'de>,
            {
                let mut values = BTreeMap::new();
                while let Some(key) = access.next_key::<String>()? {
                    if !key.is_ascii() {
                        return Err(de::Error::custom(
                            "JSON object keys must contain ASCII text",
                        ));
                    }
                    if values.contains_key(&key) {
                        return Err(de::Error::custom(format!("duplicate JSON key: {key:?}")));
                    }
                    values.insert(key, access.next_value::<StrictJson>()?);
                }
                Ok(StrictJson::Object(values))
            }
        }

        deserializer.deserialize_any(Visitor)
    }
}

fn parse_strict_json(raw: &[u8]) -> Result<StrictJson, UpdateError> {
    let mut deserializer = serde_json::Deserializer::from_slice(raw);
    let value = StrictJson::deserialize(&mut deserializer)
        .map_err(|error| UpdateError::new(format!("invalid JSON: {error}")))?;
    deserializer
        .end()
        .map_err(|error| UpdateError::new(format!("invalid JSON trailing data: {error}")))?;
    Ok(value)
}

fn write_canonical(value: &StrictJson, output: &mut Vec<u8>) -> Result<(), UpdateError> {
    match value {
        StrictJson::Null => output.extend_from_slice(b"null"),
        StrictJson::Bool(value) => {
            output.extend_from_slice(if *value { b"true" } else { b"false" })
        }
        StrictJson::Signed(value) => output.extend_from_slice(value.to_string().as_bytes()),
        StrictJson::Unsigned(value) => output.extend_from_slice(value.to_string().as_bytes()),
        StrictJson::String(value) => output.extend_from_slice(
            serde_json::to_string(value)
                .map_err(|error| UpdateError::new(format!("cannot canonicalize string: {error}")))?
                .as_bytes(),
        ),
        StrictJson::Array(values) => {
            output.push(b'[');
            for (index, value) in values.iter().enumerate() {
                if index > 0 {
                    output.push(b',');
                }
                write_canonical(value, output)?;
            }
            output.push(b']');
        }
        StrictJson::Object(values) => {
            output.push(b'{');
            for (index, (key, value)) in values.iter().enumerate() {
                if index > 0 {
                    output.push(b',');
                }
                output.extend_from_slice(
                    serde_json::to_string(key)
                        .map_err(|error| {
                            UpdateError::new(format!("cannot canonicalize key: {error}"))
                        })?
                        .as_bytes(),
                );
                output.push(b':');
                write_canonical(value, output)?;
            }
            output.push(b'}');
        }
    }
    Ok(())
}

fn canonical_json(value: &StrictJson) -> Result<Vec<u8>, UpdateError> {
    let mut output = Vec::new();
    write_canonical(value, &mut output)?;
    Ok(output)
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    algorithm: String,
    envelope_version: u64,
    key_id: String,
    payload_sha256: String,
    payload: UpdateIndex,
    signature: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct UpdateIndex {
    schema: String,
    schema_version: u64,
    index_id: String,
    issued_at: String,
    min_client_version: String,
    channels: Vec<ChannelRecord>,
    entries: Vec<UpdateEntry>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct ChannelRecord {
    name: String,
    opt_in: bool,
    entry_ids: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct UpdateEntry {
    entry_id: String,
    channel: String,
    release_set_id: String,
    app_version: String,
    installer: InstallerArtifact,
    runtime_manifest: SignedArtifact,
    catalog: SignedArtifact,
    database: DatabaseCompatibility,
    rollback: RollbackRequirements,
    release_notes_url: String,
    rollout: Rollout,
    requires_restart: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct InstallerArtifact {
    release_set_id: String,
    installer_name: String,
    version: String,
    url: String,
    size_bytes: u64,
    sha256: String,
    provenance: Provenance,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct SignedArtifact {
    release_set_id: String,
    #[serde(alias = "manifest_id", alias = "catalog_id")]
    artifact_id: String,
    version: String,
    url: String,
    size_bytes: u64,
    sha256: String,
    key_id: String,
    provenance: Provenance,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Provenance {
    source_url: String,
    source_revision: String,
    license_id: String,
    license_url: String,
    audit_status: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct DatabaseCompatibility {
    from_schema_version: u64,
    target_schema_version: u64,
    minimum_readable_schema_version: u64,
    migration: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct RollbackRequirements {
    minimum_readable_app_version: String,
    minimum_readable_runtime_manifest_version: String,
    minimum_readable_schema_version: u64,
    previous_runtime_required: bool,
    snapshot_required: bool,
    compatible: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Rollout {
    percentage: u64,
    mandatory: bool,
    paused: bool,
}

#[derive(Debug, Clone)]
struct VerifiedUpdate {
    envelope: Envelope,
    canonical_payload: Vec<u8>,
    raw_envelope: Vec<u8>,
    allow_development: bool,
}

fn expect_string(value: &str, path: &str) -> Result<(), UpdateError> {
    if value.is_empty() || !value.is_ascii() {
        return Err(UpdateError::new(format!(
            "{path} must be a non-empty ASCII string"
        )));
    }
    Ok(())
}

fn expect_id(value: &str, path: &str, min: usize, max: usize) -> Result<(), UpdateError> {
    expect_string(value, path)?;
    if value.len() < min
        || value.len() > max
        || !value.chars().enumerate().all(|(index, character)| {
            (index == 0 && (character.is_ascii_lowercase() || character.is_ascii_digit()))
                || (index > 0
                    && (character.is_ascii_lowercase()
                        || character.is_ascii_digit()
                        || matches!(character, '.' | '_' | '-')))
        })
    {
        return Err(UpdateError::new(format!("{path} has an invalid value")));
    }
    Ok(())
}

fn expect_key_id(value: &str, path: &str) -> Result<(), UpdateError> {
    expect_string(value, path)?;
    if value.len() < 3
        || value.len() > 64
        || !value.chars().enumerate().all(|(index, character)| {
            (index == 0 && character.is_ascii_alphanumeric())
                || (index > 0
                    && (character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-')))
        })
    {
        return Err(UpdateError::new(format!("{path} has an invalid value")));
    }
    Ok(())
}

fn expect_version(value: &str, path: &str) -> Result<(), UpdateError> {
    expect_string(value, path)?;
    let boundary = value
        .find(|character| matches!(character, '-' | '+'))
        .unwrap_or(value.len());
    let core = &value[..boundary];
    let parts: Vec<&str> = core.split('.').collect();
    if !(parts.len() == 3 || parts.len() == 4)
        || parts.iter().any(|part| {
            part.is_empty() || !part.chars().all(|character| character.is_ascii_digit())
        })
    {
        return Err(UpdateError::new(format!("{path} has an invalid value")));
    }
    let suffix = &value[boundary..];
    if suffix.is_empty() {
        return Ok(());
    }
    if !suffix
        .chars()
        .skip(1)
        .all(|character| character.is_ascii_alphanumeric() || matches!(character, '.' | '-'))
        || !matches!(suffix.as_bytes().first(), Some(&b'-') | Some(&b'+'))
        || suffix.len() == 1
    {
        return Err(UpdateError::new(format!("{path} has an invalid value")));
    }
    Ok(())
}

fn expect_utc_timestamp(value: &str, path: &str) -> Result<(), UpdateError> {
    expect_string(value, path)?;
    let bytes = value.as_bytes();
    if bytes.len() != 20
        || bytes[4] != b'-'
        || bytes[7] != b'-'
        || bytes[10] != b'T'
        || bytes[13] != b':'
        || bytes[16] != b':'
        || bytes[19] != b'Z'
        || ![0..4, 5..7, 8..10, 11..13, 14..16, 17..19]
            .into_iter()
            .all(|range| bytes[range].iter().all(|byte| byte.is_ascii_digit()))
    {
        return Err(UpdateError::new(format!("{path} must be a UTC timestamp")));
    }
    let number = |range: std::ops::Range<usize>| {
        std::str::from_utf8(&bytes[range])
            .ok()
            .and_then(|value| value.parse::<u64>().ok())
            .unwrap_or(0)
    };
    let year = number(0..4);
    let month = number(5..7);
    let day = number(8..10);
    let days_in_month = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if year % 400 == 0 || year % 4 == 0 && year % 100 != 0 => 29,
        2 => 28,
        _ => 0,
    };
    if year < 2000
        || days_in_month == 0
        || day == 0
        || day > days_in_month
        || number(11..13) > 23
        || number(14..16) > 59
        || number(17..19) > 59
    {
        return Err(UpdateError::new(format!(
            "{path} is not a valid UTC timestamp"
        )));
    }
    Ok(())
}

fn version_parts(value: &str) -> Result<([u64; 4], Vec<String>), UpdateError> {
    expect_version(value, "version")?;
    let without_build = value.split('+').next().unwrap_or(value);
    let (core, prerelease) = without_build
        .split_once('-')
        .map_or((without_build, ""), |parts| parts);
    let values: Vec<u64> = core
        .split('.')
        .map(|part| {
            part.parse::<u64>()
                .map_err(|_| UpdateError::new("version number is too large"))
        })
        .collect::<Result<_, _>>()?;
    let mut numbers = [0_u64; 4];
    for (index, number) in values.into_iter().enumerate() {
        numbers[index] = number;
    }
    Ok((
        numbers,
        if prerelease.is_empty() {
            Vec::new()
        } else {
            prerelease.split('.').map(str::to_owned).collect()
        },
    ))
}

fn compare_versions(left: &str, right: &str) -> Result<std::cmp::Ordering, UpdateError> {
    let (left_numbers, left_pre) = version_parts(left)?;
    let (right_numbers, right_pre) = version_parts(right)?;
    match left_numbers.cmp(&right_numbers) {
        std::cmp::Ordering::Equal => {
            if left_pre.is_empty() || right_pre.is_empty() {
                Ok(left_pre.is_empty().cmp(&right_pre.is_empty()))
            } else {
                for (left_id, right_id) in left_pre.iter().zip(right_pre.iter()) {
                    if left_id == right_id {
                        continue;
                    }
                    let left_numeric = left_id.chars().all(|character| character.is_ascii_digit());
                    let right_numeric =
                        right_id.chars().all(|character| character.is_ascii_digit());
                    return Ok(if left_numeric && right_numeric {
                        left_id
                            .parse::<u64>()
                            .unwrap_or(u64::MAX)
                            .cmp(&right_id.parse::<u64>().unwrap_or(u64::MAX))
                    } else if left_numeric != right_numeric {
                        if left_numeric {
                            std::cmp::Ordering::Less
                        } else {
                            std::cmp::Ordering::Greater
                        }
                    } else {
                        left_id.cmp(right_id)
                    });
                }
                Ok(left_pre.len().cmp(&right_pre.len()))
            }
        }
        ordering => Ok(ordering),
    }
}

fn expect_sha256(value: &str, path: &str) -> Result<(), UpdateError> {
    expect_string(value, path)?;
    if value.len() != 64
        || !value
            .chars()
            .all(|character| character.is_ascii_hexdigit() && !character.is_ascii_uppercase())
    {
        return Err(UpdateError::new(format!(
            "{path} must be a lowercase SHA-256 digest"
        )));
    }
    Ok(())
}

fn expect_url(value: &str, path: &str, allow_development: bool) -> Result<(), UpdateError> {
    expect_string(value, path)?;
    let parsed = Url::parse(value).map_err(|_| UpdateError::new(format!("{path} is malformed")))?;
    let host = parsed.host_str().unwrap_or_default().to_ascii_lowercase();
    if parsed.scheme() != "https"
        || parsed.port().is_some()
        || parsed.path().is_empty()
        || parsed.path() == "/"
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.fragment().is_some()
        || (!allow_development
            && (host == "localhost" || host == "example.invalid" || host.ends_with(".invalid")))
    {
        return Err(UpdateError::new(format!(
            "{path} must be a secure HTTPS resource URL"
        )));
    }
    Ok(())
}

fn expect_filename(value: &str, path: &str) -> Result<(), UpdateError> {
    expect_string(value, path)?;
    if value == "."
        || value == ".."
        || value.contains('/')
        || value.contains('\\')
        || value.contains(':')
        || !value
            .chars()
            .next()
            .is_some_and(|character| character.is_ascii_alphanumeric())
        || !value.chars().all(|character| {
            character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-')
        })
        || !value.to_ascii_lowercase().ends_with(".exe")
    {
        return Err(UpdateError::new(format!(
            "{path} must be a safe Windows executable filename"
        )));
    }
    Ok(())
}

fn validate_provenance(
    provenance: &Provenance,
    path: &str,
    allow_development: bool,
) -> Result<(), UpdateError> {
    expect_url(
        &provenance.source_url,
        &format!("{path}.source_url"),
        allow_development,
    )?;
    expect_string(
        &provenance.source_revision,
        &format!("{path}.source_revision"),
    )?;
    expect_string(&provenance.license_id, &format!("{path}.license_id"))?;
    expect_url(
        &provenance.license_url,
        &format!("{path}.license_url"),
        allow_development,
    )?;
    expect_string(&provenance.audit_status, &format!("{path}.audit_status"))?;
    if !["audited", "example-only"].contains(&provenance.audit_status.as_str())
        || provenance.audit_status == "example-only" && !allow_development
    {
        return Err(UpdateError::new(format!(
            "{path}.audit_status is not allowed"
        )));
    }
    Ok(())
}

fn validate_artifact_common(
    artifact: &SignedArtifact,
    path: &str,
    allow_development: bool,
) -> Result<(), UpdateError> {
    expect_id(
        &artifact.release_set_id,
        &format!("{path}.release_set_id"),
        3,
        128,
    )?;
    expect_id(
        &artifact.artifact_id,
        &format!("{path}.artifact_id"),
        2,
        128,
    )?;
    expect_version(&artifact.version, &format!("{path}.version"))?;
    expect_url(&artifact.url, &format!("{path}.url"), allow_development)?;
    if artifact.size_bytes == 0 || artifact.size_bytes > MAX_INTEGER {
        return Err(UpdateError::new(format!(
            "{path}.size_bytes is outside the supported range"
        )));
    }
    expect_sha256(&artifact.sha256, &format!("{path}.sha256"))?;
    expect_key_id(&artifact.key_id, &format!("{path}.key_id"))?;
    validate_provenance(
        &artifact.provenance,
        &format!("{path}.provenance"),
        allow_development,
    )
}

fn validate_index(index: &UpdateIndex, allow_development: bool) -> Result<(), UpdateError> {
    if index.schema != SCHEMA_NAME || index.schema_version != SCHEMA_VERSION {
        return Err(UpdateError::new("update index schema is unsupported"));
    }
    expect_id(&index.index_id, "payload.index_id", 3, 128)?;
    expect_utc_timestamp(&index.issued_at, "payload.issued_at")?;
    expect_version(&index.min_client_version, "payload.min_client_version")?;
    if index.channels.len() != CHANNELS.len() || index.entries.is_empty() {
        return Err(UpdateError::new(
            "payload channels or entries are incomplete",
        ));
    }
    let mut channel_ids = BTreeMap::new();
    for (index, channel) in index.channels.iter().enumerate() {
        if channel.name != CHANNELS[index]
            || channel.opt_in != (channel.name == "beta")
            || channel
                .entry_ids
                .windows(2)
                .any(|window| window[0] >= window[1])
        {
            return Err(UpdateError::new(
                "payload.channels must be stable then beta with sorted entry ids",
            ));
        }
        expect_string(&channel.name, &format!("payload.channels[{index}].name"))?;
        for (entry_index, entry_id) in channel.entry_ids.iter().enumerate() {
            expect_id(
                entry_id,
                &format!("payload.channels[{index}].entry_ids[{entry_index}]"),
                3,
                128,
            )?;
        }
        if channel_ids
            .insert(channel.name.clone(), channel.entry_ids.clone())
            .is_some()
        {
            return Err(UpdateError::new("duplicate update channel"));
        }
    }
    let mut entry_ids = BTreeSet::new();
    let mut release_sets = BTreeSet::new();
    for (entry_index, entry) in index.entries.iter().enumerate() {
        let path = format!("payload.entries[{entry_index}]");
        expect_id(&entry.entry_id, &format!("{path}.entry_id"), 3, 128)?;
        if !entry_ids.insert(entry.entry_id.clone()) {
            return Err(UpdateError::new(format!(
                "duplicate update entry: {}",
                entry.entry_id
            )));
        }
        if !CHANNELS.contains(&entry.channel.as_str()) {
            return Err(UpdateError::new(format!("{path}.channel is unknown")));
        }
        expect_id(
            &entry.release_set_id,
            &format!("{path}.release_set_id"),
            3,
            128,
        )?;
        if !release_sets.insert(entry.release_set_id.clone()) {
            return Err(UpdateError::new(format!(
                "duplicate release set: {}",
                entry.release_set_id
            )));
        }
        expect_version(&entry.app_version, &format!("{path}.app_version"))?;
        expect_filename(
            &entry.installer.installer_name,
            &format!("{path}.installer.installer_name"),
        )?;
        expect_id(
            &entry.installer.release_set_id,
            &format!("{path}.installer.release_set_id"),
            3,
            128,
        )?;
        if entry.installer.release_set_id != entry.release_set_id
            || entry.installer.version != entry.app_version
        {
            return Err(UpdateError::new(format!(
                "{path}.installer is not bound to the release set"
            )));
        }
        expect_url(
            &entry.installer.url,
            &format!("{path}.installer.url"),
            allow_development,
        )?;
        if entry.installer.size_bytes == 0 || entry.installer.size_bytes > MAX_INTEGER {
            return Err(UpdateError::new(format!(
                "{path}.installer.size_bytes is invalid"
            )));
        }
        expect_sha256(&entry.installer.sha256, &format!("{path}.installer.sha256"))?;
        validate_provenance(
            &entry.installer.provenance,
            &format!("{path}.installer.provenance"),
            allow_development,
        )?;
        for (name, artifact) in [
            ("runtime_manifest", &entry.runtime_manifest),
            ("catalog", &entry.catalog),
        ] {
            validate_artifact_common(artifact, &format!("{path}.{name}"), allow_development)?;
            if artifact.release_set_id != entry.release_set_id {
                return Err(UpdateError::new(format!(
                    "{path}.{name}.release_set_id is not bound"
                )));
            }
        }
        let database = &entry.database;
        if database.from_schema_version == 0
            || database.target_schema_version == 0
            || database.minimum_readable_schema_version == 0
            || database.minimum_readable_schema_version > database.from_schema_version
            || database.target_schema_version < database.from_schema_version
            || !MIGRATION_MODES.contains(&database.migration.as_str())
            || database.target_schema_version == database.from_schema_version
                && database.migration != "none"
            || database.target_schema_version > database.from_schema_version
                && database.migration == "none"
        {
            return Err(UpdateError::new(format!("{path}.database is invalid")));
        }
        let rollback = &entry.rollback;
        expect_version(
            &rollback.minimum_readable_app_version,
            &format!("{path}.rollback.minimum_readable_app_version"),
        )?;
        expect_version(
            &rollback.minimum_readable_runtime_manifest_version,
            &format!("{path}.rollback.minimum_readable_runtime_manifest_version"),
        )?;
        if rollback.minimum_readable_schema_version == 0
            || rollback.minimum_readable_schema_version > database.from_schema_version
            || !rollback.previous_runtime_required
            || !rollback.snapshot_required
            || !rollback.compatible
        {
            return Err(UpdateError::new(format!("{path}.rollback is not safe")));
        }
        expect_url(
            &entry.release_notes_url,
            &format!("{path}.release_notes_url"),
            allow_development,
        )?;
        if entry.rollout.percentage > 100
            || entry.rollout.percentage == 0 && entry.rollout.mandatory
            || !entry.requires_restart
        {
            return Err(UpdateError::new(format!(
                "{path}.rollout or restart policy is invalid"
            )));
        }
        if entry_index > 0 {
            let previous = &index.entries[entry_index - 1];
            let channel_order = CHANNELS
                .iter()
                .position(|value| *value == previous.channel)
                .unwrap_or(0)
                .cmp(
                    &CHANNELS
                        .iter()
                        .position(|value| *value == entry.channel)
                        .unwrap_or(0),
                );
            let version_order = compare_versions(&previous.app_version, &entry.app_version)?;
            if channel_order == std::cmp::Ordering::Greater
                || channel_order == std::cmp::Ordering::Equal
                    && (version_order == std::cmp::Ordering::Greater
                        || version_order == std::cmp::Ordering::Equal
                            && previous.entry_id >= entry.entry_id)
            {
                return Err(UpdateError::new(
                    "payload.entries must be sorted by channel and version",
                ));
            }
        }
    }
    let referenced: BTreeSet<String> = channel_ids.values().flatten().cloned().collect();
    if referenced != entry_ids {
        return Err(UpdateError::new(
            "channel entry ids do not exactly reference entries",
        ));
    }
    for entry in &index.entries {
        if channel_ids
            .get(&entry.channel)
            .map_or(true, |ids| !ids.contains(&entry.entry_id))
        {
            return Err(UpdateError::new("entry is assigned to the wrong channel"));
        }
    }
    Ok(())
}

fn decode_signature(value: &str) -> Result<Signature, UpdateError> {
    expect_string(value, "envelope.signature")?;
    if value.len() != 86 || value.contains('=') {
        return Err(UpdateError::new(
            "envelope.signature must be an unpadded 64-byte base64url value",
        ));
    }
    let decoded = general_purpose::URL_SAFE_NO_PAD
        .decode(value)
        .map_err(|_| UpdateError::new("envelope.signature is not valid base64url"))?;
    if decoded.len() != 64 || general_purpose::URL_SAFE_NO_PAD.encode(&decoded) != value {
        return Err(UpdateError::new(
            "envelope.signature is not canonical base64url",
        ));
    }
    Signature::from_slice(&decoded)
        .map_err(|_| UpdateError::new("envelope.signature must decode to 64 bytes"))
}

fn trusted_update_key(key_id: &str, allow_development: bool) -> Result<VerifyingKey, UpdateError> {
    if generated_trust::PRODUCTION_TRUST_READY && key_id == generated_trust::UPDATE_KEY_ID {
        return VerifyingKey::from_bytes(&generated_trust::UPDATE_PUBLIC_KEY).map_err(|error| {
            UpdateError::new(format!("embedded update signing key is invalid: {error}"))
        });
    }
    #[cfg(debug_assertions)]
    if allow_development && key_id == "dev-updates-2026" {
        return VerifyingKey::from_bytes(&DEVELOPMENT_UPDATE_PUBLIC_KEY).map_err(|error| {
            UpdateError::new(format!(
                "embedded development update signing key is invalid: {error}"
            ))
        });
    }
    #[cfg(not(debug_assertions))]
    let _ = allow_development;
    if !generated_trust::PRODUCTION_TRUST_READY {
        return Err(UpdateError::new(
            "production update signing key is not configured; release is blocked",
        ));
    }
    Err(UpdateError::new("update envelope key id is not trusted"))
}

fn trusted_nested_key_bytes(
    key_id: &str,
    catalog: bool,
    allow_development: bool,
) -> Result<[u8; 32], UpdateError> {
    let release_id = if catalog {
        generated_trust::CATALOG_KEY_ID
    } else {
        generated_trust::RUNTIME_KEY_ID
    };
    let release_key = if catalog {
        &generated_trust::CATALOG_PUBLIC_KEY
    } else {
        &generated_trust::RUNTIME_PUBLIC_KEY
    };
    if generated_trust::PRODUCTION_TRUST_READY && key_id == release_id {
        return Ok(*release_key);
    }
    if !generated_trust::PRODUCTION_TRUST_READY {
        #[cfg(not(debug_assertions))]
        {
            let _ = (key_id, catalog);
            return Err(UpdateError::new(
                "production component signing key is not configured; release is blocked",
            ));
        }
    }
    #[cfg(debug_assertions)]
    {
        let expected: &[&str] = if catalog {
            &["dev-catalog-2026", "catalog-example-2026"]
        } else {
            &["dev-example-2026", "runtime-example-2026"]
        };
        let bytes = if catalog {
            DEVELOPMENT_CATALOG_PUBLIC_KEY
        } else {
            DEVELOPMENT_RUNTIME_PUBLIC_KEY
        };
        if allow_development && expected.contains(&key_id) && bytes.iter().any(|byte| *byte != 0) {
            return Ok(bytes);
        }
    }
    Err(UpdateError::new("component signing key id is not trusted"))
}

fn trusted_nested_key(
    key_id: &str,
    catalog: bool,
    allow_development: bool,
) -> Result<VerifyingKey, UpdateError> {
    let bytes = trusted_nested_key_bytes(key_id, catalog, allow_development)?;
    VerifyingKey::from_bytes(&bytes).map_err(|error| {
        UpdateError::new(format!(
            "embedded component signing key is invalid: {error}"
        ))
    })
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct ComponentEnvelope {
    algorithm: String,
    envelope_version: u64,
    key_id: String,
    payload_sha256: String,
    payload: Value,
    signature: String,
}

fn verify_signed_component(
    bytes: &[u8],
    expected_schema: &str,
    expected_id: &str,
    expected_version: &str,
    expected_key_id: &str,
    catalog: bool,
    allow_development: bool,
) -> Result<(), UpdateError> {
    let strict = parse_strict_json(bytes)?;
    let root = match &strict {
        StrictJson::Object(value) => value,
        _ => {
            return Err(UpdateError::new(
                "signed component envelope must be an object",
            ))
        }
    };
    let required = [
        "algorithm",
        "envelope_version",
        "key_id",
        "payload_sha256",
        "payload",
        "signature",
    ];
    if root.len() != required.len() || required.iter().any(|key| !root.contains_key(*key)) {
        return Err(UpdateError::new(
            "signed component envelope has an invalid shape",
        ));
    }
    let value = strict.clone().into_value();
    let envelope: ComponentEnvelope = serde_json::from_value(value)
        .map_err(|error| UpdateError::new(format!("invalid signed component envelope: {error}")))?;
    if envelope.algorithm != SIGNATURE_ALGORITHM || envelope.envelope_version != ENVELOPE_VERSION {
        return Err(UpdateError::new(
            "signed component envelope version or algorithm is unsupported",
        ));
    }
    if envelope.key_id != expected_key_id {
        return Err(UpdateError::new(
            "signed component key id does not match the update set",
        ));
    }
    expect_sha256(&envelope.payload_sha256, "component.payload_sha256")?;
    let payload_json = root
        .get("payload")
        .ok_or_else(|| UpdateError::new("signed component envelope is missing payload"))?;
    let canonical = canonical_json(payload_json)?;
    let digest = format!("{:x}", Sha256::digest(&canonical));
    if digest != envelope.payload_sha256 {
        return Err(UpdateError::new("signed component payload digest mismatch"));
    }
    let signature = decode_signature(&envelope.signature)?;
    let key = trusted_nested_key(&envelope.key_id, catalog, allow_development)?;
    if key.verify(&canonical, &signature).is_err() {
        return Err(UpdateError::new(
            "signed component signature verification failed",
        ));
    }
    let payload = match payload_json {
        StrictJson::Object(value) => value,
        _ => {
            return Err(UpdateError::new(
                "signed component payload must be an object",
            ))
        }
    };
    let schema = payload.get("schema").and_then(|value| match value {
        StrictJson::String(value) => Some(value.as_str()),
        _ => None,
    });
    if schema != Some(expected_schema) {
        return Err(UpdateError::new(
            "signed component schema does not match the update set",
        ));
    }
    let id_key = if catalog { "catalog_id" } else { "manifest_id" };
    let id = payload.get(id_key).and_then(|value| match value {
        StrictJson::String(value) => Some(value.as_str()),
        _ => None,
    });
    if id != Some(expected_id) {
        return Err(UpdateError::new(
            "signed component id does not match the update set",
        ));
    }
    let version = if catalog {
        payload
            .get("catalog_version")
            .and_then(|value| match value {
                StrictJson::String(value) => Some(value.as_str()),
                _ => None,
            })
    } else {
        payload.get("release").and_then(|value| match value {
            StrictJson::Object(release) => {
                release
                    .get("runtime_version")
                    .and_then(|value| match value {
                        StrictJson::String(value) => Some(value.as_str()),
                        _ => None,
                    })
            }
            _ => None,
        })
    };
    if version != Some(expected_version) {
        return Err(UpdateError::new(
            "signed component version does not match the update set",
        ));
    }
    Ok(())
}

fn verify_update_envelope(
    raw: &[u8],
    allow_development: bool,
) -> Result<VerifiedUpdate, UpdateError> {
    if raw.len() as u64 > MAX_ENVELOPE_BYTES {
        return Err(UpdateError::new("signed update index is too large"));
    }
    let strict = parse_strict_json(raw)?;
    let root = match &strict {
        StrictJson::Object(value) => value,
        _ => return Err(UpdateError::new("update envelope must be an object")),
    };
    let value = strict.clone().into_value();
    let envelope: Envelope = serde_json::from_value(value)
        .map_err(|error| UpdateError::new(format!("invalid update envelope schema: {error}")))?;
    if envelope.envelope_version != ENVELOPE_VERSION || envelope.algorithm != SIGNATURE_ALGORITHM {
        return Err(UpdateError::new(
            "update envelope version or algorithm is unsupported",
        ));
    }
    expect_key_id(&envelope.key_id, "envelope.key_id")?;
    expect_sha256(&envelope.payload_sha256, "envelope.payload_sha256")?;
    let payload_json = root
        .get("payload")
        .ok_or_else(|| UpdateError::new("update envelope is missing payload"))?;
    let canonical_payload = canonical_json(payload_json)?;
    let digest = format!("{:x}", Sha256::digest(&canonical_payload));
    if digest != envelope.payload_sha256 {
        return Err(UpdateError::new(
            "update envelope payload_sha256 does not match canonical payload",
        ));
    }
    validate_index(&envelope.payload, allow_development)?;
    let signature = decode_signature(&envelope.signature)?;
    let key = trusted_update_key(&envelope.key_id, allow_development)?;
    if key.verify(&canonical_payload, &signature).is_err() {
        return Err(UpdateError::new(
            "update envelope signature verification failed",
        ));
    }
    Ok(VerifiedUpdate {
        envelope,
        canonical_payload,
        raw_envelope: raw.to_vec(),
        allow_development,
    })
}

fn compare_entries(
    left: &UpdateEntry,
    right: &UpdateEntry,
) -> Result<std::cmp::Ordering, UpdateError> {
    let left_channel = CHANNELS
        .iter()
        .position(|channel| *channel == left.channel)
        .unwrap_or(usize::MAX);
    let right_channel = CHANNELS
        .iter()
        .position(|channel| *channel == right.channel)
        .unwrap_or(usize::MAX);
    match left_channel.cmp(&right_channel) {
        std::cmp::Ordering::Equal => match compare_versions(&left.app_version, &right.app_version)?
        {
            std::cmp::Ordering::Equal => Ok(left.entry_id.cmp(&right.entry_id)),
            ordering => Ok(ordering),
        },
        ordering => Ok(ordering),
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UpdatePlan {
    pub(crate) action: String,
    pub(crate) reason: String,
    pub(crate) channel: String,
    pub(crate) entry_id: Option<String>,
    pub(crate) app_version: Option<String>,
    pub(crate) release_set_id: Option<String>,
    pub(crate) mandatory: bool,
    pub(crate) requires_restart: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UpdateStatus {
    pub(crate) phase: String,
    pub(crate) channel: String,
    pub(crate) beta_opt_in: bool,
    pub(crate) current_app_version: String,
    pub(crate) current_runtime_manifest_version: String,
    pub(crate) current_catalog_version: String,
    pub(crate) db_schema_version: u64,
    pub(crate) index_id: Option<String>,
    pub(crate) last_checked: Option<String>,
    pub(crate) entry_id: Option<String>,
    pub(crate) app_version: Option<String>,
    pub(crate) release_set_id: Option<String>,
    pub(crate) action: Option<String>,
    pub(crate) mandatory: bool,
    pub(crate) requires_restart: bool,
    pub(crate) total_bytes: u64,
    pub(crate) downloaded_bytes: u64,
    pub(crate) active_jobs: bool,
    pub(crate) active_transfers: bool,
    pub(crate) pending_apply: bool,
    pub(crate) can_rollback: bool,
    pub(crate) production_trust_ready: bool,
    pub(crate) error: Option<String>,
}

/// A catalog is usable by the managed API only after the updater has verified
/// the complete staged release set and selected the corresponding embedded
/// trust key.  The runtime receives this narrow value; it never discovers a
/// catalog from ambient environment variables or arbitrary filesystem paths.
#[derive(Debug, Clone)]
pub(crate) struct CatalogRuntimeConfig {
    pub(crate) path: PathBuf,
    pub(crate) public_key_path: PathBuf,
    pub(crate) key_id: String,
    pub(crate) allow_development: bool,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct UpdatePlanRequest {
    pub(crate) requested_channel: Option<String>,
    pub(crate) channel_change_confirmed: bool,
    pub(crate) rollout_bucket: Option<u64>,
    pub(crate) active_jobs: Option<bool>,
    pub(crate) active_transfers: Option<bool>,
    pub(crate) pre_migration_snapshot_schema: Option<u64>,
    pub(crate) previous_runtime_available: Option<bool>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct UpdateChannelRequest {
    pub(crate) channel: String,
    pub(crate) confirm: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct UpdateActivityRequest {
    pub(crate) active_jobs: bool,
    pub(crate) active_transfers: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct UpdateRollbackRequest {
    pub(crate) entry_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct StagedArtifact {
    kind: String,
    path: String,
    size_bytes: u64,
    sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct PersistedState {
    version: u64,
    phase: String,
    channel: String,
    beta_opt_in: bool,
    current_app_version: String,
    current_runtime_manifest_version: String,
    current_catalog_version: String,
    db_schema_version: u64,
    index_id: Option<String>,
    last_checked: Option<String>,
    entry_id: Option<String>,
    app_version: Option<String>,
    release_set_id: Option<String>,
    action: Option<String>,
    mandatory: bool,
    requires_restart: bool,
    total_bytes: u64,
    downloaded_bytes: u64,
    active_jobs: bool,
    active_transfers: bool,
    pre_migration_snapshot_schema: Option<u64>,
    previous_runtime_available: bool,
    pending_apply: bool,
    snapshot_path: Option<String>,
    staged_artifacts: Vec<StagedArtifact>,
    error: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct ApplyMarker {
    version: u64,
    operation: String,
    entry_id: String,
    release_set_id: String,
    staged_directory: String,
    installer_path: String,
    snapshot_path: Option<String>,
    created_at: String,
}

#[derive(Debug, Clone)]
struct PlanningState {
    channel: String,
    beta_opt_in: bool,
    app_version: String,
    runtime_manifest_version: String,
    catalog_version: String,
    db_schema_version: u64,
    active_jobs: bool,
    active_transfers: bool,
    pre_migration_snapshot_schema: Option<u64>,
    previous_runtime_available: bool,
}

fn authoritative_database_schema_version() -> Option<u64> {
    let mut in_migrations = false;
    let mut highest = None;
    for line in AUTHORITATIVE_DB_SOURCE.lines() {
        let line = line.trim();
        if !in_migrations {
            if line == "_MIGRATIONS = (" {
                in_migrations = true;
            }
            continue;
        }
        if line == ")" {
            break;
        }
        let Some(version_text) = line
            .strip_prefix('(')
            .and_then(|value| value.split(',').next())
        else {
            continue;
        };
        let Ok(version) = version_text.parse::<u64>() else {
            continue;
        };
        highest = Some(highest.map_or(version, |current: u64| current.max(version)));
    }
    highest
}

fn current_database_schema_version() -> u64 {
    let authoritative = authoritative_database_schema_version().unwrap_or(0);
    // An environment value is accepted only when it agrees with the source
    // migration table. This keeps test/deployment configuration useful while
    // preventing an old fallback from advertising compatibility with a newer
    // API database.
    env::var("JINX_DB_SCHEMA_VERSION")
        .ok()
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|value| *value == authoritative)
        .unwrap_or(authoritative)
}

fn default_persisted_state() -> PersistedState {
    PersistedState {
        version: STATE_VERSION,
        phase: "idle".to_owned(),
        channel: "stable".to_owned(),
        beta_opt_in: false,
        current_app_version: env!("CARGO_PKG_VERSION").to_owned(),
        current_runtime_manifest_version: env::var("JINX_RUNTIME_MANIFEST_VERSION")
            .unwrap_or_else(|_| "2026.08.0".to_owned()),
        current_catalog_version: env::var("JINX_CATALOG_VERSION")
            .unwrap_or_else(|_| "2026.08.0".to_owned()),
        db_schema_version: current_database_schema_version(),
        index_id: None,
        last_checked: None,
        entry_id: None,
        app_version: None,
        release_set_id: None,
        action: None,
        mandatory: false,
        requires_restart: false,
        total_bytes: 0,
        downloaded_bytes: 0,
        active_jobs: false,
        active_transfers: false,
        pre_migration_snapshot_schema: None,
        previous_runtime_available: false,
        pending_apply: false,
        snapshot_path: None,
        staged_artifacts: Vec::new(),
        error: None,
    }
}

fn planning_state(state: &PersistedState, request: &UpdatePlanRequest) -> PlanningState {
    PlanningState {
        channel: state.channel.clone(),
        beta_opt_in: state.beta_opt_in,
        app_version: state.current_app_version.clone(),
        runtime_manifest_version: state.current_runtime_manifest_version.clone(),
        catalog_version: state.current_catalog_version.clone(),
        db_schema_version: state.db_schema_version,
        active_jobs: request.active_jobs.unwrap_or(state.active_jobs),
        active_transfers: request.active_transfers.unwrap_or(state.active_transfers),
        pre_migration_snapshot_schema: request
            .pre_migration_snapshot_schema
            .or(state.pre_migration_snapshot_schema),
        previous_runtime_available: request
            .previous_runtime_available
            .unwrap_or(state.previous_runtime_available),
    }
}

fn refusal(channel: &str, reason: &str, entry: Option<&UpdateEntry>) -> UpdatePlan {
    UpdatePlan {
        action: "refuse".to_owned(),
        reason: reason.to_owned(),
        channel: channel.to_owned(),
        entry_id: entry.map(|item| item.entry_id.clone()),
        app_version: entry.map(|item| item.app_version.clone()),
        release_set_id: entry.map(|item| item.release_set_id.clone()),
        mandatory: entry.is_some_and(|item| item.rollout.mandatory),
        requires_restart: entry.is_some_and(|item| item.requires_restart),
    }
}

fn plan_for_entry(action: &str, reason: &str, entry: &UpdateEntry) -> UpdatePlan {
    debug_assert!(UPDATE_ACTIONS.contains(&action));
    UpdatePlan {
        action: action.to_owned(),
        reason: reason.to_owned(),
        channel: entry.channel.clone(),
        entry_id: Some(entry.entry_id.clone()),
        app_version: Some(entry.app_version.clone()),
        release_set_id: Some(entry.release_set_id.clone()),
        mandatory: entry.rollout.mandatory,
        requires_restart: entry.requires_restart,
    }
}

fn plan_update(
    index: &UpdateIndex,
    state: &PlanningState,
    request: &UpdatePlanRequest,
) -> Result<UpdatePlan, UpdateError> {
    if !CHANNELS.contains(&state.channel.as_str()) {
        return Err(UpdateError::new("installed channel is unknown"));
    }
    let channel = request
        .requested_channel
        .as_deref()
        .unwrap_or(&state.channel);
    if !CHANNELS.contains(&channel) {
        return Err(UpdateError::new("requested channel is unknown"));
    }
    if channel != state.channel && !request.channel_change_confirmed {
        return Ok(refusal(
            channel,
            "channel-switch-requires-confirmation",
            None,
        ));
    }
    if channel == "beta" && !state.beta_opt_in {
        return Ok(refusal(channel, "beta-opt-in-required", None));
    }
    let rollout_bucket = request.rollout_bucket.unwrap_or(0);
    if rollout_bucket > 99 {
        return Err(UpdateError::new("rollout_bucket must be between 0 and 99"));
    }
    let entries: Vec<&UpdateEntry> = index
        .entries
        .iter()
        .filter(|entry| entry.channel == channel)
        .collect();
    if entries.is_empty() {
        return Ok(refusal(channel, "no-release-for-channel", None));
    }
    let newer: Vec<&UpdateEntry> = entries
        .iter()
        .copied()
        .filter(|entry| {
            compare_versions(&entry.app_version, &state.app_version)
                .unwrap_or(std::cmp::Ordering::Less)
                == std::cmp::Ordering::Greater
        })
        .collect();
    if newer.is_empty() {
        if entries.iter().all(|entry| {
            compare_versions(&entry.app_version, &state.app_version)
                .unwrap_or(std::cmp::Ordering::Equal)
                == std::cmp::Ordering::Less
        }) {
            return Ok(refusal(channel, "downgrade-not-allowed", None));
        }
        return Ok(refusal(channel, "no-newer-release", None));
    }
    let entry = newer
        .into_iter()
        .max_by(|left, right| compare_entries(left, right).unwrap_or(std::cmp::Ordering::Equal))
        .expect("newer is not empty");
    if entry.rollout.paused {
        return Ok(refusal(channel, "rollout-paused", Some(entry)));
    }
    if entry.rollout.percentage == 0 || rollout_bucket >= entry.rollout.percentage {
        return Ok(refusal(channel, "rollout-not-active", Some(entry)));
    }
    if entry.database.from_schema_version != state.db_schema_version {
        return Ok(refusal(channel, "database-schema-mismatch", Some(entry)));
    }
    if state.active_jobs || state.active_transfers {
        return Ok(plan_for_entry("wait-for-restart", "active-work", entry));
    }
    if entry.database.target_schema_version != entry.database.from_schema_version
        && state.pre_migration_snapshot_schema != Some(state.db_schema_version)
    {
        return Ok(plan_for_entry(
            "snapshot-required",
            "pre-migration-snapshot-required",
            entry,
        ));
    }
    Ok(plan_for_entry("download", "update-ready", entry))
}

fn plan_rollback(
    index: &UpdateIndex,
    state: &PlanningState,
    entry_id: &str,
) -> Result<UpdatePlan, UpdateError> {
    expect_id(entry_id, "entry_id", 3, 128)?;
    let entry = index
        .entries
        .iter()
        .find(|candidate| candidate.entry_id == entry_id)
        .ok_or_else(|| UpdateError::new("unknown update entry"))?;
    if state.channel != entry.channel {
        return Ok(refusal(
            &state.channel,
            "channel-switch-requires-confirmation",
            Some(entry),
        ));
    }
    if compare_versions(&state.app_version, &entry.app_version)? != std::cmp::Ordering::Equal
        || state.runtime_manifest_version != entry.runtime_manifest.version
        || state.catalog_version != entry.catalog.version
    {
        return Ok(refusal(
            &state.channel,
            "rollback-entry-mismatch",
            Some(entry),
        ));
    }
    if state.active_jobs || state.active_transfers {
        return Ok(plan_for_entry("wait-for-restart", "active-work", entry));
    }
    let rollback = &entry.rollback;
    if !rollback.compatible
        || !rollback.previous_runtime_required
        || !state.previous_runtime_available
    {
        return Ok(refusal(
            &state.channel,
            "rollback-incompatible",
            Some(entry),
        ));
    }
    if compare_versions(&state.app_version, &rollback.minimum_readable_app_version)?
        == std::cmp::Ordering::Less
        || compare_versions(
            &state.runtime_manifest_version,
            &rollback.minimum_readable_runtime_manifest_version,
        )? == std::cmp::Ordering::Less
        || state.db_schema_version < rollback.minimum_readable_schema_version
    {
        return Ok(refusal(
            &state.channel,
            "rollback-incompatible",
            Some(entry),
        ));
    }
    if rollback.snapshot_required
        && state.pre_migration_snapshot_schema != Some(entry.database.from_schema_version)
    {
        return Ok(refusal(
            &state.channel,
            "rollback-snapshot-required",
            Some(entry),
        ));
    }
    Ok(plan_for_entry("rollback", "rollback-compatible", entry))
}

struct UpdateInner {
    snapshot: Mutex<UpdateStatus>,
    cancel: AtomicBool,
    running: AtomicBool,
    generation: AtomicU64,
}

#[derive(Clone)]
pub(crate) struct UpdateManager {
    inner: Arc<UpdateInner>,
}

impl Default for UpdateManager {
    fn default() -> Self {
        let state = default_persisted_state();
        Self {
            inner: Arc::new(UpdateInner {
                snapshot: Mutex::new(status_from_state(&state)),
                cancel: AtomicBool::new(false),
                running: AtomicBool::new(false),
                generation: AtomicU64::new(0),
            }),
        }
    }
}

impl UpdateManager {
    pub(crate) fn status(&self, app: &AppHandle) -> UpdateStatus {
        if self.inner.running.load(Ordering::Acquire) {
            return lock(&self.inner.snapshot).clone();
        }
        let root = match storage_root(app) {
            Ok(root) => root,
            Err(error) => {
                let mut status = lock(&self.inner.snapshot).clone();
                status.error = Some(error);
                return status;
            }
        };
        match load_state(&root) {
            Ok(Some(state)) => {
                let status = status_from_state(&state);
                *lock(&self.inner.snapshot) = status.clone();
                status
            }
            Ok(None) => {
                let state = default_persisted_state();
                let status = status_from_state(&state);
                *lock(&self.inner.snapshot) = status.clone();
                status
            }
            Err(error) => {
                let mut status = lock(&self.inner.snapshot).clone();
                status.error = Some(error.to_string());
                status
            }
        }
    }

    /// Return the one catalog artifact that belongs to a completed staged
    /// release. The artifact and its signature are checked again at launch so
    /// a changed update directory cannot become API configuration by merely
    /// changing `state.json`. The embedded public key is written to the same
    /// Jinx-owned update directory and is never accepted from user input.
    pub(crate) fn catalog_runtime_config(
        &self,
        app: &AppHandle,
    ) -> Result<Option<CatalogRuntimeConfig>, String> {
        if self.inner.running.load(Ordering::Acquire) {
            return Ok(None);
        }
        let root = storage_root(app)?;
        ensure_directory(&root).map_err(string_error)?;
        let Some(state) = load_state(&root).map_err(string_error)? else {
            return load_bootstrap_catalog(&root).map_err(string_error);
        };
        if state.phase != "staged" && state.phase != "applied" {
            // Update checks persist an idle/available/up-to-date state before
            // the first runtime launch.  Those states do not own a catalog;
            // use the immutable first-run bootstrap until a verified update
            // set takes over.
            return load_bootstrap_catalog(&root).map_err(string_error);
        }
        let Some(entry_id) = state.entry_id.as_deref() else {
            return Ok(None);
        };
        let Some(catalog) = state
            .staged_artifacts
            .iter()
            .find(|artifact| artifact.kind == "catalog")
        else {
            return Ok(None);
        };
        let verified = load_verified_index(&root).map_err(string_error)?;
        let entry = find_entry(&verified.envelope.payload, Some(entry_id))?;
        verify_staged_set(&root, &state, entry).map_err(string_error)?;

        let catalog_path = Path::new(&catalog.path);
        let staged_root = root.join("staged");
        reject_directory(&staged_root).map_err(string_error)?;
        let canonical_staged_root = fs::canonicalize(&staged_root)
            .map_err(|_| "managed staged update directory is unavailable".to_owned())?;
        let canonical_catalog_path = fs::canonicalize(catalog_path)
            .map_err(|_| "staged model catalog is unavailable".to_owned())?;
        if !catalog_path.starts_with(&staged_root)
            || !canonical_catalog_path.starts_with(&canonical_staged_root)
        {
            return Err("staged model catalog is outside the managed update directory".to_owned());
        }
        let catalog_bytes =
            fs::read(catalog_path).map_err(|_| "could not read staged model catalog".to_owned())?;
        let allow_development = verified.allow_development;
        verify_signed_component(
            &catalog_bytes,
            "jinx.model-catalog",
            &entry.catalog.artifact_id,
            &entry.catalog.version,
            &entry.catalog.key_id,
            true,
            allow_development,
        )
        .map_err(string_error)?;

        let public_key = trusted_nested_key_bytes(&entry.catalog.key_id, true, allow_development)
            .map_err(string_error)?;
        let public_key_path = root.join("catalog-public-key.bin");
        write_atomic(&public_key_path, &public_key).map_err(string_error)?;
        verify_file(
            &public_key_path,
            public_key.len() as u64,
            &format!("{:x}", Sha256::digest(public_key)),
        )
        .map_err(string_error)?;
        let public_key_path = fs::canonicalize(&public_key_path)
            .map_err(|_| "managed catalog trust key is unavailable".to_owned())?;

        Ok(Some(CatalogRuntimeConfig {
            path: canonical_catalog_path,
            public_key_path,
            key_id: entry.catalog.key_id.clone(),
            allow_development: cfg!(debug_assertions)
                && entry.catalog.key_id != generated_trust::CATALOG_KEY_ID,
        }))
    }

    pub(crate) fn check(&self, app: &AppHandle) -> Result<UpdateStatus, String> {
        let root = storage_root(app)?;
        ensure_directory(&root).map_err(string_error)?;
        let allow_development = cfg!(debug_assertions);
        let verified = load_verified_source(&root, allow_development).map_err(string_error)?;
        let mut state = load_state(&root)
            .map_err(string_error)?
            .unwrap_or_else(default_persisted_state);
        if compare_versions(
            &state.current_app_version,
            &verified.envelope.payload.min_client_version,
        )
        .map_err(string_error)?
            == std::cmp::Ordering::Less
        {
            return Err("desktop client is older than the signed update index minimum".to_owned());
        }
        state.index_id = Some(verified.envelope.payload.index_id.clone());
        state.last_checked = Some(now_stamp());
        state.error = None;
        let request = UpdatePlanRequest::default();
        let planning = planning_state(&state, &request);
        let plan =
            plan_update(&verified.envelope.payload, &planning, &request).map_err(string_error)?;
        apply_plan_to_state(&mut state, &plan);
        state.phase = if plan.action == "refuse" && plan.reason == "no-newer-release" {
            "up-to-date".to_owned()
        } else {
            "available".to_owned()
        };
        persist_state(&root, &state).map_err(string_error)?;
        write_atomic(&root.join("verified-envelope.json"), &verified.raw_envelope)
            .map_err(string_error)?;
        let status = status_from_state(&state);
        *lock(&self.inner.snapshot) = status.clone();
        Ok(status)
    }

    pub(crate) fn plan(
        &self,
        app: &AppHandle,
        request: Option<UpdatePlanRequest>,
    ) -> Result<UpdatePlan, String> {
        let root = storage_root(app)?;
        ensure_directory(&root).map_err(string_error)?;
        let request = request.unwrap_or_default();
        let verified = load_verified_index(&root).map_err(string_error)?;
        let mut state = load_state(&root)
            .map_err(string_error)?
            .unwrap_or_else(default_persisted_state);
        validate_state(&state).map_err(string_error)?;
        if compare_versions(
            &state.current_app_version,
            &verified.envelope.payload.min_client_version,
        )
        .map_err(string_error)?
            == std::cmp::Ordering::Less
        {
            return Err("desktop client is older than the signed update index minimum".to_owned());
        }
        if let Some(value) = request.active_jobs {
            state.active_jobs = value;
        }
        if let Some(value) = request.active_transfers {
            state.active_transfers = value;
        }
        if let Some(value) = request.pre_migration_snapshot_schema {
            state.pre_migration_snapshot_schema = Some(value);
        }
        if let Some(value) = request.previous_runtime_available {
            state.previous_runtime_available = value;
        }
        let planning = planning_state(&state, &request);
        let plan =
            plan_update(&verified.envelope.payload, &planning, &request).map_err(string_error)?;
        apply_plan_to_state(&mut state, &plan);
        if plan.action == "download"
            || plan.action == "snapshot-required"
            || plan.action == "wait-for-restart"
        {
            state.phase = "available".to_owned();
        }
        persist_state(&root, &state).map_err(string_error)?;
        *lock(&self.inner.snapshot) = status_from_state(&state);
        Ok(plan)
    }

    pub(crate) fn set_channel(
        &self,
        app: &AppHandle,
        request: UpdateChannelRequest,
    ) -> Result<UpdateStatus, String> {
        if self.inner.running.load(Ordering::Acquire) {
            return Err(
                "wait for the current update transfer to finish before changing channels"
                    .to_owned(),
            );
        }
        if !CHANNELS.contains(&request.channel.as_str()) {
            return Err("release channel is unknown".to_owned());
        }
        if request.channel == "beta" && !request.confirm {
            return Err("beta requires explicit opt-in confirmation".to_owned());
        }
        let root = storage_root(app)?;
        let mut state = load_state(&root)
            .map_err(string_error)?
            .unwrap_or_else(default_persisted_state);
        if state.pending_apply || !state.staged_artifacts.is_empty() {
            return Err("finish or cancel the staged release before changing channels".to_owned());
        }
        state.channel = request.channel;
        state.beta_opt_in = state.channel == "beta";
        state.error = None;
        persist_state(&root, &state).map_err(string_error)?;
        let status = status_from_state(&state);
        *lock(&self.inner.snapshot) = status.clone();
        Ok(status)
    }

    pub(crate) fn set_activity(
        &self,
        app: &AppHandle,
        request: UpdateActivityRequest,
    ) -> Result<UpdateStatus, String> {
        let root = storage_root(app)?;
        let mut state = load_state(&root)
            .map_err(string_error)?
            .unwrap_or_else(default_persisted_state);
        state.active_jobs = request.active_jobs;
        state.active_transfers = request.active_transfers;
        persist_state(&root, &state).map_err(string_error)?;
        let status = status_from_state(&state);
        *lock(&self.inner.snapshot) = status.clone();
        Ok(status)
    }

    pub(crate) fn stage(
        &self,
        app: AppHandle,
        request: Option<UpdatePlanRequest>,
    ) -> Result<(), String> {
        if self.inner.running.swap(true, Ordering::AcqRel) {
            return Err("an update is already being staged".to_owned());
        }
        self.inner.cancel.store(false, Ordering::Release);
        let root = match storage_root(&app) {
            Ok(root) => root,
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                return Err(error);
            }
        };
        let verified = match load_verified_index(&root) {
            Ok(verified) => verified,
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                return Err(error.to_string());
            }
        };
        let request = request.unwrap_or_default();
        let mut state = match load_state(&root).map_err(string_error) {
            Ok(state) => state.unwrap_or_else(default_persisted_state),
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                return Err(error);
            }
        };
        let mut planning = planning_state(&state, &request);
        let mut plan = match plan_update(&verified.envelope.payload, &planning, &request)
            .map_err(string_error)
        {
            Ok(plan) => plan,
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                return Err(error);
            }
        };
        if plan.action == "snapshot-required" {
            let entry = match find_entry(&verified.envelope.payload, plan.entry_id.as_deref()) {
                Ok(entry) => entry,
                Err(error) => {
                    self.inner.running.store(false, Ordering::Release);
                    return Err(error);
                }
            };
            let snapshot = match create_snapshot(&root, &app, &state, entry).map_err(string_error) {
                Ok(snapshot) => snapshot,
                Err(error) => {
                    self.inner.running.store(false, Ordering::Release);
                    return Err(error);
                }
            };
            state.snapshot_path = Some(snapshot.to_string_lossy().into_owned());
            state.pre_migration_snapshot_schema = Some(entry.database.from_schema_version);
            if let Err(error) = persist_state(&root, &state).map_err(string_error) {
                self.inner.running.store(false, Ordering::Release);
                return Err(error);
            }
            planning = planning_state(&state, &request);
            plan = match plan_update(&verified.envelope.payload, &planning, &request)
                .map_err(string_error)
            {
                Ok(plan) => plan,
                Err(error) => {
                    self.inner.running.store(false, Ordering::Release);
                    return Err(error);
                }
            };
        }
        if plan.action != "download" {
            self.inner.running.store(false, Ordering::Release);
            return Err(format!("update cannot be staged: {}", plan.reason));
        }
        let entry = match find_entry(&verified.envelope.payload, plan.entry_id.as_deref()) {
            Ok(entry) => entry.clone(),
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                return Err(error);
            }
        };
        state.entry_id = Some(entry.entry_id.clone());
        state.app_version = Some(entry.app_version.clone());
        state.release_set_id = Some(entry.release_set_id.clone());
        state.total_bytes = match entry_total_bytes(&entry).map_err(string_error) {
            Ok(total_bytes) => total_bytes,
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                return Err(error);
            }
        };
        state.downloaded_bytes = 0;
        state.phase = "staging".to_owned();
        state.error = None;
        state.pending_apply = false;
        state.staged_artifacts.clear();
        if let Err(error) = persist_state(&root, &state).map_err(string_error) {
            self.inner.running.store(false, Ordering::Release);
            return Err(error);
        }
        *lock(&self.inner.snapshot) = status_from_state(&state);
        let generation = self.inner.generation.fetch_add(1, Ordering::AcqRel) + 1;
        let manager = self.clone();
        if thread::Builder::new()
            .name("jinx-update-stage".to_owned())
            .spawn(move || manager.run_stage(app, root, verified, entry, state, generation))
            .is_err()
        {
            self.inner.running.store(false, Ordering::Release);
            return Err("could not start update staging".to_owned());
        }
        Ok(())
    }

    pub(crate) fn cancel(&self) {
        self.inner.cancel.store(true, Ordering::Release);
    }

    pub(crate) fn apply_on_restart(&self, app: &AppHandle) -> Result<UpdateStatus, String> {
        if self.inner.running.load(Ordering::Acquire) {
            return Err("wait for the update staging transfer to finish".to_owned());
        }
        let root = storage_root(app)?;
        if root.join("pending-rollback.json").is_file() {
            return Err("a rollback is already pending at the restart boundary".to_owned());
        }
        let mut state = load_state(&root)
            .map_err(string_error)?
            .unwrap_or_else(default_persisted_state);
        if state.active_jobs || state.active_transfers {
            return Err("updates wait until active jobs and transfers are finished".to_owned());
        }
        if state.phase != "staged" || !state.entry_id.is_some() || state.staged_artifacts.len() != 3
        {
            return Err("a complete verified update set must be staged first".to_owned());
        }
        let entry_id = state.entry_id.clone().expect("checked above");
        let verified = load_verified_index(&root).map_err(string_error)?;
        let entry = find_entry(&verified.envelope.payload, Some(&entry_id))?;
        if entry.channel != state.channel || entry.channel == "beta" && !state.beta_opt_in {
            return Err(
                "the staged release channel no longer matches the selected channel".to_owned(),
            );
        }
        verify_staged_set(&root, &state, entry).map_err(string_error)?;
        if entry.database.target_schema_version != entry.database.from_schema_version
            && state.pre_migration_snapshot_schema != Some(state.db_schema_version)
        {
            let snapshot = create_snapshot(&root, app, &state, entry).map_err(string_error)?;
            state.snapshot_path = Some(snapshot.to_string_lossy().into_owned());
            state.pre_migration_snapshot_schema = Some(state.db_schema_version);
        }
        state.previous_runtime_available =
            retain_rollback_point(&root, app, &state).map_err(string_error)?;
        // From the restart boundary onward, the selected release is the
        // installed target. The retained rollback metadata still records the
        // previous versions used by a later rollback plan.
        state.current_app_version = entry.app_version.clone();
        state.current_runtime_manifest_version = entry.runtime_manifest.version.clone();
        state.current_catalog_version = entry.catalog.version.clone();
        state.db_schema_version = entry.database.target_schema_version;
        let staged_directory = Path::new(
            &state
                .staged_artifacts
                .first()
                .ok_or_else(|| "staged update artifacts are missing".to_owned())?
                .path,
        )
        .parent()
        .ok_or_else(|| "staged update directory is missing".to_owned())?
        .to_path_buf();
        let installer_path = state
            .staged_artifacts
            .iter()
            .find(|artifact| artifact.kind == "installer")
            .map(|artifact| artifact.path.clone())
            .ok_or_else(|| "staged installer is missing".to_owned())?;
        let marker = ApplyMarker {
            version: STATE_VERSION,
            operation: "apply".to_owned(),
            entry_id,
            release_set_id: state
                .release_set_id
                .clone()
                .ok_or_else(|| "release set is missing".to_owned())?,
            staged_directory: staged_directory.to_string_lossy().into_owned(),
            installer_path,
            snapshot_path: state.snapshot_path.clone(),
            created_at: now_stamp(),
        };
        write_json_atomic(&root.join("pending-apply.json"), &marker).map_err(string_error)?;
        state.pending_apply = true;
        state.phase = "restart-required".to_owned();
        persist_state(&root, &state).map_err(string_error)?;
        let status = status_from_state(&state);
        *lock(&self.inner.snapshot) = status.clone();
        Ok(status)
    }

    pub(crate) fn rollback(
        &self,
        app: &AppHandle,
        request: UpdateRollbackRequest,
    ) -> Result<UpdatePlan, String> {
        if self.inner.running.load(Ordering::Acquire) {
            return Err("wait for the update staging transfer to finish".to_owned());
        }
        let root = storage_root(app)?;
        if root.join("pending-apply.json").is_file() {
            return Err(
                "an application update is already pending at the restart boundary".to_owned(),
            );
        }
        let verified = load_verified_index(&root).map_err(string_error)?;
        let state = load_state(&root)
            .map_err(string_error)?
            .unwrap_or_else(default_persisted_state);
        let planning = PlanningState {
            channel: state.channel.clone(),
            beta_opt_in: state.beta_opt_in,
            app_version: state.current_app_version.clone(),
            runtime_manifest_version: state.current_runtime_manifest_version.clone(),
            catalog_version: state.current_catalog_version.clone(),
            db_schema_version: state.db_schema_version,
            active_jobs: state.active_jobs,
            active_transfers: state.active_transfers,
            pre_migration_snapshot_schema: state.pre_migration_snapshot_schema,
            previous_runtime_available: state.previous_runtime_available,
        };
        let plan = plan_rollback(&verified.envelope.payload, &planning, &request.entry_id)
            .map_err(string_error)?;
        if plan.action != "rollback" {
            return Ok(plan);
        }
        let marker_path = root.join("pending-rollback.json");
        let marker = ApplyMarker {
            version: STATE_VERSION,
            operation: "rollback".to_owned(),
            entry_id: request.entry_id,
            release_set_id: plan
                .release_set_id
                .clone()
                .ok_or_else(|| "rollback release set is missing".to_owned())?,
            staged_directory: root.join("rollback").to_string_lossy().into_owned(),
            installer_path: String::new(),
            snapshot_path: state.snapshot_path.clone(),
            created_at: now_stamp(),
        };
        write_json_atomic(&marker_path, &marker).map_err(string_error)?;
        let mut state = state;
        state.pending_apply = true;
        state.phase = "rollback-required".to_owned();
        persist_state(&root, &state).map_err(string_error)?;
        *lock(&self.inner.snapshot) = status_from_state(&state);
        Ok(plan)
    }

    /// Consume a restart marker before the managed runtime is started.
    ///
    /// A successful application marker launches the already hash-verified
    /// NSIS installer and asks the caller to exit the current process. A
    /// rollback marker restores the retained runtime directory and database
    /// snapshot atomically before normal startup continues.
    pub(crate) fn resume_pending_on_startup(&self, app: &AppHandle) -> Result<bool, String> {
        let root = storage_root(app)?;
        let mut state = load_state(&root)
            .map_err(string_error)?
            .unwrap_or_else(default_persisted_state);
        let apply_path = root.join("pending-apply.json");
        if apply_path.is_file() {
            let marker: ApplyMarker = read_json(&apply_path).map_err(string_error)?;
            if marker.operation != "apply"
                || !state.pending_apply
                || state.phase != "restart-required"
            {
                return Err("pending update marker is inconsistent with update state".to_owned());
            }
            let verified = load_verified_index(&root).map_err(string_error)?;
            let entry = find_entry(&verified.envelope.payload, Some(&marker.entry_id))?;
            verify_staged_set(&root, &state, entry).map_err(string_error)?;
            if marker.release_set_id != entry.release_set_id
                || marker.staged_directory
                    != Path::new(
                        &state
                            .staged_artifacts
                            .first()
                            .ok_or_else(|| "staged update artifacts are missing".to_owned())?
                            .path,
                    )
                    .parent()
                    .ok_or_else(|| "staged update directory is missing".to_owned())?
                    .to_string_lossy()
                    .to_string()
            {
                return Err(
                    "pending update marker does not match the verified release set".to_owned(),
                );
            }
            #[cfg(windows)]
            {
                let installer_path = Path::new(&marker.installer_path);
                if !installer_path.is_file() {
                    return Err("staged update installer is missing".to_owned());
                }
                let installer = state
                    .staged_artifacts
                    .iter()
                    .find(|artifact| artifact.kind == "installer")
                    .ok_or_else(|| "staged installer record is missing".to_owned())?;
                verify_file(installer_path, installer.size_bytes, &installer.sha256)
                    .map_err(string_error)?;
                prepare_runtime_for_update(&root, app).map_err(string_error)?;
                std::process::Command::new(installer_path)
                    .args(["/S", "/UPDATE"])
                    .spawn()
                    .map_err(|error| {
                        format!("could not launch verified Jinx installer: {error}")
                    })?;
                state.phase = "applied".to_owned();
                state.pending_apply = false;
                persist_state(&root, &state).map_err(string_error)?;
                remove_regular(&apply_path).map_err(string_error)?;
                *lock(&self.inner.snapshot) = status_from_state(&state);
                return Ok(true);
            }
            #[cfg(not(windows))]
            {
                let _ = marker;
                return Err("desktop updates are supported only on Windows".to_owned());
            }
        }

        let rollback_path = root.join("pending-rollback.json");
        if rollback_path.is_file() {
            let marker: ApplyMarker = read_json(&rollback_path).map_err(string_error)?;
            if marker.operation != "rollback"
                || !state.pending_apply
                || state.phase != "rollback-required"
            {
                return Err("pending rollback marker is inconsistent with update state".to_owned());
            }
            let verified = load_verified_index(&root).map_err(string_error)?;
            let entry = find_entry(&verified.envelope.payload, Some(&marker.entry_id))?;
            if marker.release_set_id != entry.release_set_id {
                return Err(
                    "pending rollback marker does not match the verified release set".to_owned(),
                );
            }
            let previous =
                restore_rollback_point(&root, app, &state, &marker).map_err(string_error)?;
            state.phase = "rolled-back".to_owned();
            state.pending_apply = false;
            state.previous_runtime_available = false;
            state.current_app_version = previous.app_version;
            state.current_runtime_manifest_version = previous.runtime_manifest_version;
            state.current_catalog_version = previous.catalog_version;
            state.db_schema_version = previous.db_schema_version;
            persist_state(&root, &state).map_err(string_error)?;
            remove_regular(&rollback_path).map_err(string_error)?;
            *lock(&self.inner.snapshot) = status_from_state(&state);
        }
        Ok(false)
    }

    fn run_stage(
        &self,
        app: AppHandle,
        root: PathBuf,
        verified: VerifiedUpdate,
        entry: UpdateEntry,
        mut state: PersistedState,
        generation: u64,
    ) {
        let result = self.run_stage_inner(&root, &verified, &entry, &mut state, generation);
        match result {
            Ok(()) => {
                self.merge_activity(&mut state);
                state.phase = "staged".to_owned();
                state.downloaded_bytes = state.total_bytes;
                state.error = None;
                state.pending_apply = false;
            }
            Err(error) if error.0 == "update staging cancelled" => {
                state.phase = "cancelled".to_owned();
                state.error = None;
            }
            Err(error) => {
                self.merge_activity(&mut state);
                state.phase = "error".to_owned();
                state.error = Some(error.to_string());
            }
        }
        let _ = persist_state(&root, &state);
        *lock(&self.inner.snapshot) = status_from_state(&state);
        self.inner.running.store(false, Ordering::Release);
        let _ = app;
    }

    fn run_stage_inner(
        &self,
        root: &Path,
        verified: &VerifiedUpdate,
        entry: &UpdateEntry,
        state: &mut PersistedState,
        generation: u64,
    ) -> Result<(), UpdateError> {
        let directory = root.join("staged").join(&entry.release_set_id);
        ensure_directory(&directory)?;
        let specs = artifact_specs(entry);
        for spec in specs {
            if self.cancelled(generation) {
                return Err(UpdateError::new("update staging cancelled"));
            }
            let staged = download_artifact(&directory, &spec, &self.inner.cancel)?;
            state
                .staged_artifacts
                .retain(|artifact| artifact.kind != spec.kind);
            state.staged_artifacts.push(staged);
            state.downloaded_bytes = state
                .staged_artifacts
                .iter()
                .map(|artifact| artifact.size_bytes)
                .sum();
            self.merge_activity(state);
            persist_state(root, state)?;
            *lock(&self.inner.snapshot) = status_from_state(state);
        }
        let runtime = state
            .staged_artifacts
            .iter()
            .find(|artifact| artifact.kind == "runtime-manifest")
            .ok_or_else(|| UpdateError::new("staged runtime manifest is missing"))?;
        let catalog = state
            .staged_artifacts
            .iter()
            .find(|artifact| artifact.kind == "catalog")
            .ok_or_else(|| UpdateError::new("staged model catalog is missing"))?;
        let runtime_bytes = fs::read(&runtime.path)
            .map_err(|_| UpdateError::new("could not read staged runtime manifest"))?;
        verify_signed_component(
            &runtime_bytes,
            "jinx.runtime-manifest",
            &entry.runtime_manifest.artifact_id,
            &entry.runtime_manifest.version,
            &entry.runtime_manifest.key_id,
            false,
            verified.allow_development,
        )?;
        let catalog_bytes = fs::read(&catalog.path)
            .map_err(|_| UpdateError::new("could not read staged model catalog"))?;
        verify_signed_component(
            &catalog_bytes,
            "jinx.model-catalog",
            &entry.catalog.artifact_id,
            &entry.catalog.version,
            &entry.catalog.key_id,
            true,
            verified.allow_development,
        )?;
        Ok(())
    }

    fn cancelled(&self, generation: u64) -> bool {
        self.inner.cancel.load(Ordering::Acquire)
            || self.inner.generation.load(Ordering::Acquire) != generation
    }

    fn merge_activity(&self, state: &mut PersistedState) {
        let snapshot = lock(&self.inner.snapshot);
        state.active_jobs = snapshot.active_jobs;
        state.active_transfers = snapshot.active_transfers;
    }
}

fn apply_plan_to_state(state: &mut PersistedState, plan: &UpdatePlan) {
    state.action = Some(plan.action.clone());
    state.entry_id = plan.entry_id.clone();
    state.app_version = plan.app_version.clone();
    state.release_set_id = plan.release_set_id.clone();
    state.mandatory = plan.mandatory;
    state.requires_restart = plan.requires_restart;
}

fn find_entry<'a>(
    index: &'a UpdateIndex,
    entry_id: Option<&str>,
) -> Result<&'a UpdateEntry, String> {
    let entry_id = entry_id.ok_or_else(|| "the update plan did not select a release".to_owned())?;
    index
        .entries
        .iter()
        .find(|entry| entry.entry_id == entry_id)
        .ok_or_else(|| "the selected update release is no longer present".to_owned())
}

struct ArtifactSpec {
    kind: String,
    url: String,
    filename: String,
    size_bytes: u64,
    sha256: String,
}

fn artifact_specs(entry: &UpdateEntry) -> [ArtifactSpec; 3] {
    [
        ArtifactSpec {
            kind: "installer".to_owned(),
            url: entry.installer.url.clone(),
            filename: entry.installer.installer_name.clone(),
            size_bytes: entry.installer.size_bytes,
            sha256: entry.installer.sha256.clone(),
        },
        ArtifactSpec {
            kind: "runtime-manifest".to_owned(),
            url: entry.runtime_manifest.url.clone(),
            filename: "runtime-manifest.json".to_owned(),
            size_bytes: entry.runtime_manifest.size_bytes,
            sha256: entry.runtime_manifest.sha256.clone(),
        },
        ArtifactSpec {
            kind: "catalog".to_owned(),
            url: entry.catalog.url.clone(),
            filename: "catalog.json".to_owned(),
            size_bytes: entry.catalog.size_bytes,
            sha256: entry.catalog.sha256.clone(),
        },
    ]
}

fn entry_total_bytes(entry: &UpdateEntry) -> Result<u64, UpdateError> {
    entry
        .installer
        .size_bytes
        .checked_add(entry.runtime_manifest.size_bytes)
        .and_then(|value| value.checked_add(entry.catalog.size_bytes))
        .ok_or_else(|| UpdateError::new("update artifact sizes overflow"))
}

fn storage_root(app: &AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_data_dir()
        .map(|path| path.join("updates"))
        .map_err(|error| format!("could not locate Jinx update data: {error}"))
}

fn catalog_bootstrap_pins() -> Result<Option<CatalogBootstrapPins>, UpdateError> {
    let values = [
        option_env!("JINX_MODEL_CATALOG_BOOTSTRAP_URL"),
        option_env!("JINX_MODEL_CATALOG_BOOTSTRAP_SHA256"),
        option_env!("JINX_MODEL_CATALOG_BOOTSTRAP_ID"),
        option_env!("JINX_MODEL_CATALOG_BOOTSTRAP_VERSION"),
        option_env!("JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID"),
    ];
    if values.iter().all(|value| value.is_none()) {
        return Ok(None);
    }
    CatalogBootstrapPins::from_values(values[0], values[1], values[2], values[3], values[4])
        .map(Some)
}

fn required_catalog_bootstrap_value(
    value: Option<&str>,
    name: &str,
) -> Result<String, UpdateError> {
    let value = value
        .filter(|value| !value.is_empty())
        .ok_or_else(|| UpdateError::new(format!("{name} is not configured; release is blocked")))?;
    if value.trim() != value || !value.is_ascii() {
        return Err(UpdateError::new(format!("{name} contains invalid text")));
    }
    let lower = value.to_ascii_lowercase();
    if lower.contains("development")
        || lower.contains("placeholder")
        || lower.contains("example.invalid")
        || lower.starts_with("dev-")
    {
        return Err(UpdateError::new(format!(
            "{name} contains development-only trust material"
        )));
    }
    Ok(value.to_owned())
}

fn load_bootstrap_catalog(root: &Path) -> Result<Option<CatalogRuntimeConfig>, UpdateError> {
    ensure_directory(root)?;
    let path = root.join(CATALOG_BOOTSTRAP_CACHE_NAME);
    let pins = catalog_bootstrap_pins()?;
    if path.exists() {
        let Some(pins) = pins.as_ref() else {
            if cfg!(debug_assertions) {
                return Ok(None);
            }
            return Err(UpdateError::new(
                "model-catalog bootstrap cache exists but its production pins are not configured",
            ));
        };
        let bytes = read_bootstrap_catalog(&path)?;
        verify_bootstrap_catalog(&bytes, pins)?;
        return write_bootstrap_catalog_key(root, &path, pins).map(Some);
    }

    let Some(pins) = pins else {
        if cfg!(debug_assertions) {
            return Ok(None);
        }
        return Err(UpdateError::new(
            "no production model-catalog bootstrap is configured",
        ));
    };
    let bytes = download_bootstrap_catalog(&pins.url)?;
    verify_bootstrap_catalog(&bytes, &pins)?;
    write_atomic(&path, &bytes)?;
    write_bootstrap_catalog_key(root, &path, &pins).map(Some)
}

fn read_bootstrap_catalog(path: &Path) -> Result<Vec<u8>, UpdateError> {
    reject_non_regular(path)?;
    if let Ok(metadata) = fs::metadata(path) {
        if metadata.len() > MAX_ENVELOPE_BYTES {
            return Err(UpdateError::new(
                "signed model-catalog bootstrap envelope is too large",
            ));
        }
    }
    let bytes = fs::read(path).map_err(|error| {
        UpdateError::new(format!(
            "could not read model-catalog bootstrap envelope: {error}"
        ))
    })?;
    if bytes.len() as u64 > MAX_ENVELOPE_BYTES {
        return Err(UpdateError::new(
            "signed model-catalog bootstrap envelope is too large",
        ));
    }
    Ok(bytes)
}

fn verify_bootstrap_catalog(bytes: &[u8], pins: &CatalogBootstrapPins) -> Result<(), UpdateError> {
    let digest = format!("{:x}", Sha256::digest(bytes));
    if digest != pins.envelope_sha256 {
        return Err(UpdateError::new(
            "model-catalog bootstrap envelope SHA-256 does not match its pinned digest",
        ));
    }
    verify_signed_component(
        bytes,
        "jinx.model-catalog",
        &pins.catalog_id,
        &pins.catalog_version,
        &pins.key_id,
        true,
        false,
    )
}

fn download_bootstrap_catalog(url: &Url) -> Result<Vec<u8>, UpdateError> {
    let mut response = secure_client()?
        .get(url.clone())
        .send()
        .map_err(|_| UpdateError::new("model-catalog bootstrap request failed"))?;
    if response.status() != StatusCode::OK || !is_secure_url(response.url()) {
        return Err(UpdateError::new(
            "model-catalog bootstrap response was unsafe or unexpected",
        ));
    }
    if response
        .content_length()
        .is_some_and(|length| length > MAX_ENVELOPE_BYTES)
    {
        return Err(UpdateError::new(
            "signed model-catalog bootstrap envelope is too large",
        ));
    }
    let mut bytes = Vec::new();
    response
        .read_to_end(&mut bytes)
        .map_err(|_| UpdateError::new("could not read signed model-catalog bootstrap envelope"))?;
    if bytes.len() as u64 > MAX_ENVELOPE_BYTES {
        return Err(UpdateError::new(
            "signed model-catalog bootstrap envelope is too large",
        ));
    }
    Ok(bytes)
}

fn write_bootstrap_catalog_key(
    root: &Path,
    catalog_path: &Path,
    pins: &CatalogBootstrapPins,
) -> Result<CatalogRuntimeConfig, UpdateError> {
    let public_key = trusted_nested_key_bytes(&pins.key_id, true, false)?;
    let public_key_path = root.join("catalog-public-key.bin");
    write_atomic(&public_key_path, &public_key)?;
    verify_file(
        &public_key_path,
        public_key.len() as u64,
        &format!("{:x}", Sha256::digest(public_key)),
    )?;
    let canonical_catalog_path = fs::canonicalize(catalog_path)
        .map_err(|_| UpdateError::new("managed model-catalog bootstrap cache is unavailable"))?;
    let canonical_key_path = fs::canonicalize(&public_key_path)
        .map_err(|_| UpdateError::new("managed model-catalog trust key is unavailable"))?;
    Ok(CatalogRuntimeConfig {
        path: canonical_catalog_path,
        public_key_path: canonical_key_path,
        key_id: pins.key_id.clone(),
        allow_development: false,
    })
}

fn state_path(root: &Path) -> PathBuf {
    root.join("state.json")
}

fn load_state(root: &Path) -> Result<Option<PersistedState>, UpdateError> {
    let path = state_path(root);
    reject_non_regular(&path)?;
    let raw = match fs::read(&path) {
        Ok(raw) => raw,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => {
            return Err(UpdateError::new(format!(
                "could not read update state: {error}"
            )))
        }
    };
    if raw.len() as u64 > MAX_STATE_BYTES {
        return Err(UpdateError::new("update state is too large"));
    }
    let state: PersistedState =
        serde_json::from_slice(&raw).map_err(|_| UpdateError::new("update state is invalid"))?;
    validate_state(&state)?;
    Ok(Some(state))
}

fn validate_state(state: &PersistedState) -> Result<(), UpdateError> {
    if state.version != STATE_VERSION
        || !CHANNELS.contains(&state.channel.as_str())
        || state.current_app_version.is_empty()
        || state.current_runtime_manifest_version.is_empty()
        || state.current_catalog_version.is_empty()
        || state.db_schema_version == 0
        || state.phase.is_empty()
    {
        return Err(UpdateError::new("update state is unsupported"));
    }
    expect_version(&state.current_app_version, "installed_state.app_version")?;
    expect_version(
        &state.current_runtime_manifest_version,
        "installed_state.runtime_manifest_version",
    )?;
    expect_version(
        &state.current_catalog_version,
        "installed_state.catalog_version",
    )?;
    if let Some(schema) = state.pre_migration_snapshot_schema {
        if schema == 0 {
            return Err(UpdateError::new("update snapshot schema is invalid"));
        }
    }
    Ok(())
}

fn load_verified_index(root: &Path) -> Result<VerifiedUpdate, UpdateError> {
    let path = root.join("verified-envelope.json");
    reject_non_regular(&path)?;
    let raw = fs::read(&path).map_err(|error| {
        UpdateError::new(format!("could not read verified update index: {error}"))
    })?;
    verify_update_envelope(&raw, cfg!(debug_assertions))
}

fn load_verified_source(
    root: &Path,
    allow_development: bool,
) -> Result<VerifiedUpdate, UpdateError> {
    if let Ok(url) = env::var("JINX_UPDATE_INDEX_URL") {
        let parsed =
            Url::parse(&url).map_err(|_| UpdateError::new("update index URL is malformed"))?;
        if !is_secure_url(&parsed) {
            return Err(UpdateError::new(
                "update index URL must be HTTPS without credentials or redirects",
            ));
        }
        let client = secure_client()?;
        let response = client
            .get(parsed)
            .send()
            .map_err(|_| UpdateError::new("update index request failed"))?;
        if !is_secure_url(response.url()) || response.status() != StatusCode::OK {
            return Err(UpdateError::new(
                "update index server returned an unsafe or unexpected response",
            ));
        }
        if response
            .content_length()
            .is_some_and(|length| length > MAX_ENVELOPE_BYTES)
        {
            return Err(UpdateError::new("signed update index is too large"));
        }
        let bytes = response
            .bytes()
            .map_err(|_| UpdateError::new("could not read the signed update index"))?;
        return verify_update_envelope(&bytes, allow_development);
    }
    let configured = env::var_os("JINX_UPDATE_ENVELOPE_PATH").map(PathBuf::from);
    let candidates = configured.into_iter().chain([
        root.join("verified-envelope.json"),
        root.join("envelope.json"),
    ]);
    for path in candidates {
        if path.is_file() {
            let raw = fs::read(&path).map_err(|error| {
                UpdateError::new(format!("could not read update index: {error}"))
            })?;
            return verify_update_envelope(&raw, allow_development);
        }
    }
    #[cfg(debug_assertions)]
    {
        let fixture = Path::new("update-manifests/development/envelope.json");
        if fixture.is_file() {
            let raw = fs::read(fixture).map_err(|error| {
                UpdateError::new(format!(
                    "could not read development update fixture: {error}"
                ))
            })?;
            return verify_update_envelope(&raw, true);
        }
    }
    Err(UpdateError::new(
        "no update index is configured; set JINX_UPDATE_INDEX_URL or provide an update envelope",
    ))
}

fn secure_client() -> Result<Client, UpdateError> {
    Client::builder()
        .connect_timeout(CONNECT_TIMEOUT)
        .timeout(REQUEST_TIMEOUT)
        .redirect(Policy::custom(|attempt| {
            if attempt.previous().len() >= 3 {
                attempt.stop()
            } else if is_secure_url(attempt.url()) {
                attempt.follow()
            } else {
                attempt.stop()
            }
        }))
        .build()
        .map_err(|_| UpdateError::new("could not initialize the secure update downloader"))
}

fn is_secure_url(url: &Url) -> bool {
    let Some(host) = url.host_str() else {
        return false;
    };
    let host = host.to_ascii_lowercase();
    url.scheme() == "https"
        && url.port().is_none()
        && !url.path().is_empty()
        && url.path() != "/"
        && url.username().is_empty()
        && url.password().is_none()
        && url.fragment().is_none()
        && host != "localhost"
        && host != "example.invalid"
        && !host.ends_with(".invalid")
}

fn download_artifact(
    directory: &Path,
    spec: &ArtifactSpec,
    cancel: &AtomicBool,
) -> Result<StagedArtifact, UpdateError> {
    expect_filename(&spec.filename, "update artifact filename")?;
    let final_path = directory.join(&spec.filename);
    let part_path = directory.join(format!("{}.part", &spec.filename));
    reject_non_regular(&final_path)?;
    reject_non_regular(&part_path)?;
    if verify_file(&final_path, spec.size_bytes, &spec.sha256).is_ok() {
        return Ok(StagedArtifact {
            kind: spec.kind.clone(),
            path: final_path.to_string_lossy().into_owned(),
            size_bytes: spec.size_bytes,
            sha256: spec.sha256.clone(),
        });
    }
    remove_regular(&final_path)?;
    remove_regular(&part_path)?;
    let url =
        Url::parse(&spec.url).map_err(|_| UpdateError::new("update artifact URL is malformed"))?;
    if !is_secure_url(&url) {
        return Err(UpdateError::new("update artifact URL must be HTTPS"));
    }
    let response = secure_client()?
        .get(url)
        .send()
        .map_err(|_| UpdateError::new("update artifact request failed"))?;
    if response.status() != StatusCode::OK || !is_secure_url(response.url()) {
        return Err(UpdateError::new(
            "update artifact response was unsafe or unexpected",
        ));
    }
    if response
        .content_length()
        .is_some_and(|length| length != spec.size_bytes)
    {
        return Err(UpdateError::new(
            "update artifact response length does not match its signed size",
        ));
    }
    let mut stream = response;
    let mut file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&part_path)
        .map_err(|error| {
            UpdateError::new(format!("could not create update staging file: {error}"))
        })?;
    let mut hasher = Sha256::new();
    let mut total = 0_u64;
    let mut buffer = vec![0_u8; COPY_BUFFER_SIZE];
    loop {
        if cancel.load(Ordering::Acquire) {
            let _ = file.sync_all();
            return Err(UpdateError::new("update staging cancelled"));
        }
        let read = stream
            .read(&mut buffer)
            .map_err(|_| UpdateError::new("update artifact stream failed"))?;
        if read == 0 {
            break;
        }
        total = total
            .checked_add(read as u64)
            .ok_or_else(|| UpdateError::new("update artifact size overflow"))?;
        if total > spec.size_bytes {
            return Err(UpdateError::new("update artifact exceeded its signed size"));
        }
        file.write_all(&buffer[..read])
            .map_err(|_| UpdateError::new("could not write update artifact"))?;
        hasher.update(&buffer[..read]);
    }
    file.sync_all()
        .map_err(|_| UpdateError::new("could not sync update artifact"))?;
    let digest = format!("{:x}", hasher.finalize());
    if total != spec.size_bytes || digest != spec.sha256 {
        return Err(UpdateError::new(format!(
            "update artifact {} failed exact hash verification",
            spec.kind
        )));
    }
    rename_atomically(&part_path, &final_path)?;
    Ok(StagedArtifact {
        kind: spec.kind.clone(),
        path: final_path.to_string_lossy().into_owned(),
        size_bytes: total,
        sha256: digest,
    })
}

fn verify_staged_set(
    root: &Path,
    state: &PersistedState,
    entry: &UpdateEntry,
) -> Result<(), UpdateError> {
    let specs = artifact_specs(entry);
    let staged_root = root.join("staged");
    if state.staged_artifacts.len() != specs.len() {
        return Err(UpdateError::new("staged update set is incomplete"));
    }
    for spec in &specs {
        let artifact = state
            .staged_artifacts
            .iter()
            .find(|item| item.kind == spec.kind)
            .ok_or_else(|| UpdateError::new(format!("staged {} is missing", spec.kind)))?;
        let path = Path::new(&artifact.path);
        if !path.starts_with(&staged_root) {
            return Err(UpdateError::new(
                "staged artifact path is outside the update directory",
            ));
        }
        verify_file(path, spec.size_bytes, &spec.sha256)?;
    }
    Ok(())
}

fn read_json<T: for<'de> Deserialize<'de>>(path: &Path) -> Result<T, UpdateError> {
    reject_non_regular(path)?;
    let raw = fs::read(path)
        .map_err(|error| UpdateError::new(format!("could not read update marker: {error}")))?;
    if raw.len() as u64 > MAX_STATE_BYTES {
        return Err(UpdateError::new("update marker is too large"));
    }
    serde_json::from_slice(&raw).map_err(|_| UpdateError::new("update marker is invalid"))
}

#[cfg(windows)]
fn prepare_runtime_for_update(root: &Path, app: &AppHandle) -> Result<(), UpdateError> {
    let app_data = app.path().app_data_dir().map_err(|error| {
        UpdateError::new(format!("could not locate Jinx runtime data: {error}"))
    })?;
    let runtime = app_data.join("runtime");
    let backup = root.join("rollback").join("runtime");
    if !runtime.exists() {
        return Ok(());
    }
    let rollback_directory = root.join("rollback");
    ensure_directory(&rollback_directory)?;
    reject_directory(&runtime)?;
    if backup.exists() {
        reject_directory(&backup)?;
        remove_directory(&backup)?;
    }
    fs::rename(&runtime, &backup).map_err(|error| {
        UpdateError::new(format!(
            "could not retain previous managed runtime: {error}"
        ))
    })?;
    Ok(())
}

fn restore_rollback_point(
    root: &Path,
    app: &AppHandle,
    state: &PersistedState,
    marker: &ApplyMarker,
) -> Result<RollbackMetadata, UpdateError> {
    let metadata: RollbackMetadata = read_json(&root.join("rollback").join("current.json"))?;
    if !metadata.available || metadata.version != STATE_VERSION {
        return Err(UpdateError::new(
            "the retained runtime is not available for rollback",
        ));
    }
    if metadata.release_set_id != marker.release_set_id {
        return Err(UpdateError::new(
            "rollback metadata does not match the verified release set",
        ));
    }
    let app_data = app.path().app_data_dir().map_err(|error| {
        UpdateError::new(format!("could not locate Jinx runtime data: {error}"))
    })?;
    let expected_runtime = app_data.join("runtime");
    let expected_backup = root.join("rollback").join("runtime");
    if Path::new(&metadata.runtime_path) != expected_runtime
        || Path::new(&metadata.backup_path) != expected_backup
        || marker.snapshot_path != state.snapshot_path
    {
        return Err(UpdateError::new(
            "rollback metadata points outside the managed update paths",
        ));
    }
    let backup_exists = fs::symlink_metadata(&expected_backup)
        .map(|metadata| metadata.is_dir() && !metadata.file_type().is_symlink())
        .unwrap_or(false);
    if !backup_exists {
        return Err(UpdateError::new("the retained managed runtime is missing"));
    }
    let snapshot_metadata = if let Some(snapshot) = marker.snapshot_path.as_deref() {
        let snapshot = Path::new(snapshot);
        let expected_root = root.join("snapshots");
        if !snapshot.starts_with(&expected_root) {
            return Err(UpdateError::new(
                "rollback snapshot path is outside the managed update directory",
            ));
        }
        let metadata: SnapshotMetadata = read_json(&snapshot.join("snapshot.json"))?;
        if metadata.release_set_id != marker.release_set_id
            || metadata.schema_version > state.db_schema_version
        {
            return Err(UpdateError::new(
                "rollback snapshot is not compatible with the retained release",
            ));
        }
        let database_source = snapshot.join("jinx.db");
        reject_non_regular(&database_source)?;
        if !database_source.is_file() {
            return Err(UpdateError::new("rollback snapshot database is missing"));
        }
        for suffix in ["-wal", "-shm"] {
            let source = snapshot.join(format!("jinx.db{suffix}"));
            if source.exists() {
                reject_non_regular(&source)?;
            }
        }
        let app_data = app
            .path()
            .app_data_dir()
            .map_err(|error| UpdateError::new(format!("could not locate Jinx data: {error}")))?;
        for name in ["onboarding.json", "authored-state.json"] {
            let source = snapshot.join(name);
            if source.exists() {
                reject_non_regular(&source)?;
            }
        }
        let database_target = database_path(app)?;
        let restore_backup = root
            .join("rollback")
            .join(format!("restore-files-{}", std::process::id()));
        ensure_directory(&restore_backup)?;
        let mut restore_files = Vec::new();
        restore_files.push(prepare_restore_file(
            &database_target,
            &restore_backup,
            "jinx.db",
        )?);
        for suffix in ["-wal", "-shm"] {
            let target = PathBuf::from(format!("{}{}", database_target.to_string_lossy(), suffix));
            restore_files.push(prepare_restore_file(
                &target,
                &restore_backup,
                &format!("jinx.db{suffix}"),
            )?);
        }
        for name in ["onboarding.json", "authored-state.json"] {
            restore_files.push(prepare_restore_file(
                &app_data.join(name),
                &restore_backup,
                name,
            )?);
        }
        Some((
            snapshot.to_path_buf(),
            app_data,
            database_target,
            restore_files,
            restore_backup,
        ))
    } else {
        None
    };
    let failed_runtime = root.join("rollback").join("failed-runtime");
    if expected_runtime.exists() {
        reject_directory(&expected_runtime)?;
        if failed_runtime.exists() {
            reject_directory(&failed_runtime)?;
            remove_directory(&failed_runtime)?;
        }
        fs::rename(&expected_runtime, &failed_runtime).map_err(|error| {
            UpdateError::new(format!("could not preserve failed runtime: {error}"))
        })?;
    }
    if let Err(error) = fs::rename(&expected_backup, &expected_runtime) {
        if failed_runtime.exists() {
            let _ = fs::rename(&failed_runtime, &expected_runtime);
        }
        return Err(UpdateError::new(format!(
            "could not restore previous runtime: {error}"
        )));
    }
    let restore_result =
        if let Some((snapshot, app_data, database_target, restore_files, restore_backup)) =
            snapshot_metadata
        {
            let database_source = snapshot.join("jinx.db");
            let result = (|| {
                apply_snapshot_file(&database_source, &database_target)?;
                for suffix in ["-wal", "-shm"] {
                    let source = snapshot.join(format!("jinx.db{suffix}"));
                    let destination =
                        PathBuf::from(format!("{}{}", database_target.to_string_lossy(), suffix));
                    apply_snapshot_file(&source, &destination)?;
                }
                for name in ["onboarding.json", "authored-state.json"] {
                    let source = snapshot.join(name);
                    apply_snapshot_file(&source, &app_data.join(name))?;
                }
                Ok::<(), UpdateError>(())
            })();
            if let Err(error) = result {
                let runtime_recovery =
                    restore_runtime_after_failed_rollback(&expected_runtime, &failed_runtime);
                let files_recovery = restore_files_from_backup(&restore_files);
                let _ = remove_directory(&restore_backup);
                if let Err(recovery_error) = runtime_recovery {
                    return Err(UpdateError::new(format!(
                        "{error}; runtime recovery failed: {recovery_error}"
                    )));
                }
                if let Err(recovery_error) = files_recovery {
                    return Err(UpdateError::new(format!(
                        "{error}; state recovery failed: {recovery_error}"
                    )));
                }
                return Err(error);
            }
            let _ = remove_directory(&restore_backup);
            Ok::<(), UpdateError>(())
        } else {
            Ok(())
        };
    restore_result?;
    if failed_runtime.exists() {
        let _ = remove_directory(&failed_runtime);
    }
    Ok(metadata)
}

fn restore_files_from_backup(files: &[RestoreFile]) -> Result<(), UpdateError> {
    for file in files {
        restore_file_from_backup(file)?;
    }
    Ok(())
}

fn restore_runtime_after_failed_rollback(
    expected_runtime: &Path,
    failed_runtime: &Path,
) -> Result<(), UpdateError> {
    let current_runtime = failed_runtime.with_file_name("restore-current-runtime");
    reject_directory(&current_runtime)?;
    if current_runtime.exists() {
        remove_directory(&current_runtime)?;
    }
    if expected_runtime.exists() {
        reject_directory(expected_runtime)?;
        fs::rename(expected_runtime, &current_runtime).map_err(|error| {
            UpdateError::new(format!(
                "could not preserve rollback runtime during recovery: {error}"
            ))
        })?;
    }
    if let Err(error) = fs::rename(failed_runtime, expected_runtime) {
        if current_runtime.exists() {
            let _ = fs::rename(&current_runtime, expected_runtime);
        }
        return Err(UpdateError::new(format!(
            "could not restore failed runtime during recovery: {error}"
        )));
    }
    if current_runtime.exists() {
        remove_directory(&current_runtime)?;
    }
    Ok(())
}

fn reject_directory(path: &Path) -> Result<(), UpdateError> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => Err(UpdateError::new(
            "update directory cannot be a symbolic link",
        )),
        Ok(metadata) if metadata.is_dir() => Ok(()),
        Ok(_) => Err(UpdateError::new("update runtime path must be a directory")),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(UpdateError::new(format!(
            "could not inspect update runtime path: {error}"
        ))),
    }
}

fn remove_directory(path: &Path) -> Result<(), UpdateError> {
    reject_directory(path)?;
    if path.exists() {
        fs::remove_dir_all(path).map_err(|error| {
            UpdateError::new(format!(
                "could not remove previous rollback runtime: {error}"
            ))
        })?;
    }
    Ok(())
}

fn create_snapshot(
    root: &Path,
    app: &AppHandle,
    state: &PersistedState,
    entry: &UpdateEntry,
) -> Result<PathBuf, UpdateError> {
    let snapshot = root
        .join("snapshots")
        .join(format!("{}-{}", unix_seconds(), entry.entry_id));
    ensure_directory(&snapshot)?;
    let db_path = database_path(app)?;
    let database_copy = snapshot.join("jinx.db");
    copy_file_atomic(&db_path, &database_copy)?;
    for suffix in ["-wal", "-shm"] {
        let source = PathBuf::from(format!("{}{}", db_path.to_string_lossy(), suffix));
        if source.is_file() {
            let destination =
                PathBuf::from(format!("{}{}", database_copy.to_string_lossy(), suffix));
            copy_file_atomic(&source, &destination)?;
        }
    }
    // Authored state is intentionally limited to application-owned metadata.
    // Model weights, runtime directories, and generated media are not copied.
    let app_data = app
        .path()
        .app_data_dir()
        .map_err(|error| UpdateError::new(format!("could not locate Jinx data: {error}")))?;
    for name in ["onboarding.json", "authored-state.json"] {
        let source = app_data.join(name);
        if source.is_file() {
            copy_file_atomic(&source, &snapshot.join(name))?;
        }
    }
    let metadata = SnapshotMetadata {
        version: STATE_VERSION,
        schema_version: state.db_schema_version,
        release_set_id: entry.release_set_id.clone(),
        created_at: now_stamp(),
    };
    write_json_atomic(&snapshot.join("snapshot.json"), &metadata)?;
    Ok(snapshot)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct SnapshotMetadata {
    version: u64,
    schema_version: u64,
    release_set_id: String,
    created_at: String,
}

struct RestoreFile {
    target: PathBuf,
    backup: PathBuf,
    existed: bool,
}

fn prepare_restore_file(
    target: &Path,
    backup_root: &Path,
    name: &str,
) -> Result<RestoreFile, UpdateError> {
    reject_non_regular(target)?;
    let existed = target.is_file();
    let backup = backup_root.join(name);
    if existed {
        copy_file_atomic(target, &backup)?;
    }
    Ok(RestoreFile {
        target: target.to_path_buf(),
        backup,
        existed,
    })
}

fn restore_file_from_backup(file: &RestoreFile) -> Result<(), UpdateError> {
    if file.existed {
        copy_file_atomic(&file.backup, &file.target)
    } else {
        remove_regular(&file.target)
    }
}

fn apply_snapshot_file(source: &Path, target: &Path) -> Result<(), UpdateError> {
    reject_non_regular(source)?;
    if source.is_file() {
        copy_file_atomic(source, target)
    } else {
        remove_regular(target)
    }
}

fn database_path(app: &AppHandle) -> Result<PathBuf, UpdateError> {
    if let Some(path) = env::var_os("JINX_DB_PATH").map(PathBuf::from) {
        if path.is_file() {
            reject_non_regular(&path)?;
            return Ok(path);
        }
        return Err(UpdateError::new(
            "configured Jinx SQLite path is not a regular file",
        ));
    }
    let app_data = app
        .path()
        .app_data_dir()
        .map_err(|error| UpdateError::new(format!("could not locate Jinx data: {error}")))?;
    [
        app_data.join("jinx.db"),
        app_data.join("jinx_api_data").join("jinx.db"),
        app_data.join("data").join("jinx.db"),
    ]
    .into_iter()
    .find(|path| path.is_file())
    .ok_or_else(|| {
        UpdateError::new("Jinx SQLite database was not found; migration snapshot cannot be created")
    })
}

fn retain_rollback_point(
    root: &Path,
    app: &AppHandle,
    state: &PersistedState,
) -> Result<bool, UpdateError> {
    let runtime_path = app
        .path()
        .app_data_dir()
        .map_err(|error| UpdateError::new(format!("could not locate Jinx runtime data: {error}")))?
        .join("runtime");
    let available = runtime_path.is_dir();
    let rollback_dir = root.join("rollback");
    ensure_directory(&rollback_dir)?;
    let metadata = RollbackMetadata {
        version: STATE_VERSION,
        release_set_id: state
            .release_set_id
            .clone()
            .ok_or_else(|| UpdateError::new("rollback release set is missing"))?,
        app_version: state.current_app_version.clone(),
        runtime_manifest_version: state.current_runtime_manifest_version.clone(),
        catalog_version: state.current_catalog_version.clone(),
        db_schema_version: state.db_schema_version,
        runtime_path: runtime_path.to_string_lossy().into_owned(),
        backup_path: rollback_dir.join("runtime").to_string_lossy().into_owned(),
        available,
        created_at: now_stamp(),
    };
    // There is one rollback point: replacing this record never creates a
    // chain of stale rollback targets.
    write_json_atomic(&rollback_dir.join("current.json"), &metadata)?;
    Ok(available)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct RollbackMetadata {
    version: u64,
    release_set_id: String,
    app_version: String,
    runtime_manifest_version: String,
    catalog_version: String,
    db_schema_version: u64,
    runtime_path: String,
    backup_path: String,
    available: bool,
    created_at: String,
}

fn status_from_state(state: &PersistedState) -> UpdateStatus {
    let production_trust_ready = generated_trust::PRODUCTION_TRUST_READY;
    UpdateStatus {
        phase: state.phase.clone(),
        channel: state.channel.clone(),
        beta_opt_in: state.beta_opt_in,
        current_app_version: state.current_app_version.clone(),
        current_runtime_manifest_version: state.current_runtime_manifest_version.clone(),
        current_catalog_version: state.current_catalog_version.clone(),
        db_schema_version: state.db_schema_version,
        index_id: state.index_id.clone(),
        last_checked: state.last_checked.clone(),
        entry_id: state.entry_id.clone(),
        app_version: state.app_version.clone(),
        release_set_id: state.release_set_id.clone(),
        action: state.action.clone(),
        mandatory: state.mandatory,
        requires_restart: state.requires_restart,
        total_bytes: state.total_bytes,
        downloaded_bytes: state.downloaded_bytes,
        active_jobs: state.active_jobs,
        active_transfers: state.active_transfers,
        pending_apply: state.pending_apply,
        can_rollback: state.previous_runtime_available,
        production_trust_ready,
        error: state.error.clone(),
    }
}

fn persist_state(root: &Path, state: &PersistedState) -> Result<(), UpdateError> {
    validate_state(state)?;
    write_json_atomic(&state_path(root), state)
}

fn write_json_atomic<T: Serialize>(path: &Path, value: &T) -> Result<(), UpdateError> {
    let bytes = serde_json::to_vec(value)
        .map_err(|_| UpdateError::new("could not serialize update state"))?;
    write_atomic(path, &bytes)
}

fn write_atomic(path: &Path, bytes: &[u8]) -> Result<(), UpdateError> {
    let parent = path
        .parent()
        .ok_or_else(|| UpdateError::new("update path has no parent"))?;
    ensure_directory(parent)?;
    let temporary = path.with_extension(format!("{}.tmp", std::process::id()));
    reject_non_regular(&temporary)?;
    remove_regular(&temporary)?;
    {
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&temporary)
            .map_err(|error| {
                UpdateError::new(format!("could not create update temporary file: {error}"))
            })?;
        file.write_all(bytes)
            .map_err(|_| UpdateError::new("could not write update temporary file"))?;
        file.sync_all()
            .map_err(|_| UpdateError::new("could not sync update temporary file"))?;
    }
    rename_atomically(&temporary, path)
}

fn copy_file_atomic(source: &Path, destination: &Path) -> Result<(), UpdateError> {
    reject_non_regular(source)?;
    let mut input = File::open(source)
        .map_err(|error| UpdateError::new(format!("could not read snapshot source: {error}")))?;
    let parent = destination
        .parent()
        .ok_or_else(|| UpdateError::new("snapshot destination has no parent"))?;
    ensure_directory(parent)?;
    let temporary = destination.with_extension(format!("{}.tmp", std::process::id()));
    remove_regular(&temporary)?;
    let mut output = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&temporary)
        .map_err(|error| UpdateError::new(format!("could not create snapshot file: {error}")))?;
    let mut buffer = vec![0_u8; COPY_BUFFER_SIZE];
    loop {
        let read = input
            .read(&mut buffer)
            .map_err(|_| UpdateError::new("could not read snapshot source"))?;
        if read == 0 {
            break;
        }
        output
            .write_all(&buffer[..read])
            .map_err(|_| UpdateError::new("could not write snapshot file"))?;
    }
    output
        .sync_all()
        .map_err(|_| UpdateError::new("could not sync snapshot file"))?;
    rename_atomically(&temporary, destination)
}

fn verify_file(path: &Path, size: u64, expected: &str) -> Result<(), UpdateError> {
    reject_non_regular(path)?;
    let metadata = fs::metadata(path)
        .map_err(|_| UpdateError::new("staged update artifact is unavailable"))?;
    if metadata.len() != size {
        return Err(UpdateError::new("staged update artifact size mismatch"));
    }
    let mut file =
        File::open(path).map_err(|_| UpdateError::new("staged update artifact cannot be read"))?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0_u8; COPY_BUFFER_SIZE];
    loop {
        let read = file
            .read(&mut buffer)
            .map_err(|_| UpdateError::new("staged update artifact hash read failed"))?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    if format!("{:x}", hasher.finalize()) != expected {
        return Err(UpdateError::new("staged update artifact hash mismatch"));
    }
    Ok(())
}

fn ensure_directory(path: &Path) -> Result<(), UpdateError> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => Err(UpdateError::new(
            "update directory cannot be a symbolic link",
        )),
        Ok(metadata) if metadata.is_dir() => Ok(()),
        Ok(_) => Err(UpdateError::new("update path must be a directory")),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            fs::create_dir_all(path).map_err(|error| {
                UpdateError::new(format!("could not create update directory: {error}"))
            })?;
            match fs::symlink_metadata(path) {
                Ok(metadata) if metadata.file_type().is_symlink() => Err(UpdateError::new(
                    "update directory cannot be a symbolic link",
                )),
                Ok(metadata) if metadata.is_dir() => Ok(()),
                _ => Err(UpdateError::new("update path must be a directory")),
            }
        }
        Err(error) => Err(UpdateError::new(format!(
            "could not inspect update directory: {error}"
        ))),
    }
}

fn reject_non_regular(path: &Path) -> Result<(), UpdateError> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            Err(UpdateError::new("update path cannot be a symbolic link"))
        }
        Ok(metadata) if metadata.is_file() => Ok(()),
        Ok(_) => Err(UpdateError::new("update path must be a regular file")),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(UpdateError::new(format!(
            "could not inspect update path: {error}"
        ))),
    }
}

fn remove_regular(path: &Path) -> Result<(), UpdateError> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            Err(UpdateError::new("update path cannot be a symbolic link"))
        }
        Ok(metadata) if metadata.is_file() => fs::remove_file(path).map_err(|error| {
            UpdateError::new(format!("could not remove stale update file: {error}"))
        }),
        Ok(_) => Err(UpdateError::new("update path must be a regular file")),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(UpdateError::new(format!(
            "could not inspect update path: {error}"
        ))),
    }
}

fn rename_atomically(from: &Path, to: &Path) -> Result<(), UpdateError> {
    reject_non_regular(from)?;
    reject_non_regular(to)?;
    #[cfg(not(windows))]
    {
        fs::rename(from, to)
            .map_err(|error| UpdateError::new(format!("could not promote update file: {error}")))
    }
    #[cfg(windows)]
    {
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
            return Err(UpdateError::new(format!(
                "could not promote update file: {}",
                std::io::Error::last_os_error()
            )));
        }
        Ok(())
    }
}

fn now_stamp() -> String {
    unix_seconds().to_string()
}

fn unix_seconds() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

fn string_error(error: UpdateError) -> String {
    error.to_string()
}

fn lock<'a, T>(mutex: &'a Mutex<T>) -> MutexGuard<'a, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(debug_assertions)]
    fn development_index() -> VerifiedUpdate {
        let raw = include_bytes!("../../update-manifests/development/envelope.json");
        verify_update_envelope(raw, true).expect("development fixture should verify in debug tests")
    }

    fn planning_state() -> PlanningState {
        PlanningState {
            channel: "stable".to_owned(),
            beta_opt_in: false,
            app_version: "0.1.0".to_owned(),
            runtime_manifest_version: "2026.08.0".to_owned(),
            catalog_version: "2026.08.0".to_owned(),
            db_schema_version: 2,
            active_jobs: false,
            active_transfers: false,
            pre_migration_snapshot_schema: None,
            previous_runtime_available: false,
        }
    }

    #[cfg(debug_assertions)]
    #[test]
    fn development_fixture_verifies_and_production_trust_is_explicitly_blocked() {
        let verified = development_index();
        assert_eq!(
            verified.envelope.payload.index_id,
            "jinx-update-index-development"
        );
        assert_eq!(verified.envelope.payload.entries.len(), 2);
        assert_eq!(
            format!("{:x}", Sha256::digest(&verified.canonical_payload)),
            "4b6f72f755fa1dcb0c7baa45ac3088ad7f837f89f0fd46af7b6a80a366a521cf"
        );
        assert!(!generated_trust::PRODUCTION_TRUST_READY);
        assert!(!status_from_state(&default_persisted_state()).production_trust_ready);
    }

    #[test]
    fn strict_parser_rejects_duplicate_keys_and_floats() {
        assert!(parse_strict_json(br#"{"a":1,"a":2}"#).is_err());
        assert!(parse_strict_json(br#"{"a":1.5}"#).is_err());
    }

    #[test]
    fn strict_contract_matches_manifest_identifier_and_timestamp_rules() {
        assert!(expect_id("Release-2026", "id", 3, 128).is_err());
        assert!(expect_id("release:2026", "id", 3, 128).is_err());
        assert!(expect_key_id("Release-2026", "key").is_ok());
        assert!(expect_utc_timestamp("2026-02-29T00:00:00Z", "timestamp").is_err());
        assert!(expect_utc_timestamp("2024-02-29T00:00:00Z", "timestamp").is_ok());
    }

    #[test]
    fn catalog_bootstrap_pins_require_complete_production_identity() {
        let error = CatalogBootstrapPins::from_values(
            None,
            Some(&"a".repeat(64)),
            Some("jinx-catalog-2026"),
            Some("2026.8.0"),
            Some("catalog-2026"),
        )
        .expect_err("a missing URL must block catalog bootstrap");
        assert!(error.to_string().contains(CATALOG_BOOTSTRAP_URL_ENV));

        let error = CatalogBootstrapPins::from_values(
            Some("https://downloads.example.com/catalog/envelope.json"),
            Some(&"a".repeat(64)),
            Some("jinx-catalog-2026"),
            Some("2026.8.0"),
            Some("dev-catalog-2026"),
        )
        .expect_err("development key IDs must block catalog bootstrap");
        assert!(error.to_string().contains("development-only"));
    }

    #[test]
    fn catalog_bootstrap_pins_reject_bad_hash_and_version() {
        let error = CatalogBootstrapPins::from_values(
            Some("https://downloads.example.com/catalog/envelope.json"),
            Some(&"A".repeat(64)),
            Some("jinx-catalog-2026"),
            Some("2026.8.0"),
            Some("catalog-2026"),
        )
        .expect_err("uppercase digest must block catalog bootstrap");
        assert!(error.to_string().contains("SHA-256"));

        let error = CatalogBootstrapPins::from_values(
            Some("https://downloads.example.com/catalog/envelope.json"),
            Some(&"a".repeat(64)),
            Some("jinx-catalog-2026"),
            Some("not-a-version"),
            Some("catalog-2026"),
        )
        .expect_err("malformed versions must block catalog bootstrap");
        assert!(error.to_string().to_ascii_lowercase().contains("version"));
    }

    #[test]
    fn database_schema_version_comes_from_the_api_migration_table() {
        assert_eq!(authoritative_database_schema_version(), Some(18));
        assert_eq!(current_database_schema_version(), 18);
    }

    #[cfg(debug_assertions)]
    #[test]
    fn planner_matches_python_contract_for_snapshot_and_active_work() {
        let verified = development_index();
        let state = planning_state();
        let ready = plan_update(
            &verified.envelope.payload,
            &state,
            &UpdatePlanRequest::default(),
        )
        .expect("planner should return a decision");
        assert_eq!(ready.action, "snapshot-required");
        let active = PlanningState {
            active_jobs: true,
            ..state
        };
        let waiting = plan_update(
            &verified.envelope.payload,
            &active,
            &UpdatePlanRequest::default(),
        )
        .expect("planner should return a decision");
        assert_eq!(waiting.action, "wait-for-restart");
        assert_eq!(waiting.reason, "active-work");
        let downloaded = plan_update(
            &verified.envelope.payload,
            &PlanningState {
                pre_migration_snapshot_schema: Some(2),
                ..planning_state()
            },
            &UpdatePlanRequest::default(),
        )
        .expect("planner should return a decision");
        assert_eq!(downloaded.action, "download");
        assert_eq!(downloaded.entry_id.as_deref(), Some("stable-0.1.1"));
    }

    #[cfg(debug_assertions)]
    #[test]
    fn planner_requires_beta_opt_in_and_channel_confirmation() {
        let verified = development_index();
        let state = planning_state();
        let beta = UpdatePlanRequest {
            requested_channel: Some("beta".to_owned()),
            ..UpdatePlanRequest::default()
        };
        let refused = plan_update(&verified.envelope.payload, &state, &beta)
            .expect("planner should return a decision");
        assert_eq!(refused.reason, "channel-switch-requires-confirmation");
        let confirmed = UpdatePlanRequest {
            channel_change_confirmed: true,
            ..beta
        };
        let refused_without_opt_in = plan_update(&verified.envelope.payload, &state, &confirmed)
            .expect("planner should return a decision");
        assert_eq!(refused_without_opt_in.reason, "beta-opt-in-required");
    }

    #[test]
    fn version_comparison_handles_prereleases_like_python_planner() {
        assert_eq!(
            compare_versions("0.2.0-beta.1", "0.2.0").expect("valid version"),
            std::cmp::Ordering::Less
        );
        assert_eq!(
            compare_versions("0.2.0", "0.2.0+build.1").expect("valid version"),
            std::cmp::Ordering::Equal
        );
        assert_eq!(
            compare_versions("0.2.0-beta.10", "0.2.0-beta.2").expect("valid version"),
            std::cmp::Ordering::Greater
        );
    }
}
