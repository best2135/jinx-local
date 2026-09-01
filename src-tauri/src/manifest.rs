//! Strict verification for signed desktop runtime manifests.
//!
//! This module deliberately keeps the trust boundary smaller than the
//! downloader. It parses the envelope without accepting duplicate JSON keys,
//! canonicalizes the original payload bytes, verifies the digest and Ed25519
//! signature against an embedded key map, and only then exposes typed artifact
//! records to the staging code. No caller can provide a public key.

use std::{
    collections::{BTreeMap, BTreeSet},
    fmt,
};

use base64::{engine::general_purpose, Engine as _};
use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use serde::{de, Deserialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use url::Url;

pub(crate) const SCHEMA_NAME: &str = "jinx.runtime-manifest";
pub(crate) const SCHEMA_VERSION: u64 = 1;
pub(crate) const ENVELOPE_VERSION: u64 = 1;
pub(crate) const SIGNATURE_ALGORITHM: &str = "Ed25519";
pub(crate) const COMPONENTS: [&str; 4] = ["backend", "comfyui", "ollama", "webview2"];
pub(crate) const CAPABILITIES: [&str; 3] = ["chat", "image", "video"];
const CHANNELS: [&str; 2] = ["stable", "beta"];
const CAPABILITY_STATUSES: [&str; 3] = ["supported", "limited", "unavailable"];
const AUDIT_STATUSES: [&str; 2] = ["audited", "example-only"];
const COMPONENT_STRATEGIES: [(&str, &str); 4] = [
    ("backend", "jinx-bundle"),
    ("ollama", "official-standalone"),
    ("comfyui", "separate-process"),
    ("webview2", generated_trust::WEBVIEW2_MANIFEST_STRATEGY),
];
const MAX_ARTIFACT_SIZE: u64 = i64::MAX as u64;

// build.rs validates the protected release key and key ID, then emits this
// module under OUT_DIR. Keeping the generated module private prevents a
// manifest envelope from supplying its own trust anchor.
mod generated_trust {
    include!(concat!(env!("OUT_DIR"), "/jinx_trust_keys.rs"));
}

/// The release key map is intentionally compiled into the desktop binary.
/// The private half is never stored in this repository. Release engineering
/// rotates this bounded map by changing the protected key ID and public key
/// inputs in one signed build.
const TRUSTED_RELEASE_KEYS: &[(&str, [u8; 32])] = &[(
    generated_trust::RUNTIME_KEY_ID,
    generated_trust::RUNTIME_PUBLIC_KEY,
)];

#[cfg(debug_assertions)]
const DEVELOPMENT_PUBLIC_KEY: [u8; 32] = [
    0x12, 0x96, 0x11, 0x2f, 0xbc, 0xc6, 0xb8, 0xd1, 0x2f, 0x24, 0x7b, 0x41, 0x31, 0x4e, 0x7b, 0xc7,
    0x48, 0x91, 0x2b, 0xec, 0x1d, 0x73, 0x8f, 0x51, 0xd6, 0xef, 0x28, 0x9a, 0xfa, 0x6b, 0x70, 0xe1,
];

#[derive(Debug, Clone)]
pub(crate) struct ManifestError(pub(crate) String);

impl ManifestError {
    pub(crate) fn new(message: impl Into<String>) -> Self {
        Self(message.into())
    }
}

impl fmt::Display for ManifestError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.0)
    }
}

impl std::error::Error for ManifestError {}

/// JSON values retained from the strict parser so canonicalization reflects
/// the signed payload, not a reserialized typed struct.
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
    fn into_serde_value(self) -> Value {
        match self {
            Self::Null => Value::Null,
            Self::Bool(value) => Value::Bool(value),
            Self::Signed(value) => Value::Number(value.into()),
            Self::Unsigned(value) => Value::Number(value.into()),
            Self::String(value) => Value::String(value),
            Self::Array(values) => {
                Value::Array(values.into_iter().map(Self::into_serde_value).collect())
            }
            Self::Object(values) => Value::Object(
                values
                    .into_iter()
                    .map(|(key, value)| (key, value.into_serde_value()))
                    .collect(),
            ),
        }
    }

    fn object(&self, path: &str) -> Result<&BTreeMap<String, StrictJson>, ManifestError> {
        match self {
            Self::Object(value) => Ok(value),
            _ => Err(ManifestError::new(format!("{path} must be an object"))),
        }
    }
}

impl<'de> Deserialize<'de> for StrictJson {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: de::Deserializer<'de>,
    {
        struct StrictVisitor;

        impl<'de> de::Visitor<'de> for StrictVisitor {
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

        deserializer.deserialize_any(StrictVisitor)
    }
}

fn parse_strict_json(raw: &[u8]) -> Result<StrictJson, ManifestError> {
    let mut deserializer = serde_json::Deserializer::from_slice(raw);
    let value = StrictJson::deserialize(&mut deserializer)
        .map_err(|error| ManifestError::new(format!("invalid JSON: {error}")))?;
    deserializer
        .end()
        .map_err(|error| ManifestError::new(format!("invalid JSON trailing data: {error}")))?;
    Ok(value)
}

fn write_canonical(value: &StrictJson, output: &mut Vec<u8>) -> Result<(), ManifestError> {
    match value {
        StrictJson::Null => output.extend_from_slice(b"null"),
        StrictJson::Bool(value) => {
            output.extend_from_slice(if *value { b"true" } else { b"false" })
        }
        StrictJson::Signed(value) => output.extend_from_slice(value.to_string().as_bytes()),
        StrictJson::Unsigned(value) => output.extend_from_slice(value.to_string().as_bytes()),
        StrictJson::String(value) => {
            let encoded = serde_json::to_string(value).map_err(|error| {
                ManifestError::new(format!("cannot canonicalize string: {error}"))
            })?;
            output.extend_from_slice(encoded.as_bytes());
        }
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
                let encoded = serde_json::to_string(key).map_err(|error| {
                    ManifestError::new(format!("cannot canonicalize key: {error}"))
                })?;
                output.extend_from_slice(encoded.as_bytes());
                output.push(b':');
                write_canonical(value, output)?;
            }
            output.push(b'}');
        }
    }
    Ok(())
}

