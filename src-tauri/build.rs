use std::{
    env, fs,
    path::{Path, PathBuf},
};

const TRUST_MODE_ENV: &str = "JINX_DESKTOP_TRUST_MODE";
const DEVELOPMENT_MODE: &str = "development";
const PRODUCTION_MODE: &str = "production";

const RUNTIME_PUBLIC_KEY_ENV: &str = "JINX_RUNTIME_MANIFEST_PUBLIC_KEY";
const RUNTIME_KEY_ID_ENV: &str = "JINX_RUNTIME_MANIFEST_KEY_ID";
const RUNTIME_BOOTSTRAP_KEY_ID_ENV: &str = "JINX_RUNTIME_MANIFEST_BOOTSTRAP_KEY_ID";
const CATALOG_PUBLIC_KEY_ENV: &str = "JINX_MODEL_CATALOG_PUBLIC_KEY";
const CATALOG_KEY_ID_ENV: &str = "JINX_MODEL_CATALOG_KEY_ID";
const CATALOG_BOOTSTRAP_KEY_ID_ENV: &str = "JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID";
const UPDATE_PUBLIC_KEY_ENV: &str = "JINX_UPDATE_PUBLIC_KEY";
const UPDATE_KEY_ID_ENV: &str = "JINX_UPDATE_KEY_ID";

const RUNTIME_DEVELOPMENT_KEY_ID: &str = "dev-example-2026";
const CATALOG_DEVELOPMENT_KEY_ID: &str = "dev-catalog-2026";
const UPDATE_DEVELOPMENT_KEY_ID: &str = "dev-updates-2026";

#[derive(Clone, Copy)]
struct TrustMaterial {
    mode: &'static str,
    production_ready: bool,
    update_key_id: &'static str,
    update_public_key: [u8; 32],
    runtime_key_id: &'static str,
    runtime_public_key: [u8; 32],
    catalog_key_id: &'static str,
    catalog_public_key: [u8; 32],
}

fn main() {
    for variable in [
        TRUST_MODE_ENV,
        RUNTIME_PUBLIC_KEY_ENV,
        RUNTIME_KEY_ID_ENV,
        RUNTIME_BOOTSTRAP_KEY_ID_ENV,
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_URL",
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_SHA256",
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_ID",
        "JINX_RUNTIME_MANIFEST_BOOTSTRAP_VERSION",
        CATALOG_PUBLIC_KEY_ENV,
        CATALOG_KEY_ID_ENV,
        CATALOG_BOOTSTRAP_KEY_ID_ENV,
        "JINX_MODEL_CATALOG_BOOTSTRAP_URL",
        "JINX_MODEL_CATALOG_BOOTSTRAP_SHA256",
        "JINX_MODEL_CATALOG_BOOTSTRAP_ID",
        "JINX_MODEL_CATALOG_BOOTSTRAP_VERSION",
        UPDATE_PUBLIC_KEY_ENV,
        UPDATE_KEY_ID_ENV,
    ] {
        println!("cargo:rerun-if-env-changed={variable}");
    }
    println!("cargo:rerun-if-changed=../runtime-manifests/development/public-key.pub");
    println!("cargo:rerun-if-changed=../model-catalog/development/public-key.pub");
    println!("cargo:rerun-if-changed=../update-manifests/development/public-key.pub");

    let mode = env::var(TRUST_MODE_ENV).unwrap_or_else(|_| {
        if env::var("PROFILE").as_deref() == Ok("debug") {
            DEVELOPMENT_MODE.to_owned()
        } else {
            PRODUCTION_MODE.to_owned()
        }
    });
    let material = match mode.as_str() {
        DEVELOPMENT_MODE => development_material(),
        PRODUCTION_MODE => production_material(),
        other => panic!(
            "{TRUST_MODE_ENV} must be {DEVELOPMENT_MODE:?} or {PRODUCTION_MODE:?}, got {other:?}"
        ),
    };
    let output = PathBuf::from(
        env::var_os("OUT_DIR").expect("Cargo must provide OUT_DIR for trust-key generation"),
    )
    .join("jinx_trust_keys.rs");
    fs::write(&output, render_trust_material(material)).unwrap_or_else(|error| {
        panic!("could not write generated trust-key module {}: {error}", output.display())
    });

    tauri_build::build()
}

fn production_material() -> TrustMaterial {
    let update_key_id = required_key_id(UPDATE_KEY_ID_ENV);
    let runtime_key_id = required_key_id(RUNTIME_KEY_ID_ENV);
    let runtime_bootstrap_key_id = required_key_id(RUNTIME_BOOTSTRAP_KEY_ID_ENV);
    let catalog_key_id = required_key_id(CATALOG_KEY_ID_ENV);
    let catalog_bootstrap_key_id = required_key_id(CATALOG_BOOTSTRAP_KEY_ID_ENV);
    if runtime_key_id != runtime_bootstrap_key_id {
        panic!(
            "{RUNTIME_KEY_ID_ENV} must match {RUNTIME_BOOTSTRAP_KEY_ID_ENV}; refusing mismatched runtime trust IDs"
        );
    }
    if catalog_key_id != catalog_bootstrap_key_id {
        panic!(
            "{CATALOG_KEY_ID_ENV} must match {CATALOG_BOOTSTRAP_KEY_ID_ENV}; refusing mismatched catalog trust IDs"
        );
    }

    let update_public_key = required_public_key(UPDATE_PUBLIC_KEY_ENV);
    let runtime_public_key = required_public_key(RUNTIME_PUBLIC_KEY_ENV);
    let catalog_public_key = required_public_key(CATALOG_PUBLIC_KEY_ENV);
    TrustMaterial {
        mode: PRODUCTION_MODE,
        production_ready: true,
        update_key_id: leak_string(update_key_id),
        update_public_key,
        runtime_key_id: leak_string(runtime_key_id),
        runtime_public_key,
        catalog_key_id: leak_string(catalog_key_id),
        catalog_public_key,
    }
}

fn development_material() -> TrustMaterial {
    let root = PathBuf::from(
        env::var_os("CARGO_MANIFEST_DIR").expect("Cargo must provide CARGO_MANIFEST_DIR"),
    );
    TrustMaterial {
        mode: DEVELOPMENT_MODE,
        production_ready: false,
        update_key_id: UPDATE_DEVELOPMENT_KEY_ID,
        update_public_key: development_public_key(
            &root.join("../update-manifests/development/public-key.pub"),
        ),
        runtime_key_id: RUNTIME_DEVELOPMENT_KEY_ID,
        runtime_public_key: development_public_key(
            &root.join("../runtime-manifests/development/public-key.pub"),
        ),
        catalog_key_id: CATALOG_DEVELOPMENT_KEY_ID,
        catalog_public_key: development_public_key(
            &root.join("../model-catalog/development/public-key.pub"),
        ),
    }
}

fn development_public_key(path: &Path) -> [u8; 32] {
    let value = fs::read_to_string(path).unwrap_or_else(|error| {
        panic!("could not read development trust fixture {}: {error}", path.display())
    });
    decode_public_key(&value, &format!("development fixture {}", path.display()))
}

fn required_key_id(name: &str) -> String {
    let value = env::var(name).unwrap_or_else(|_| {
        panic!("{name} is required for a production desktop build")
    });
    validate_key_id(&value, name, true);
    value
}

fn validate_key_id(value: &str, name: &str, production: bool) {
    let bytes = value.as_bytes();
    if !(3..=64).contains(&bytes.len())
        || !bytes.first().is_some_and(|byte| byte.is_ascii_alphanumeric())
        || !bytes
            .iter()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(*byte, b'.' | b'_' | b'-'))
    {
        panic!("{name} is not a valid trust key ID")
    }
    if production {
        let lower = value.to_ascii_lowercase();
        if lower.starts_with("dev-")
            || lower.contains("development")
            || lower.contains("placeholder")
            || lower.contains("example.invalid")
        {
            panic!("{name} contains development-only trust material")
        }
    }
}

fn required_public_key(name: &str) -> [u8; 32] {
    let value = env::var(name).unwrap_or_else(|_| {
        panic!("{name} is required for a production desktop build")
    });
    let lower = value.to_ascii_lowercase();
    if lower.contains("development")
        || lower.contains("placeholder")
        || lower.contains("example.invalid")
        || lower.contains("dev-example")
        || lower.contains("dev-catalog")
        || lower.contains("dev-updates")
    {
        panic!("{name} contains development-only trust material")
    }
    let key = decode_public_key(&value, name);
    let root = PathBuf::from(
        env::var_os("CARGO_MANIFEST_DIR").expect("Cargo must provide CARGO_MANIFEST_DIR"),
    );
    for path in [
        root.join("../runtime-manifests/development/public-key.pub"),
        root.join("../model-catalog/development/public-key.pub"),
        root.join("../update-manifests/development/public-key.pub"),
    ] {
        let fixture = development_public_key(&path);
        if fixture == key {
            panic!("{name} contains development-only trust material")
        }
    }
    key
}