pub(crate) fn canonical_json(value: &StrictJson) -> Result<Vec<u8>, ManifestError> {
    let mut output = Vec::new();
    write_canonical(value, &mut output)?;
    Ok(output)
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Envelope {
    pub(crate) algorithm: String,
    pub(crate) envelope_version: u64,
    pub(crate) key_id: String,
    pub(crate) payload: Manifest,
    pub(crate) payload_sha256: String,
    pub(crate) signature: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Manifest {
    pub(crate) artifacts: Vec<Artifact>,
    pub(crate) bundled_models: Vec<Value>,
    pub(crate) compatibility: Compatibility,
    pub(crate) components: Components,
    pub(crate) manifest_id: String,
    pub(crate) release: Release,
    pub(crate) rollback: Rollback,
    pub(crate) schema: String,
    pub(crate) schema_version: u64,
    pub(crate) target: Target,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Release {
    pub(crate) app_version: String,
    pub(crate) channel: String,
    pub(crate) issued_at: String,
    pub(crate) runtime_version: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Target {
    pub(crate) arch: String,
    pub(crate) gpu: GpuTarget,
    pub(crate) min_windows_build: String,
    pub(crate) os: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct GpuTarget {
    pub(crate) min_driver: String,
    pub(crate) vendor: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Compatibility {
    pub(crate) api_version: String,
    pub(crate) capabilities: CapabilitySet,
    pub(crate) client_max_version: String,
    pub(crate) client_min_version: String,
    pub(crate) manifest_version: String,
    pub(crate) required_capabilities: Vec<String>,
    pub(crate) required_components: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct CapabilitySet {
    pub(crate) chat: Capability,
    pub(crate) image: Capability,
    pub(crate) video: Capability,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Capability {
    pub(crate) requires: Vec<String>,
    pub(crate) status: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Components {
    pub(crate) backend: Component,
    pub(crate) comfyui: Component,
    pub(crate) ollama: Component,
    pub(crate) webview2: Component,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Component {
    pub(crate) artifact_ids: Vec<String>,
    pub(crate) strategy: String,
    pub(crate) version: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Artifact {
    pub(crate) component: String,
    pub(crate) download_name: String,
    pub(crate) id: String,
    pub(crate) license: License,
    pub(crate) provenance: Provenance,
    pub(crate) sha256: String,
    pub(crate) size_bytes: u64,
    pub(crate) url: String,
    pub(crate) version: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct License {
    pub(crate) notice_url: String,
    pub(crate) spdx_id: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Provenance {
    pub(crate) audit_status: String,
    pub(crate) notices_url: String,
    pub(crate) sbom_url: String,
    pub(crate) source_revision: String,
    pub(crate) source_url: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Rollback {
    pub(crate) database_snapshot_required: bool,
    pub(crate) migration_compatibility: String,
    pub(crate) minimum_previous_manifest_version: String,
    pub(crate) preserve_user_data: bool,
    pub(crate) retain_previous_runtime: bool,
}

#[derive(Debug, Clone)]
pub(crate) struct CompatibilityTarget {
    pub(crate) os: String,
    pub(crate) arch: String,
    pub(crate) windows_build: u64,
    pub(crate) client_version: String,
    pub(crate) api_version: String,
    pub(crate) gpu_vendor: Option<String>,
    pub(crate) gpu_driver_version: Option<String>,
    pub(crate) capabilities: BTreeSet<String>,
}

#[derive(Debug, Clone)]
pub(crate) struct VerifiedEnvelope {
    pub(crate) envelope: Envelope,
    pub(crate) canonical_payload: Vec<u8>,
    pub(crate) raw_envelope: Vec<u8>,
}

fn expect_ascii_string(value: &str, path: &str) -> Result<(), ManifestError> {
    if value.is_empty() {
        return Err(ManifestError::new(format!(
            "{path} must be a non-empty string"
        )));
    }
    if !value.is_ascii() {
        return Err(ManifestError::new(format!(
            "{path} must contain ASCII text"
        )));
    }
    Ok(())
}

fn expect_id(
    value: &str,
    path: &str,
    first_lowercase: bool,
    min: usize,
    max: usize,
) -> Result<(), ManifestError> {
    expect_ascii_string(value, path)?;
    if value.len() < min || value.len() > max {
        return Err(ManifestError::new(format!("{path} has an invalid value")));
    }
    let mut chars = value.chars();
    let Some(first) = chars.next() else {
        return Err(ManifestError::new(format!("{path} has an invalid value")));
    };
    let first_valid = if first_lowercase {
        first.is_ascii_lowercase() || first.is_ascii_digit()
    } else {
        first.is_ascii_alphanumeric()
    };
    if !first_valid
        || !chars.all(|character| {
            character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-')
        })
    {
        return Err(ManifestError::new(format!("{path} has an invalid value")));
    }
    Ok(())
}

fn expect_version(value: &str, path: &str) -> Result<(), ManifestError> {
    expect_ascii_string(value, path)?;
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
        return Err(ManifestError::new(format!("{path} has an invalid value")));
    }
    let suffix = &value[boundary..];
    if suffix.is_empty() {
        return Ok(());
    }
    let valid_suffix = |part: &str| {
        !part.is_empty()
            && part.chars().all(|character| {
                character.is_ascii_alphanumeric() || matches!(character, '.' | '-')
            })
    };
    if suffix.starts_with('-') {
        let suffix_body = &suffix[1..];
        let mut pieces = suffix_body.split('+');
        if !valid_suffix(pieces.next().unwrap_or("")) {
            return Err(ManifestError::new(format!("{path} has an invalid value")));
        }
        if let Some(build) = pieces.next() {
            if !valid_suffix(build) || pieces.next().is_some() {
                return Err(ManifestError::new(format!("{path} has an invalid value")));
            }
        }
        return Ok(());
    }
    if suffix.starts_with('+') && valid_suffix(&suffix[1..]) {
        return Ok(());
    }
    Err(ManifestError::new(format!("{path} has an invalid value")))
}

fn version_parts(value: &str) -> Result<([u64; 4], String), ManifestError> {
    expect_version(value, "version")?;
    let boundary = value
        .find(|character| matches!(character, '-' | '+'))
        .unwrap_or(value.len());
    let numbers: Vec<u64> = value[..boundary]
        .split('.')
        .map(|part| {
            part.parse::<u64>()
                .map_err(|_| ManifestError::new("version number is too large"))
        })
        .collect::<Result<_, _>>()?;
    let mut normalized = [0_u64; 4];
    for (index, number) in numbers.into_iter().enumerate() {
        normalized[index] = number;
    }
    let suffix = if boundary < value.len() {
        value[boundary + 1..].to_owned()
    } else {
        String::new()
    };
    Ok((normalized, suffix))
}

fn compare_versions(left: &str, right: &str) -> Result<std::cmp::Ordering, ManifestError> {
    let (left_numbers, left_suffix) = version_parts(left)?;
    let (right_numbers, right_suffix) = version_parts(right)?;
    match left_numbers.cmp(&right_numbers) {
        std::cmp::Ordering::Equal => match (left_suffix.is_empty(), right_suffix.is_empty()) {
            (true, true) => Ok(std::cmp::Ordering::Equal),
            (true, false) => Ok(std::cmp::Ordering::Greater),
            (false, true) => Ok(std::cmp::Ordering::Less),
            (false, false) => Ok(left_suffix.cmp(&right_suffix)),
        },
        ordering => Ok(ordering),
    }
}

fn expect_sorted_unique(
    values: &[String],
    path: &str,
    allowed: &[&str],
) -> Result<(), ManifestError> {
    if values.windows(2).any(|window| window[0] >= window[1]) {
        return Err(ManifestError::new(format!(
            "{path} must be sorted and contain no duplicates"
        )));
    }
    for (index, value) in values.iter().enumerate() {
        expect_ascii_string(value, &format!("{path}[{index}]"))?;
        if !allowed.is_empty() && !allowed.contains(&value.as_str()) {
            return Err(ManifestError::new(format!(
                "{path} contains unknown value: {value}"
            )));
        }
    }
    Ok(())
}

fn expect_artifact_id(value: &str, path: &str) -> Result<(), ManifestError> {
    expect_id(value, path, true, 2, 64)
}

fn expect_relative_filename(value: &str, path: &str) -> Result<(), ManifestError> {
    expect_ascii_string(value, path)?;
    if value == "."
        || value == ".."
        || value.contains('/')
        || value.contains('\\')
        || value.contains(':')
        || !value.chars().all(|character| {
            character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-')
        })
        || !value
            .chars()
            .next()
            .is_some_and(|character| character.is_ascii_alphanumeric())
    {
        return Err(ManifestError::new(format!(
            "{path} must be a single safe filename"
        )));
    }
    Ok(())
}

fn expect_sha256(value: &str, path: &str) -> Result<(), ManifestError> {
    expect_ascii_string(value, path)?;
    if value.len() != 64
        || !value
            .chars()
            .all(|character| character.is_ascii_hexdigit() && !character.is_ascii_uppercase())
    {
        return Err(ManifestError::new(format!("{path} has an invalid value")));
    }
    Ok(())
}

fn expect_url(value: &str, path: &str, allow_development: bool) -> Result<(), ManifestError> {
    expect_ascii_string(value, path)?;
    let parsed = Url::parse(value)
        .map_err(|error| ManifestError::new(format!("{path} is malformed: {error}")))?;
    let host = parsed
        .host_str()
        .ok_or_else(|| ManifestError::new(format!("{path} must be an HTTPS URL")))?;
    if parsed.scheme() != "https"
        || parsed.port().is_some()
        || parsed.path().is_empty()
        || parsed.path() == "/"
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.fragment().is_some()
    {
        return Err(ManifestError::new(format!(
            "{path} must be an HTTPS URL without credentials, ports, or fragments"
        )));
    }
    let lower_host = host.to_ascii_lowercase();
    if !allow_development
        && (lower_host == "localhost"
            || lower_host == "example.invalid"
            || lower_host.ends_with(".invalid"))
    {
        return Err(ManifestError::new(format!(
            "{path} uses a development-only host"
        )));
    }
    Ok(())
}

fn expect_rfc3339_utc(value: &str, path: &str) -> Result<(), ManifestError> {
    expect_ascii_string(value, path)?;
    let bytes = value.as_bytes();
    let positions = [
        (4, b'-'),
        (7, b'-'),
        (10, b'T'),
        (13, b':'),
        (16, b':'),
        (19, b'Z'),
    ];
    let shape = bytes.len() == 20;
    let separators_match = shape
        && positions
            .into_iter()
            .all(|(index, expected)| bytes.get(index).copied() == Some(expected));
    let digits_match = shape
        && [0..4, 5..7, 8..10, 11..13, 14..16, 17..19]
            .into_iter()
            .flatten()
            .all(|index| bytes[index].is_ascii_digit());
    if !shape || !separators_match || !digits_match {
        return Err(ManifestError::new(format!(
            "{path} is not a valid UTC timestamp"
        )));
    }
    let parse = |range: std::ops::Range<usize>| {
        value[range]
            .parse::<u32>()
            .map_err(|_| ManifestError::new(format!("{path} is not a valid UTC timestamp")))
    };
    let year = parse(0..4)?;
    let month = parse(5..7)?;
    let day = parse(8..10)?;
    let hour = parse(11..13)?;
    let minute = parse(14..16)?;
    let second = parse(17..19)?;
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let days_in_month = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => 0,
    };
    if year < 2000 || day == 0 || day > days_in_month || hour >= 24 || minute >= 60 || second >= 60
    {
        return Err(ManifestError::new(format!(
            "{path} is not a valid UTC timestamp"
        )));
    }
    Ok(())
}

fn validate_manifest(manifest: &Manifest, allow_development: bool) -> Result<(), ManifestError> {
    if manifest.schema != SCHEMA_NAME || manifest.schema_version != SCHEMA_VERSION {
        return Err(ManifestError::new(
            "payload schema or schema_version is unsupported",
        ));
    }
    expect_id(&manifest.manifest_id, "payload.manifest_id", true, 3, 128)?;

    expect_version(&manifest.release.app_version, "payload.release.app_version")?;
    expect_version(
        &manifest.release.runtime_version,
        "payload.release.runtime_version",
    )?;
    expect_ascii_string(&manifest.release.channel, "payload.release.channel")?;
    if !CHANNELS.contains(&manifest.release.channel.as_str()) {
        return Err(ManifestError::new("payload.release.channel is unknown"));
    }
    expect_rfc3339_utc(&manifest.release.issued_at, "payload.release.issued_at")?;

    if manifest.target.os != "windows" {
        return Err(ManifestError::new("payload.target.os must be windows"));
    }
    if !["x86_64", "aarch64"].contains(&manifest.target.arch.as_str()) {
        return Err(ManifestError::new("payload.target.arch is unsupported"));
    }
    expect_ascii_string(
        &manifest.target.min_windows_build,
        "payload.target.min_windows_build",
    )?;
    if manifest.target.min_windows_build.len() < 5
        || !manifest
            .target
            .min_windows_build
            .chars()
            .all(|character| character.is_ascii_digit())
        || manifest
            .target
            .min_windows_build
            .parse::<u64>()
            .unwrap_or(0)
            < 22_000
    {
        return Err(ManifestError::new(
            "payload.target.min_windows_build is unsupported",
        ));
    }
    if manifest.target.gpu.vendor != "nvidia" {
        return Err(ManifestError::new(
            "payload.target.gpu.vendor must be nvidia",
        ));
    }
    expect_version(
        &manifest.target.gpu.min_driver,
        "payload.target.gpu.min_driver",
    )?;

    expect_version(
        &manifest.compatibility.api_version,
        "payload.compatibility.api_version",
    )?;
    if manifest.compatibility.manifest_version != manifest.release.runtime_version {
        return Err(ManifestError::new(
            "payload.compatibility.manifest_version must equal release.runtime_version",
        ));
    }
    expect_version(
        &manifest.compatibility.client_min_version,
        "payload.compatibility.client_min_version",
    )?;
    expect_version(
        &manifest.compatibility.client_max_version,
        "payload.compatibility.client_max_version",
    )?;
    if compare_versions(
        &manifest.compatibility.client_min_version,
        &manifest.compatibility.client_max_version,
    )? == std::cmp::Ordering::Greater
    {
        return Err(ManifestError::new(
            "payload.compatibility client version range is inverted",
        ));
    }
    expect_sorted_unique(
        &manifest.compatibility.required_components,
        "payload.compatibility.required_components",
        &COMPONENTS,
    )?;
    let all_components: Vec<String> = COMPONENTS
        .iter()
        .map(|component| (*component).to_owned())
        .collect();
    let comfyui_deferred = manifest.components.comfyui.artifact_ids.is_empty();
    if comfyui_deferred && manifest.release.channel != "beta" {
        return Err(ManifestError::new("only beta manifests may defer ComfyUI"));
    }
    let expected_components = if comfyui_deferred {
        vec![
            "backend".to_owned(),
            "ollama".to_owned(),
            "webview2".to_owned(),
        ]
    } else {
        all_components.clone()
    };
    if manifest.compatibility.required_components != expected_components {
        return Err(ManifestError::new(if comfyui_deferred {
            "payload.compatibility.required_components must bind backend, ollama, and webview2 when ComfyUI is deferred"
        } else {
            "payload.compatibility.required_components must bind every runtime component"
        }));
    }
    expect_sorted_unique(
        &manifest.compatibility.required_capabilities,
        "payload.compatibility.required_capabilities",
        &CAPABILITIES,
    )?;
    for (name, capability) in [
        ("chat", &manifest.compatibility.capabilities.chat),
        ("image", &manifest.compatibility.capabilities.image),
        ("video", &manifest.compatibility.capabilities.video),
    ] {
        expect_ascii_string(
            &capability.status,
            &format!("payload.compatibility.capabilities.{name}.status"),
        )?;
        if !CAPABILITY_STATUSES.contains(&capability.status.as_str()) {
            return Err(ManifestError::new(format!(
                "payload.compatibility.capabilities.{name}.status is unknown"
            )));
        }
        expect_sorted_unique(
            &capability.requires,
            &format!("payload.compatibility.capabilities.{name}.requires"),
            &COMPONENTS,
        )?;
        if capability.status == "supported" && capability.requires.is_empty() {
            return Err(ManifestError::new(format!(
                "supported capability {name} must declare required components"
            )));
        }
        if manifest
            .compatibility
            .required_capabilities
            .iter()
            .any(|required| required == name)
            && capability.status != "supported"
        {
            return Err(ManifestError::new(format!(
                "required capability {name} is not supported by this release"
            )));
        }
    }

    if comfyui_deferred {
        if manifest.compatibility.capabilities.chat.status != "supported" {
            return Err(ManifestError::new(
                "chat-beta manifests that defer ComfyUI must support Chat",
            ));
        }
        if manifest.compatibility.capabilities.chat.requires
            != vec!["backend".to_owned(), "ollama".to_owned()]
        {
            return Err(ManifestError::new(
                "chat-beta Chat must require exactly backend and ollama",
            ));
        }
        for (name, capability) in [
            ("image", &manifest.compatibility.capabilities.image),
            ("video", &manifest.compatibility.capabilities.video),
        ] {
            if capability.status != "unavailable" {
                return Err(ManifestError::new(format!(
                    "chat-beta manifests that defer ComfyUI must mark {name} unavailable"
                )));
            }
        }
    }

    for (name, component) in [
        ("backend", &manifest.components.backend),
        ("ollama", &manifest.components.ollama),
        ("comfyui", &manifest.components.comfyui),
        ("webview2", &manifest.components.webview2),
    ] {
        expect_version(
            &component.version,
            &format!("payload.components.{name}.version"),
        )?;
        let expected_strategy = COMPONENT_STRATEGIES
            .iter()
            .find_map(|(component_name, strategy)| (*component_name == name).then_some(*strategy))
            .expect("component strategy table is complete");
        if component.strategy != expected_strategy {
            return Err(ManifestError::new(format!(
                "payload.components.{name}.strategy is not the accepted strategy"
            )));
        }
        if name == "webview2" && component.version != "0.0.0" {
            return Err(ManifestError::new(
                "payload.components.webview2.version must be the dynamic-policy sentinel 0.0.0",
            ));
        }
        if name != "webview2"
            && component.artifact_ids.is_empty()
            && !(name == "comfyui" && comfyui_deferred)
        {
            return Err(ManifestError::new(format!(
                "payload.components.{name}.artifact_ids cannot be empty"
            )));
        }
        if name == "webview2" && !component.artifact_ids.is_empty() {
            return Err(ManifestError::new(
                "payload.components.webview2.artifact_ids must be empty for its dynamic strategy",
            ));
        }
        for artifact_id in &component.artifact_ids {
            expect_artifact_id(
                artifact_id,
                &format!("payload.components.{name}.artifact_ids"),
            )?;
        }
        if component
            .artifact_ids
            .windows(2)
            .any(|window| window[0] >= window[1])
        {
            return Err(ManifestError::new(format!(
                "payload.components.{name}.artifact_ids must be sorted and contain no duplicates"
            )));
        }
    }

    if manifest.artifacts.is_empty() {
        return Err(ManifestError::new("payload.artifacts cannot be empty"));
    }
    let mut artifact_ids = BTreeSet::new();
    let mut download_names = BTreeSet::new();
    let mut artifacts_by_id = BTreeMap::new();
    for (index, artifact) in manifest.artifacts.iter().enumerate() {
        let path = format!("payload.artifacts[{index}]");
        expect_artifact_id(&artifact.id, &format!("{path}.id"))?;
        if !artifact_ids.insert(artifact.id.clone()) {
            return Err(ManifestError::new(format!(
                "duplicate artifact id: {}",
                artifact.id
            )));
        }
        if index > 0 && manifest.artifacts[index - 1].id >= artifact.id {
            return Err(ManifestError::new("payload.artifacts must be sorted by id"));
        }
        if !COMPONENTS.contains(&artifact.component.as_str()) {
            return Err(ManifestError::new(format!("{path}.component is unknown")));
        }
        if artifact.component == "webview2" {
            return Err(ManifestError::new(
                "payload.artifacts cannot stage a dynamic webview2 component",
            ));
        }
        expect_version(&artifact.version, &format!("{path}.version"))?;
        expect_url(&artifact.url, &format!("{path}.url"), allow_development)?;
        expect_relative_filename(&artifact.download_name, &format!("{path}.download_name"))?;
        if !download_names.insert(artifact.download_name.clone()) {
            return Err(ManifestError::new(format!(
                "duplicate artifact download_name: {}",
                artifact.download_name
            )));
        }
        if artifact.size_bytes == 0 || artifact.size_bytes > MAX_ARTIFACT_SIZE {
            return Err(ManifestError::new(format!(
                "{path}.size_bytes must be a positive integer no larger than {MAX_ARTIFACT_SIZE}"
            )));
        }
        expect_sha256(&artifact.sha256, &format!("{path}.sha256"))?;
        expect_url(
            &artifact.license.notice_url,
            &format!("{path}.license.notice_url"),
            allow_development,
        )?;
        expect_ascii_string(
            &artifact.license.spdx_id,
            &format!("{path}.license.spdx_id"),
        )?;
        expect_url(
            &artifact.provenance.source_url,
            &format!("{path}.provenance.source_url"),
            allow_development,
        )?;
        expect_ascii_string(
            &artifact.provenance.source_revision,
            &format!("{path}.provenance.source_revision"),
        )?;
        expect_ascii_string(
            &artifact.provenance.audit_status,
            &format!("{path}.provenance.audit_status"),
        )?;
        if !AUDIT_STATUSES.contains(&artifact.provenance.audit_status.as_str()) {
            return Err(ManifestError::new(format!(
                "{path}.provenance.audit_status is unknown"
            )));
        }
        if artifact.provenance.audit_status == "example-only" && !allow_development {
            return Err(ManifestError::new(format!(
                "{path} is a development-only placeholder"
            )));
        }
        expect_url(
            &artifact.provenance.sbom_url,
            &format!("{path}.provenance.sbom_url"),
            allow_development,
        )?;
        expect_url(
            &artifact.provenance.notices_url,
            &format!("{path}.provenance.notices_url"),
            allow_development,
        )?;
        artifacts_by_id.insert(artifact.id.as_str(), artifact);
    }
    if !manifest.bundled_models.is_empty() {
        return Err(ManifestError::new(
            "runtime manifests must not bundle model weights",
        ));
    }
    for (name, component) in [
        ("backend", &manifest.components.backend),
        ("ollama", &manifest.components.ollama),
        ("comfyui", &manifest.components.comfyui),
        ("webview2", &manifest.components.webview2),
    ] {
        for artifact_id in &component.artifact_ids {
            let artifact = artifacts_by_id.get(artifact_id.as_str()).ok_or_else(|| {
                ManifestError::new(format!(
                    "component {name} references unknown artifact {artifact_id}"
                ))
            })?;
            if artifact.component != name {
                return Err(ManifestError::new(format!(
                    "artifact {artifact_id} belongs to the wrong component"
                )));
            }
            if artifact.version != component.version {
                return Err(ManifestError::new(format!(
                    "artifact {artifact_id} version does not match component {name}"
                )));
            }
        }
    }
    let referenced: BTreeSet<&str> = [
        &manifest.components.backend.artifact_ids,
        &manifest.components.ollama.artifact_ids,
        &manifest.components.comfyui.artifact_ids,
        &manifest.components.webview2.artifact_ids,
    ]
    .into_iter()
    .flat_map(|ids| ids.iter().map(String::as_str))
    .collect();
    let actual: BTreeSet<&str> = artifact_ids.iter().map(String::as_str).collect();
    if referenced != actual {
        let unreferenced: Vec<&str> = actual.difference(&referenced).copied().collect();
        return Err(ManifestError::new(format!(
            "unreferenced artifact(s): {}",
            unreferenced.join(", ")
        )));
    }

    if manifest.rollback.minimum_previous_manifest_version != "none" {
        expect_version(
            &manifest.rollback.minimum_previous_manifest_version,
            "payload.rollback.minimum_previous_manifest_version",
        )?;
    }
    if !manifest.rollback.database_snapshot_required
        || !manifest.rollback.retain_previous_runtime
        || !manifest.rollback.preserve_user_data
        || manifest.rollback.migration_compatibility != "immediate-previous"
    {
        return Err(ManifestError::new(
            "payload.rollback does not satisfy the required safety contract",
        ));
    }
    Ok(())
}

pub(crate) fn check_compatibility(
    manifest: &Manifest,
    target: &CompatibilityTarget,
    allow_development: bool,
) -> Result<(), ManifestError> {
    validate_manifest(manifest, allow_development)?;
    if target.os != manifest.target.os {
        return Err(ManifestError::new(format!(
            "manifest targets {}, not {}",
            manifest.target.os, target.os
        )));
    }
    if target.arch != manifest.target.arch {
        return Err(ManifestError::new(format!(
            "manifest targets {}, not {}",
            manifest.target.arch, target.arch
        )));
    }
    let minimum_build = manifest
        .target
        .min_windows_build
        .parse::<u64>()
        .map_err(|_| ManifestError::new("manifest minimum Windows build is invalid"))?;
    if target.windows_build < minimum_build {
        return Err(ManifestError::new(
            "Windows build is below the manifest minimum",
        ));
    }
    let Some(gpu_vendor) = &target.gpu_vendor else {
        return Err(ManifestError::new(
            "GPU vendor could not be verified for the manifest",
        ));
    };
    if gpu_vendor.to_ascii_lowercase() != manifest.target.gpu.vendor {
        return Err(ManifestError::new(
            "GPU vendor is incompatible with the manifest",
        ));
    }
    if manifest.target.gpu.vendor == "nvidia" {
        let Some(driver) = target.gpu_driver_version.as_deref() else {
            return Err(ManifestError::new(
                "NVIDIA driver version could not be verified for the manifest",
            ));
        };
        if compare_versions(driver, &manifest.target.gpu.min_driver)? == std::cmp::Ordering::Less {
            return Err(ManifestError::new(format!(
                "NVIDIA driver {driver} is below the manifest minimum {}",
                manifest.target.gpu.min_driver
            )));
        }
    }
    if compare_versions(
        &target.client_version,
        &manifest.compatibility.client_min_version,
    )? == std::cmp::Ordering::Less
    {
        return Err(ManifestError::new(
            "desktop client is older than the manifest minimum",
        ));
    }
    if compare_versions(
        &target.client_version,
        &manifest.compatibility.client_max_version,
    )? == std::cmp::Ordering::Greater
    {
        return Err(ManifestError::new(
            "desktop client is newer than the manifest maximum",
        ));
    }
    if target.api_version != manifest.compatibility.api_version {
        return Err(ManifestError::new(
            "desktop API version is incompatible with the manifest",
        ));
    }
    if target
        .capabilities
        .iter()
        .any(|capability| !CAPABILITIES.contains(&capability.as_str()))
    {
        return Err(ManifestError::new("desktop declares an unknown capability"));
    }
    let required: BTreeSet<&str> = manifest
        .compatibility
        .required_capabilities
        .iter()
        .map(String::as_str)
        .collect();
    let target_capabilities: BTreeSet<&str> =
        target.capabilities.iter().map(String::as_str).collect();
    let missing: Vec<&str> = required.difference(&target_capabilities).copied().collect();
    if !missing.is_empty() {
        return Err(ManifestError::new(format!(
            "desktop does not provide required capability(s): {}",
            missing.join(", ")
        )));
    }
    for capability in required {
        let status = match capability {
            "chat" => &manifest.compatibility.capabilities.chat.status,
            "image" => &manifest.compatibility.capabilities.image.status,
            "video" => &manifest.compatibility.capabilities.video.status,
            _ => unreachable!("required capabilities are schema validated"),
        };
        if status != "supported" {
            return Err(ManifestError::new(format!(
                "required capability {capability} is not supported"
            )));
        }
    }
    Ok(())
}

fn trusted_key(key_id: &str, allow_development: bool) -> Result<VerifyingKey, ManifestError> {
    if generated_trust::PRODUCTION_TRUST_READY {
        if let Some((_, bytes)) = TRUSTED_RELEASE_KEYS.iter().find(|(id, _)| *id == key_id) {
            return VerifyingKey::from_bytes(bytes).map_err(|error| {
                ManifestError::new(format!("embedded Ed25519 key is invalid: {error}"))
            });
        }
    }
    #[cfg(debug_assertions)]
    if allow_development && key_id == "dev-example-2026" {
        return VerifyingKey::from_bytes(&DEVELOPMENT_PUBLIC_KEY).map_err(|error| {
            ManifestError::new(format!("embedded Ed25519 key is invalid: {error}"))
        });
    }
    Err(ManifestError::new("envelope key id is not trusted"))
}

fn decode_signature(value: &str) -> Result<Signature, ManifestError> {
    expect_ascii_string(value, "envelope.signature")?;
    if value.len() != 86 || value.contains('=') {
        return Err(ManifestError::new(
            "envelope.signature must be an unpadded 64-byte base64url value",
        ));
    }
    let decoded = general_purpose::URL_SAFE_NO_PAD
        .decode(value)
        .map_err(|_| ManifestError::new("envelope.signature is not valid base64url"))?;
    if general_purpose::URL_SAFE_NO_PAD.encode(&decoded) != value {
        return Err(ManifestError::new(
            "envelope.signature is not canonical base64url",
        ));
    }
    Signature::from_slice(&decoded)
        .map_err(|_| ManifestError::new("envelope.signature must decode to 64 bytes"))
}

fn verify_signature(canonical_payload: &[u8], signature: &Signature, key: &VerifyingKey) -> bool {
    key.verify(canonical_payload, signature).is_ok()
}

pub(crate) fn verify_envelope(
    raw: &[u8],
    target: Option<&CompatibilityTarget>,
    allow_development: bool,
) -> Result<VerifiedEnvelope, ManifestError> {
    #[cfg(not(debug_assertions))]
    if allow_development {
        return Err(ManifestError::new(
            "development manifests are disabled in release builds",
        ));
    }
    let strict = parse_strict_json(raw)?;
    let root = strict.object("envelope")?;
    let payload_json = root
        .get("payload")
        .ok_or_else(|| ManifestError::new("envelope is missing field(s): payload"))?
        .clone();
    let envelope_value = strict.clone().into_serde_value();
    let envelope: Envelope = serde_json::from_value(envelope_value)
        .map_err(|error| ManifestError::new(format!("invalid envelope schema: {error}")))?;
    if envelope.envelope_version != ENVELOPE_VERSION {
        return Err(ManifestError::new(
            "envelope.envelope_version is unsupported",
        ));
    }
    if envelope.algorithm != SIGNATURE_ALGORITHM {
        return Err(ManifestError::new("envelope.algorithm is unsupported"));
    }
    expect_id(&envelope.key_id, "envelope.key_id", false, 3, 64)?;
    expect_sha256(&envelope.payload_sha256, "envelope.payload_sha256")?;
    validate_manifest(&envelope.payload, allow_development)?;
    let canonical_payload = canonical_json(&payload_json)?;
    let digest = format!("{:x}", Sha256::digest(&canonical_payload));
    if digest != envelope.payload_sha256 {
        return Err(ManifestError::new(
            "envelope payload_sha256 does not match canonical payload",
        ));
    }
    let signature = decode_signature(&envelope.signature)?;
    let key = trusted_key(&envelope.key_id, allow_development)?;
    if !verify_signature(&canonical_payload, &signature, &key) {
        return Err(ManifestError::new("envelope signature verification failed"));
    }
    if let Some(target) = target {
        check_compatibility(&envelope.payload, target, allow_development)?;
    }
    Ok(VerifiedEnvelope {
        envelope,
        canonical_payload,
        raw_envelope: raw.to_vec(),
    })
}

pub(crate) fn verify_artifact_bytes(
    artifact: &Artifact,
    byte_count: u64,
    digest: [u8; 32],
) -> Result<(), ManifestError> {
    if byte_count != artifact.size_bytes {
        return Err(ManifestError::new(format!(
            "artifact {} size mismatch: expected {}, got {}",
            artifact.id, artifact.size_bytes, byte_count
        )));
    }
    let actual = digest
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect::<String>();
    if actual != artifact.sha256 {
        return Err(ManifestError::new(format!(
            "artifact {} SHA-256 mismatch",
            artifact.id
        )));
    }
    Ok(())
}

pub(crate) fn current_compatibility_target() -> Result<CompatibilityTarget, ManifestError> {
    #[cfg(not(windows))]
    {
        return Err(ManifestError::new(
            "runtime manifest installation requires Windows",
        ));
    }
    #[cfg(windows)]
    {
        let arch = match std::env::consts::ARCH {
            "x86_64" => "x86_64",
            "aarch64" => "aarch64",
            _ => return Err(ManifestError::new("desktop architecture is unsupported")),
        };
        let windows_build = windows_build_number()?;
        let gpu_vendor = detect_gpu_vendor();
        let gpu_driver_version = if gpu_vendor == "nvidia" {
            detect_nvidia_driver_version()
        } else {
            None
        };
        Ok(CompatibilityTarget {
            os: "windows".to_owned(),
            arch: arch.to_owned(),
            windows_build,
            client_version: env!("CARGO_PKG_VERSION").to_owned(),
            api_version: env!("CARGO_PKG_VERSION").to_owned(),
            gpu_vendor: Some(gpu_vendor),
            gpu_driver_version,
            capabilities: ["chat", "image", "video"]
                .into_iter()
                .map(|capability| capability.to_owned())
                .collect(),
        })
    }
}

#[cfg(windows)]
fn windows_build_number() -> Result<u64, ManifestError> {
    use std::mem::{size_of, zeroed};
    use windows_sys::Win32::System::SystemInformation::{GetVersionExW, OSVERSIONINFOW};

    let mut version: OSVERSIONINFOW = unsafe { zeroed() };
    version.dwOSVersionInfoSize = size_of::<OSVERSIONINFOW>() as u32;
    if unsafe { GetVersionExW(&mut version) } == 0 {
        return Err(ManifestError::new("could not determine Windows build"));
    }
    Ok(version.dwBuildNumber as u64)
}

#[cfg(windows)]
fn detect_gpu_vendor() -> String {
    let executable = [
        std::path::Path::new(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"),
        std::path::Path::new(r"C:\Windows\System32\nvidia-smi.exe"),
    ]
    .into_iter()
    .find(|path| path.is_file());
    let Some(executable) = executable else {
        return "unknown".to_owned();
    };
    let output = std::process::Command::new(executable)
        .args(["--query-gpu=name", "--format=csv,noheader,nounits"])
        .output();
    match output {
        Ok(output) if output.status.success() && !output.stdout.is_empty() => "nvidia".to_owned(),
        _ => "unknown".to_owned(),
    }
}

#[cfg(windows)]
fn detect_nvidia_driver_version() -> Option<String> {
    let executable = [
        std::path::Path::new(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"),
        std::path::Path::new(r"C:\Windows\System32\nvidia-smi.exe"),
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
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .next()
        .map(str::trim)
        .filter(|version| !version.is_empty())
        .map(ToOwned::to_owned)
}

#[cfg(test)]
mod tests {
    use base64::{engine::general_purpose, Engine as _};

    use super::*;

    const DEVELOPMENT_ENVELOPE: &[u8] =
        include_bytes!("../../runtime-manifests/development/envelope.json");
    const WRONG_PUBLIC_KEY: &[u8] =
        include_bytes!("../../runtime-manifests/conformance/wrong-public-key.pub");
    const CONFORMANCE_VECTORS: &[u8] =
        include_bytes!("../../runtime-manifests/conformance/vectors.json");

    fn target(client_version: &str) -> CompatibilityTarget {
        CompatibilityTarget {
            os: "windows".to_owned(),
            arch: "x86_64".to_owned(),
            windows_build: 22_621,
            client_version: client_version.to_owned(),
            api_version: "0.1.0".to_owned(),
            gpu_vendor: Some("nvidia".to_owned()),
            gpu_driver_version: Some("550.54.14".to_owned()),
            capabilities: ["chat", "image"]
                .into_iter()
                .map(|capability| capability.to_owned())
                .collect(),
        }
    }

    fn wrong_key_bytes() -> [u8; 32] {
        let encoded = WRONG_PUBLIC_KEY
            .split(|byte| *byte == b'\n' || *byte == b'\r')
            .filter(|line| !line.starts_with(b"-----"))
            .fold(String::new(), |mut value, line| {
                value.push_str(
                    std::str::from_utf8(line)
                        .expect("public key fixture is ASCII")
                        .trim(),
                );
                value
            });
        let der = general_purpose::STANDARD
            .decode(encoded)
            .expect("public key fixture is base64");
        let mut key = [0_u8; 32];
        key.copy_from_slice(&der[der.len() - 32..]);
        key
    }

    fn development_manifest() -> Manifest {
        let envelope: Value = serde_json::from_slice(DEVELOPMENT_ENVELOPE).expect("envelope JSON");
        serde_json::from_value(envelope["payload"].clone()).expect("manifest payload")
    }

    #[test]
    fn development_fixture_verifies_only_with_explicit_debug_policy() {
        assert_eq!(
            generated_trust::WEBVIEW2_TAURI_INSTALL_MODE,
            "downloadBootstrapper"
        );
        assert_eq!(
            generated_trust::WEBVIEW2_MANIFEST_STRATEGY,
            "microsoft-evergreen-bootstrapper"
        );
        assert!(generated_trust::WEBVIEW2_TAURI_INSTALL_SILENT);
        assert!(!generated_trust::WEBVIEW2_RUNTIME_BYTES_BUNDLED);
        let verified = verify_envelope(DEVELOPMENT_ENVELOPE, Some(&target("0.1.2")), true)
            .expect("development fixture should verify in debug tests");
        assert_eq!(verified.envelope.key_id, "dev-example-2026");
        assert!(!verified.canonical_payload.is_empty());
        assert_eq!(
            format!("{:x}", Sha256::digest(&verified.canonical_payload)),
            verified.envelope.payload_sha256
        );
        assert!(verify_envelope(DEVELOPMENT_ENVELOPE, Some(&target("0.1.2")), false).is_err());
    }

    #[test]
    fn canonical_parser_rejects_duplicate_keys_and_floats() {
        assert!(parse_strict_json(br#"{"a":1,"a":2}"#).is_err());
        assert!(parse_strict_json(br#"{"a":1.0}"#).is_err());
        assert!(parse_strict_json("{\"é\":1}".as_bytes()).is_err());
    }

    #[cfg(not(debug_assertions))]
    #[test]
    fn release_trust_anchor_is_embedded_and_well_formed() {
        assert!(generated_trust::PRODUCTION_TRUST_READY);
        trusted_key(generated_trust::RUNTIME_KEY_ID, false)
            .expect("release trust anchor must be valid");
    }

    #[test]
    fn conformance_vectors_cover_digest_signature_and_compatibility_boundaries() {
        let vectors: Value =
            serde_json::from_slice(CONFORMANCE_VECTORS).expect("conformance vectors are JSON");
        let ids: Vec<&str> = vectors["vectors"]
            .as_array()
            .expect("vectors array")
            .iter()
            .map(|vector| vector["id"].as_str().expect("vector id"))
            .collect();
        assert_eq!(
            ids,
            [
                "valid",
                "tampered-payload",
                "wrong-key",
                "incompatible-client"
            ]
        );

        verify_envelope(DEVELOPMENT_ENVELOPE, Some(&target("0.1.2")), true).expect("valid vector");

        let mut tampered: Value =
            serde_json::from_slice(DEVELOPMENT_ENVELOPE).expect("envelope JSON");
        tampered["payload"]["release"]["app_version"] = Value::String("0.1.1".to_owned());
        let tampered_error = verify_envelope(
            &serde_json::to_vec(&tampered).expect("tampered envelope JSON"),
            Some(&target("0.1.2")),
            true,
        )
        .expect_err("tampered vector must reject");
        assert!(tampered_error.0.contains("payload_sha256"));

        let strict = parse_strict_json(DEVELOPMENT_ENVELOPE).expect("envelope JSON");
        let payload = strict
            .object("envelope")
            .expect("envelope object")
            .get("payload")
            .expect("payload");
        let canonical = canonical_json(payload).expect("canonical payload");
        let signature = strict
            .object("envelope")
            .expect("envelope object")
            .get("signature")
            .and_then(|value| match value {
                StrictJson::String(value) => Some(value.as_str()),
                _ => None,
            })
            .expect("signature");
        let wrong_key = VerifyingKey::from_bytes(&wrong_key_bytes()).expect("wrong fixture key");
        assert!(!verify_signature(
            &canonical,
            &decode_signature(signature).expect("fixture signature"),
            &wrong_key
        ));

        let incompatible_error =
            verify_envelope(DEVELOPMENT_ENVELOPE, Some(&target("0.2.0")), true)
                .expect_err("incompatible client vector must reject");
        assert!(incompatible_error.0.contains("desktop client is newer"));
    }

    #[test]
    fn signed_nvidia_minimum_driver_is_enforced() {
        let mut below = target("0.1.2");
        below.gpu_driver_version = Some("550.54.13".to_owned());
        let error = verify_envelope(DEVELOPMENT_ENVELOPE, Some(&below), true)
            .expect_err("driver below the signed minimum must reject");
        assert!(error.0.contains("below the manifest minimum"));

        let mut missing = target("0.1.2");
        missing.gpu_driver_version = None;
        let error = verify_envelope(DEVELOPMENT_ENVELOPE, Some(&missing), true)
            .expect_err("missing driver version must reject");
        assert!(error.0.contains("driver version could not be verified"));
    }

    #[test]
    fn chat_beta_manifest_may_defer_comfyui() {
        let mut manifest = development_manifest();
        manifest
            .artifacts
            .retain(|artifact| artifact.component != "comfyui");
        manifest.components.comfyui.artifact_ids.clear();
        manifest.compatibility.required_capabilities = vec!["chat".to_owned()];
        manifest.compatibility.required_components = vec![
            "backend".to_owned(),
            "ollama".to_owned(),
            "webview2".to_owned(),
        ];
        manifest.compatibility.capabilities.image.status = "unavailable".to_owned();
        manifest.compatibility.capabilities.video.status = "unavailable".to_owned();

        validate_manifest(&manifest, true).expect("chat-beta manifest should validate");
    }

    #[test]
    fn deferred_comfyui_manifest_rejects_capability_or_component_claims() {
        let mut image_claim = development_manifest();
        image_claim
            .artifacts
            .retain(|artifact| artifact.component != "comfyui");
        image_claim.components.comfyui.artifact_ids.clear();
        image_claim.compatibility.required_capabilities = vec!["chat".to_owned()];
        image_claim.compatibility.required_components = vec![
            "backend".to_owned(),
            "ollama".to_owned(),
            "webview2".to_owned(),
        ];
        let error = validate_manifest(&image_claim, true)
            .expect_err("a deferred ComfyUI manifest must not claim Image support");
        assert!(error.0.contains("image") || error.0.contains("Image"));

        let mut stable_claim = image_claim.clone();
        stable_claim.compatibility.capabilities.image.status = "unavailable".to_owned();
        stable_claim.compatibility.capabilities.video.status = "unavailable".to_owned();
        stable_claim.release.channel = "stable".to_owned();
        let error = validate_manifest(&stable_claim, true)
            .expect_err("only beta manifests may defer ComfyUI");
        assert!(error.0.contains("beta"));

        let mut component_claim = image_claim;
        component_claim.compatibility.capabilities.image.status = "unavailable".to_owned();
        component_claim.compatibility.capabilities.video.status = "unavailable".to_owned();
        component_claim.compatibility.required_components = vec![
            "backend".to_owned(),
            "comfyui".to_owned(),
            "ollama".to_owned(),
            "webview2".to_owned(),
        ];
        let error = validate_manifest(&component_claim, true)
            .expect_err("a deferred ComfyUI manifest must not require ComfyUI");
        assert!(error.0.contains("required_components"));
    }
}