fn decode_public_key(value: &str, name: &str) -> [u8; 32] {
    if !value.is_ascii() {
        panic!("{name} must contain ASCII public-key text")
    }
    let trimmed = value.trim();
    let encoded = if trimmed.starts_with("-----BEGIN PUBLIC KEY-----") {
        if !trimmed.ends_with("-----END PUBLIC KEY-----") {
            panic!("{name} has an incomplete PEM public key")
        }
        trimmed
            .lines()
            .filter(|line| !line.trim().starts_with("-----"))
            .flat_map(str::chars)
            .filter(|character| !character.is_ascii_whitespace())
            .collect::<String>()
    } else if trimmed.contains("-----") {
        panic!("{name} uses an unsupported public-key PEM header")
    } else {
        trimmed
            .chars()
            .filter(|character| !character.is_ascii_whitespace())
            .collect::<String>()
    };
    let decoded = if encoded.len() == 64 && encoded.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        (0..32)
            .map(|index| {
                u8::from_str_radix(&encoded[index * 2..index * 2 + 2], 16)
                    .expect("validated hexadecimal public key")
            })
            .collect::<Vec<_>>()
    } else {
        decode_base64(&encoded, name)
    };
    let key = if decoded.len() == 32 {
        decoded
    } else if decoded.len() == 44
        && decoded[..12]
            == [0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00]
    {
        decoded[12..].to_vec()
    } else {
        panic!("{name} must decode to a raw or Ed25519 SubjectPublicKeyInfo 32-byte key")
    };
    if key.iter().all(|byte| *byte == 0) {
        panic!("{name} must not be an all-zero public key")
    }
    key.try_into()
        .expect("public-key validation must produce exactly 32 bytes")
}

fn decode_base64(value: &str, name: &str) -> Vec<u8> {
    if value.is_empty() || value.len() % 4 == 1 {
        panic!("{name} is not valid base64 public-key text")
    }
    let mut output = Vec::with_capacity(value.len() * 3 / 4);
    let mut buffer = 0_u32;
    let mut bits = 0_u8;
    let mut padding_started = false;
    for character in value.bytes() {
        if character == b'=' {
            padding_started = true;
            continue;
        }
        if padding_started {
            panic!("{name} has non-padding data after base64 padding")
        }
        let digit = match character {
            b'A'..=b'Z' => character - b'A',
            b'a'..=b'z' => character - b'a' + 26,
            b'0'..=b'9' => character - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => panic!("{name} is not valid base64 public-key text"),
        } as u32;
        buffer = (buffer << 6) | digit;
        bits += 6;
        while bits >= 8 {
            bits -= 8;
            output.push(((buffer >> bits) & 0xff) as u8);
        }
    }
    if bits >= 6 || (bits > 0 && (buffer & ((1 << bits) - 1)) != 0) {
        panic!("{name} has non-canonical base64 public-key bits")
    }
    output
}

fn leak_string(value: String) -> &'static str {
    Box::leak(value.into_boxed_str())
}

fn render_trust_material(material: TrustMaterial) -> String {
    format!(
        "// Generated by src-tauri/build.rs; do not edit.\n\
         pub(crate) const TRUST_MODE: &str = {mode:?};\n\
         pub(crate) const PRODUCTION_TRUST_READY: bool = {ready};\n\
         pub(crate) const UPDATE_KEY_ID: &str = {update_id:?};\n\
         pub(crate) const UPDATE_PUBLIC_KEY: [u8; 32] = {update_key};\n\
         pub(crate) const RUNTIME_KEY_ID: &str = {runtime_id:?};\n\
         pub(crate) const RUNTIME_PUBLIC_KEY: [u8; 32] = {runtime_key};\n\
         pub(crate) const CATALOG_KEY_ID: &str = {catalog_id:?};\n\
         pub(crate) const CATALOG_PUBLIC_KEY: [u8; 32] = {catalog_key};\n",
        mode = material.mode,
        ready = material.production_ready,
        update_id = material.update_key_id,
        update_key = rust_bytes(&material.update_public_key),
        runtime_id = material.runtime_key_id,
        runtime_key = rust_bytes(&material.runtime_public_key),
        catalog_id = material.catalog_key_id,
        catalog_key = rust_bytes(&material.catalog_public_key),
    )
}

fn rust_bytes(bytes: &[u8; 32]) -> String {
    let mut rendered = String::from("[");
    for (index, byte) in bytes.iter().enumerate() {
        if index > 0 {
            rendered.push_str(", ");
        }
        rendered.push_str(&format!("0x{byte:02x}"));
    }
    rendered.push(']');
    rendered
}
