//! Durable, resumable staging for a verified runtime manifest.
//!
//! A manifest is verified before this module starts network I/O. Downloads are
//! kept in a per-manifest staging directory and are never handed to a runtime
//! process. A temporary file becomes an installable artifact only after its
//! exact byte count and SHA-256 digest match the signed manifest.

use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex, MutexGuard,
    },
    thread,
    time::{Duration, Instant},
};

use reqwest::{
    blocking::{Client, Response},
    header::{CONTENT_RANGE, RANGE},
    redirect::Policy,
    StatusCode,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Emitter, Manager};
use url::Url;

use super::{
    current_compatibility_target, verify_artifact_bytes, verify_envelope, Artifact,
    ManifestError, VerifiedEnvelope,
};

const STATE_VERSION: u64 = 1;
const MAX_ATTEMPTS: u8 = 3;
const RETRY_BACKOFF: Duration = Duration::from_secs(2);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(30 * 60);
const CONNECT_TIMEOUT: Duration = Duration::from_secs(15);
const READ_TIMEOUT: Duration = Duration::from_secs(5);
const MAX_ENVELOPE_BYTES: u64 = 4 * 1024 * 1024;
const MAX_STATE_BYTES: u64 = 4 * 1024 * 1024;
const PROGRESS_INTERVAL: Duration = Duration::from_millis(500);
const PROGRESS_BYTES: u64 = 1 << 20;
const COPY_BUFFER_SIZE: usize = 1024 * 1024;

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ManifestStatus {
    pub(crate) phase: String,
    pub(crate) manifest_id: Option<String>,
    pub(crate) runtime_version: Option<String>,
    pub(crate) total_bytes: u64,
    pub(crate) downloaded_bytes: u64,
    pub(crate) artifacts: Vec<ManifestArtifactStatus>,
    pub(crate) error: Option<String>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ManifestArtifactStatus {
    pub(crate) id: String,
    pub(crate) component: String,
    pub(crate) download_name: String,
    pub(crate) status: String,
    pub(crate) downloaded_bytes: u64,
    pub(crate) total_bytes: u64,
    pub(crate) attempts: u8,
    pub(crate) error: Option<String>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ManifestPlan {
    pub(crate) manifest_id: String,
    pub(crate) app_version: String,
    pub(crate) runtime_version: String,
    pub(crate) channel: String,
    pub(crate) total_bytes: u64,
    pub(crate) artifacts: Vec<ManifestArtifactPlan>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ManifestArtifactPlan {
    pub(crate) id: String,
    pub(crate) component: String,
    pub(crate) version: String,
    pub(crate) download_name: String,
    pub(crate) url: String,
    pub(crate) size_bytes: u64,
    pub(crate) sha256: String,
    pub(crate) status: String,
    pub(crate) downloaded_bytes: u64,
    pub(crate) license: LicensePlan,
    pub(crate) provenance: ProvenancePlan,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct LicensePlan {
    pub(crate) spdx_id: String,
    pub(crate) notice_url: String,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ProvenancePlan {
    pub(crate) source_url: String,
    pub(crate) source_revision: String,
    pub(crate) audit_status: String,
    pub(crate) sbom_url: String,
    pub(crate) notices_url: String,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PersistedState {
    version: u64,
    phase: String,
    manifest_id: String,
    payload_sha256: String,
    runtime_version: String,
    total_bytes: u64,
    downloaded_bytes: u64,
    error: Option<String>,
    artifacts: Vec<PersistedArtifact>,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PersistedArtifact {
    id: String,
    component: String,
    download_name: String,
    total_bytes: u64,
    status: String,
    downloaded_bytes: u64,
    attempts: u8,
    error: Option<String>,
}

struct ManifestInner {
    snapshot: Mutex<ManifestStatus>,
    cancel: AtomicBool,
    running: AtomicBool,
    generation: AtomicU64,
}

#[derive(Clone)]
pub(crate) struct ManifestManager {
    inner: Arc<ManifestInner>,
}

impl Default for ManifestManager {
    fn default() -> Self {
        Self {
            inner: Arc::new(ManifestInner {
                snapshot: Mutex::new(idle_status()),
                cancel: AtomicBool::new(false),
                running: AtomicBool::new(false),
                generation: AtomicU64::new(0),
            }),
        }
    }
}

impl ManifestManager {
    pub(crate) fn status(&self, app: &AppHandle) -> ManifestStatus {
        let snapshot = lock(&self.inner.snapshot);
        if snapshot.phase != "idle" || self.inner.running.load(Ordering::Acquire) {
            return snapshot.clone();
        }
        drop(snapshot);
        let root = match storage_root(app) {
            Ok(root) => root,
            Err(_) => return self.snapshot(),
        };
        match load_state(&root) {
            Ok(Some(state)) => status_from_state(&state),
            _ => self.snapshot(),
        }
    }

    pub(crate) fn plan(&self, app: &AppHandle) -> Result<ManifestPlan, String> {
        let verified = self.load_verified_manifest(app)?;
        let root = storage_root(app)?;
        let state = prepare_state(&root, &verified, false).map_err(string_error)?;
        let plan = plan_from_manifest(&verified, &state);
        self.publish(app, status_from_state(&state));
        Ok(plan)
    }

    pub(crate) fn start(&self, app: AppHandle) -> Result<(), String> {
        if self.inner.running.swap(true, Ordering::AcqRel) {
            return Err("runtime manifest staging is already running".to_owned());
        }
        self.inner.cancel.store(false, Ordering::Release);
        let verified = match self.load_verified_manifest(&app) {
            Ok(verified) => verified,
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                self.publish_error(&app, error.clone());
                return Err(error);
            }
        };
        let root = match storage_root(&app) {
            Ok(root) => root,
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                self.publish_error(&app, error.clone());
                return Err(error);
            }
        };
        let state = match prepare_state(&root, &verified, false) {
            Ok(state) => state,
            Err(error) => {
                self.inner.running.store(false, Ordering::Release);
                let message = string_error(error);
                self.publish_error(&app, message.clone());
                return Err(message);
            }
        };
        let generation = self.inner.generation.fetch_add(1, Ordering::AcqRel) + 1;
        let mut starting = state.clone();
        starting.phase = "downloading".to_owned();
        persist_state(&root, &starting).map_err(|error| {
            self.inner.running.store(false, Ordering::Release);
            let message = string_error(error);
            self.publish_error(&app, message.clone());
            message
        })?;
        self.publish(&app, status_from_state(&starting));

        let manager = self.clone();
        if thread::Builder::new()
            .name("jinx-runtime-manifest".to_owned())
            .spawn(move || manager.run(app, root, verified, starting, generation))
            .is_err()
        {
            self.inner.running.store(false, Ordering::Release);
            let message = "could not start runtime manifest staging".to_owned();
            self.publish_error_from_snapshot(message.clone());
            return Err(message);
        }
        Ok(())
    }

    pub(crate) fn cancel(&self) {
        self.inner.cancel.store(true, Ordering::Release);
    }

    pub(crate) fn repair(&self, app: &AppHandle) -> Result<(), String> {
        if self.inner.running.load(Ordering::Acquire) {
            return Err("stop runtime manifest staging before repairing".to_owned());
        }
        let verified = self.load_verified_manifest(app)?;
        let root = storage_root(app)?;
        let state = prepare_state(&root, &verified, true).map_err(string_error)?;
        self.publish(app, status_from_state(&state));
        Ok(())
    }

    fn load_verified_manifest(&self, app: &AppHandle) -> Result<VerifiedEnvelope, String> {
        let root = storage_root(app)?;
        let envelope_path = root.join("current-envelope.json");
        reject_non_regular(&envelope_path).map_err(string_error)?;
        if let Ok(metadata) = fs::metadata(&envelope_path) {
            if metadata.len() > MAX_ENVELOPE_BYTES {
                return Err("signed runtime manifest is too large".to_owned());
            }
        }
        let raw = fs::read(&envelope_path)
            .map_err(|error| format!("could not read the signed runtime manifest: {error}"))?;
        let target = current_compatibility_target().map_err(string_error)?;
        verify_envelope(&raw, Some(&target), false).map_err(string_error)
    }

    fn run(
        &self,
        app: AppHandle,
        root: PathBuf,
        verified: VerifiedEnvelope,
        mut state: PersistedState,
        generation: u64,
    ) {
        let result = self.run_download(&app, &root, &verified, &mut state, generation);
        match result {
            Ok(()) => {
                if self.inner.cancel.load(Ordering::Acquire) {
                    state.phase = "cancelled".to_owned();
                    state.error = None;
                    let _ = persist_state(&root, &state);
                    self.publish(&app, status_from_state(&state));
                } else {
                    state.phase = "complete".to_owned();
                    state.error = None;
                    if let Err(error) = write_verified_metadata(&root, &verified) {
                        state.phase = "error".to_owned();
                        state.downloaded_bytes = recompute_downloaded_bytes(&state);
                        state.artifacts.iter_mut().for_each(|artifact| {
                            if artifact.status == "verified" {
                                artifact.error = None;
                            }
                        });
                        let message = string_error(error);
                        state.error = Some(message.clone());
                        self.publish_state_error(&app, &state, message);
                        let _ = persist_state(&root, &state);
                    } else {
                        state.downloaded_bytes = recompute_downloaded_bytes(&state);
                        let _ = persist_state(&root, &state);
                        self.publish(&app, status_from_state(&state));
                    }
                }
            }
            Err(error) => {
                state.phase = if self.inner.cancel.load(Ordering::Acquire) {
                    "cancelled".to_owned()
                } else {
                    "error".to_owned()
                };
                state.downloaded_bytes = recompute_downloaded_bytes(&state);
                let message = string_error(error);
                if state.phase == "error" {
                    state.error = Some(message.clone());
                    for artifact in &mut state.artifacts {
                        if artifact.status == "downloading" {
                            artifact.status = "failed".to_owned();
                            artifact.error = Some(message.clone());
                        }
                    }
                    self.publish_state_error(&app, &state, message);
                } else {
                    state.error = None;
                    self.publish(&app, status_from_state(&state));
                }
                let _ = persist_state(&root, &state);
            }
        }
        self.inner.running.store(false, Ordering::Release);
    }

    fn run_download(
        &self,
        app: &AppHandle,
        root: &Path,
        verified: &VerifiedEnvelope,
        state: &mut PersistedState,
        generation: u64,
    ) -> Result<(), ManifestError> {
        let client = Client::builder()
            .connect_timeout(CONNECT_TIMEOUT)
            .timeout(REQUEST_TIMEOUT)
            .read_timeout(READ_TIMEOUT)
            .redirect(Policy::custom(|attempt| {
                if attempt.previous().len() >= 3 {
                    attempt.stop()
                } else if is_secure_resource_url(attempt.url()) {
                    attempt.follow()
                } else {
                    attempt.stop()
                }
            }))
            .build()
            .map_err(|_| ManifestError::new("could not initialize the secure runtime downloader"))?;

        for (index, artifact) in verified.envelope.payload.artifacts.iter().enumerate() {
            if self.cancelled(generation) {
                return Ok(());
            }
            if state.artifacts[index].status == "verified" {
                continue;
            }
            match self.download_with_retries(app, root, artifact, index, state, &client, generation) {
                Ok(DownloadOutcome::Verified) => {}
                Ok(DownloadOutcome::Cancelled) => return Ok(()),
                Err(error) => return Err(error),
            }
        }
        Ok(())
    }

    fn download_with_retries(
        &self,
        app: &AppHandle,
        root: &Path,
        artifact: &Artifact,
        index: usize,
        state: &mut PersistedState,
        client: &Client,
        generation: u64,
    ) -> Result<DownloadOutcome, ManifestError> {
        for attempt in 1..=MAX_ATTEMPTS {
            if self.cancelled(generation) {
                {
                    let persisted = &mut state.artifacts[index];
                    persisted.status = "paused".to_owned();
                }
                persist_state(root, state)?;
                return Ok(DownloadOutcome::Cancelled);
            }
            {
                let persisted = &mut state.artifacts[index];
                persisted.status = "downloading".to_owned();
                persisted.attempts = attempt;
                persisted.error = None;
            }
            persist_state(root, state)?;
            match self.download_once(app, root, artifact, index, state, client, generation) {
                Ok(outcome) => return Ok(outcome),
                Err(error) => {
                    {
                        let persisted = &mut state.artifacts[index];
                        persisted.status = "pending".to_owned();
                        persisted.error = Some(error.to_string());
                    }
                    persist_state(root, state)?;
                    if attempt == MAX_ATTEMPTS {
                        return Err(error);
                    }
                    let until = Instant::now()
                        + RETRY_BACKOFF.saturating_mul(u32::from(attempt));
                    while Instant::now() < until {
                        if self.cancelled(generation) {
                            {
                                let persisted = &mut state.artifacts[index];
                                persisted.status = "paused".to_owned();
                            }
                            persist_state(root, state)?;
                            return Ok(DownloadOutcome::Cancelled);
                        }
                        thread::sleep(Duration::from_millis(100));
                    }
                }
            }
        }
        Err(ManifestError::new("runtime artifact download failed"))
    }

    fn download_once(
        &self,
        app: &AppHandle,
        root: &Path,
        artifact: &Artifact,
        index: usize,
        state: &mut PersistedState,
        client: &Client,
        generation: u64,
    ) -> Result<DownloadOutcome, ManifestError> {
        let paths = ArtifactPaths::new(root, &state.manifest_id, artifact)?;
        ensure_directory(&paths.directory)?;
        reject_non_regular(&paths.part)?;
        reject_non_regular(&paths.final_path)?;

        let (mut offset, mut hasher) = partial_hash(&paths.part)?;
        if offset > artifact.size_bytes {
            remove_regular_file(&paths.part)?;
            offset = 0;
            hasher = Sha256::new();
        }
        if offset == artifact.size_bytes {
            let digest = hasher.finalize();
            let mut bytes = [0_u8; 32];
            bytes.copy_from_slice(&digest);
            if let Err(error) = verify_artifact_bytes(artifact, offset, bytes) {
                remove_regular_file(&paths.part)?;
                return Err(error);
            }
            promote_verified(&paths)?;
            {
                let persisted = &mut state.artifacts[index];
                persisted.status = "verified".to_owned();
                persisted.downloaded_bytes = offset;
                persisted.error = None;
            }
            persist_state(root, state)?;
            return Ok(DownloadOutcome::Verified);
        }

        state.artifacts[index].downloaded_bytes = offset;
        let mut request = client.get(&artifact.url);
        if offset > 0 {
            request = request.header(RANGE, format!("bytes={offset}-"));
        }
        let mut response = request
            .send()
            .map_err(|_| ManifestError::new("runtime artifact download request failed"))?;
        if !is_secure_resource_url(response.url()) {
            return Err(ManifestError::new(
                "runtime artifact download followed an unsafe redirect",
            ));
        }

        let append = if offset > 0 && response.status() == StatusCode::PARTIAL_CONTENT {
            validate_content_range(&response, offset, artifact.size_bytes)?;
            true
        } else if response.status() == StatusCode::OK {
            offset = 0;
            hasher = Sha256::new();
            false
        } else {
            return Err(ManifestError::new("runtime artifact server returned an unexpected response"));
        };

        let expected_remaining = artifact.size_bytes - offset;
        if let Some(content_length) = response.content_length() {
            if content_length != expected_remaining {
                return Err(ManifestError::new(
                    "runtime artifact response length does not match the manifest",
                ));
            }
        }
        let mut file = if append {
            OpenOptions::new()
                .write(true)
                .append(true)
                .open(&paths.part)
                .map_err(|error| ManifestError::new(format!("could not open runtime artifact staging file: {error}")))?
        } else {
            OpenOptions::new()
                .create(true)
                .write(true)
                .truncate(true)
                .open(&paths.part)
                .map_err(|error| ManifestError::new(format!("could not create runtime artifact staging file: {error}")))?
        };
        let mut buffer = vec![0_u8; COPY_BUFFER_SIZE];
        let mut last_persist = Instant::now();
        let mut last_persisted_bytes = offset;
        loop {
            if self.cancelled(generation) {
                file.flush()
                    .map_err(|error| ManifestError::new(format!("could not flush paused artifact: {error}")))?;
                {
                    let persisted = &mut state.artifacts[index];
                    persisted.status = "paused".to_owned();
                    persisted.downloaded_bytes = offset;
                }
                persist_state(root, state)?;
                return Ok(DownloadOutcome::Cancelled);
            }
            let read = response
                .read(&mut buffer)
                .map_err(|_| ManifestError::new("runtime artifact download stream failed"))?;
            if read == 0 {
                break;
            }
            file.write_all(&buffer[..read])
                .map_err(|_| ManifestError::new("could not write runtime artifact staging file"))?;
            hasher.update(&buffer[..read]);
            offset = offset.saturating_add(read as u64);
            state.artifacts[index].downloaded_bytes = offset;
            if offset.saturating_sub(last_persisted_bytes) >= PROGRESS_BYTES
                || last_persist.elapsed() >= PROGRESS_INTERVAL
            {
                persist_state(root, state)?;
                self.publish(app, status_from_state(state));
                last_persist = Instant::now();
                last_persisted_bytes = offset;
            }
            if offset > artifact.size_bytes {
                return Err(ManifestError::new(
                    "runtime artifact exceeded the manifest size",
                ));
            }
        }
        file.flush()
            .map_err(|_| ManifestError::new("could not flush runtime artifact staging file"))?;
        file.sync_all()
            .map_err(|_| ManifestError::new("could not sync runtime artifact staging file"))?;

        let digest = hasher.finalize();
        let mut digest_bytes = [0_u8; 32];
        digest_bytes.copy_from_slice(&digest);
        verify_artifact_bytes(artifact, offset, digest_bytes)?;
        promote_verified(&paths)?;
        {
            let persisted = &mut state.artifacts[index];
            persisted.status = "verified".to_owned();
            persisted.downloaded_bytes = offset;
            persisted.error = None;
        }
        persist_state(root, state)?;
        self.publish(app, status_from_state(state));
        Ok(DownloadOutcome::Verified)
    }

    fn cancelled(&self, generation: u64) -> bool {
        self.inner.cancel.load(Ordering::Acquire)
            || self.inner.generation.load(Ordering::Acquire) != generation
    }

    fn snapshot(&self) -> ManifestStatus {
        lock(&self.inner.snapshot).clone()
    }

    fn publish(&self, app: &AppHandle, status: ManifestStatus) {
        *lock(&self.inner.snapshot) = status.clone();
        let _ = app.emit("runtime-manifest-status", status);
    }

    fn publish_error(&self, app: &AppHandle, message: String) {
        let mut status = self.snapshot();
        status.phase = "error".to_owned();
        status.error = Some(message);
        self.publish(app, status);
    }

    fn publish_error_from_snapshot(&self, message: String) {
        let mut status = self.snapshot();
        status.phase = "error".to_owned();
        status.error = Some(message);
        *lock(&self.inner.snapshot) = status;
    }

    fn publish_state_error(&self, app: &AppHandle, state: &PersistedState, message: String) {
        let mut status = status_from_state(state);
        status.phase = "error".to_owned();
        status.error = Some(message);
        self.publish(app, status);
    }
}

enum DownloadOutcome {
    Verified,
    Cancelled,
}

struct ArtifactPaths {
    directory: PathBuf,
    part: PathBuf,
    final_path: PathBuf,
}

impl ArtifactPaths {
    fn new(root: &Path, manifest_id: &str, artifact: &Artifact) -> Result<Self, ManifestError> {
        if manifest_id.is_empty()
            || manifest_id == "."
            || manifest_id == ".."
            || manifest_id.contains('/')
            || manifest_id.contains('\\')
            || manifest_id.contains(':')
            || !manifest_id.chars().all(|character| {
                character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-')
            })
            || !manifest_id
                .chars()
                .next()
                .is_some_and(|character| character.is_ascii_lowercase() || character.is_ascii_digit())
            || artifact.download_name.is_empty()
            || artifact.download_name == "."
            || artifact.download_name == ".."
            || artifact.download_name.contains('/')
            || artifact.download_name.contains('\\')
            || artifact.download_name.contains(':')
            || !artifact.download_name.chars().all(|character| {
                character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-')
            })
            || !artifact
                .download_name
                .chars()
                .next()
                .is_some_and(|character| character.is_ascii_alphanumeric())
        {
            return Err(ManifestError::new("runtime artifact path is unsafe"));
        }
        let directory = root.join("staged").join(manifest_id);
        Ok(Self {
            part: directory.join(format!("{}.part", artifact.download_name)),
            final_path: directory.join(&artifact.download_name),
            directory,
        })
    }
}

fn storage_root(app: &AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_data_dir()
        .map(|path| path.join("runtime-manifests"))
        .map_err(|error| format!("could not locate Jinx runtime data: {error}"))
}

fn state_path(root: &Path) -> PathBuf {
    root.join("state.json")
}

fn idle_status() -> ManifestStatus {
    ManifestStatus {
        phase: "idle".to_owned(),
        manifest_id: None,
        runtime_version: None,
        total_bytes: 0,
        downloaded_bytes: 0,
        artifacts: Vec::new(),
        error: None,
    }
}

fn string_error(error: ManifestError) -> String {
    error.to_string()
}

fn lock<'a, T>(mutex: &'a Mutex<T>) -> MutexGuard<'a, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn load_state(root: &Path) -> Result<Option<PersistedState>, ManifestError> {
    let path = state_path(root);
    reject_non_regular(&path)?;
    if let Ok(metadata) = fs::metadata(&path) {
        if metadata.len() > MAX_STATE_BYTES {
            return Err(ManifestError::new("runtime staging state is too large"));
        }
    }
    let raw = match fs::read(&path) {
        Ok(raw) => raw,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => {
            return Err(ManifestError::new(format!(
                "could not read runtime staging state: {error}"
            )))
        }
    };
    let state: PersistedState = serde_json::from_slice(&raw)
        .map_err(|_| ManifestError::new("runtime staging state is invalid"))?;
    if state.version != STATE_VERSION {
        return Err(ManifestError::new(
            "runtime staging state version is unsupported",
        ));
    }
    Ok(Some(state))
}

fn prepare_state(
    root: &Path,
    verified: &VerifiedEnvelope,
    reset: bool,
) -> Result<PersistedState, ManifestError> {
    ensure_directory(root)?;
    let manifest = &verified.envelope.payload;
    let payload_sha256 = format!("{:x}", Sha256::digest(&verified.canonical_payload));
    let previous = if reset { None } else { load_state(root)? };
    let matches_previous = previous.as_ref().is_some_and(|state| {
        state.manifest_id == manifest.manifest_id
            && state.payload_sha256 == payload_sha256
            && state.artifacts.len() == manifest.artifacts.len()
            && state
                .artifacts
                .iter()
                .zip(&manifest.artifacts)
                .all(|(left, right)| {
                    left.id == right.id
                        && left.component == right.component
                        && left.download_name == right.download_name
                        && left.total_bytes == right.total_bytes
                })
    });
    let mut artifacts = Vec::with_capacity(manifest.artifacts.len());
    for artifact in &manifest.artifacts {
        let paths = ArtifactPaths::new(root, &manifest.manifest_id, artifact)?;
        ensure_directory(&paths.directory)?;
        if reset {
            remove_regular_file(&paths.part)?;
        }
        let old = if matches_previous {
            previous
                .as_ref()
                .and_then(|state| state.artifacts.iter().find(|item| item.id == artifact.id))
        } else {
            None
        };
        let final_verified = verify_existing_file(&paths.final_path, artifact).is_ok();
        let part_size = match fs::symlink_metadata(&paths.part) {
            Ok(metadata) if metadata.file_type().is_symlink() => {
                return Err(ManifestError::new(
                    "runtime artifact staging path cannot be a symbolic link",
                ));
            }
            Ok(metadata) if metadata.is_file() => metadata.len(),
            Ok(_) => {
                remove_regular_file(&paths.part)?;
                0
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => 0,
            Err(error) => {
                return Err(ManifestError::new(format!(
                    "could not inspect runtime staging file: {error}"
                )))
            }
        };
        let mut status = if final_verified {
            "verified".to_owned()
        } else {
            "pending".to_owned()
        };
        let mut downloaded_bytes = if final_verified {
            artifact.size_bytes
        } else {
            part_size.min(artifact.size_bytes)
        };
        let mut attempts = old.map_or(0, |item| item.attempts);
        let mut error = None;
        if !final_verified {
            if part_size > artifact.size_bytes {
                remove_regular_file(&paths.part)?;
                downloaded_bytes = 0;
            }
            if let Some(old) = old {
                attempts = old.attempts;
                error = old.error.clone();
                if old.status == "failed" {
                    status = "pending".to_owned();
                }
            }
        } else {
            attempts = old.map_or(0, |item| item.attempts);
        }
        artifacts.push(PersistedArtifact {
            id: artifact.id.clone(),
            component: artifact.component.clone(),
            download_name: artifact.download_name.clone(),
            total_bytes: artifact.size_bytes,
            status,
            downloaded_bytes,
            attempts,
            error,
        });
    }
    let total_bytes = manifest
        .artifacts
        .iter()
        .try_fold(0_u64, |total, artifact| total.checked_add(artifact.size_bytes))
        .ok_or_else(|| ManifestError::new("runtime manifest artifact sizes overflow"))?;
    let mut state = PersistedState {
        version: STATE_VERSION,
        phase: "pending".to_owned(),
        manifest_id: manifest.manifest_id.clone(),
        payload_sha256,
        runtime_version: manifest.release.runtime_version.clone(),
        total_bytes,
        downloaded_bytes: 0,
        error: None,
        artifacts,
    };
    state.downloaded_bytes = recompute_downloaded_bytes(&state);
    if state.artifacts.iter().all(|artifact| artifact.status == "verified") {
        state.phase = "complete".to_owned();
    }
    persist_state(root, &state)?;
    Ok(state)
}

fn recompute_downloaded_bytes(state: &PersistedState) -> u64 {
    state
        .artifacts
        .iter()
        .fold(0_u64, |total, artifact| {
            total.saturating_add(artifact.downloaded_bytes)
        })
}

fn persist_state(root: &Path, state: &PersistedState) -> Result<(), ManifestError> {
    let mut state = state.clone();
    state.downloaded_bytes = recompute_downloaded_bytes(&state);
    let bytes = serde_json::to_vec(&state)
        .map_err(|_| ManifestError::new("could not serialize runtime staging state"))?;
    atomic_replace(&state_path(root), &bytes)
}

fn write_verified_metadata(root: &Path, verified: &VerifiedEnvelope) -> Result<(), ManifestError> {
    let directory = root.join("staged").join(&verified.envelope.payload.manifest_id);
    ensure_directory(&directory)?;
    atomic_replace(&directory.join("manifest.json"), &verified.canonical_payload)?;
    atomic_replace(&directory.join("envelope.json"), &verified.raw_envelope)?;
    Ok(())
}

fn atomic_replace(path: &Path, bytes: &[u8]) -> Result<(), ManifestError> {
    let parent = path
        .parent()
        .ok_or_else(|| ManifestError::new("runtime staging path has no parent"))?;
    ensure_directory(parent)?;
    let temporary = path.with_extension(format!("{}.tmp", std::process::id()));
    reject_non_regular(&temporary)?;
    if temporary.exists() {
        remove_regular_file(&temporary)?;
    }
    {
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&temporary)
            .map_err(|error| ManifestError::new(format!("could not create atomic staging file: {error}")))?;
        file.write_all(bytes)
            .map_err(|_| ManifestError::new("could not write atomic staging file"))?;
        file.sync_all()
            .map_err(|_| ManifestError::new("could not sync atomic staging file"))?;
    }
    reject_non_regular(path)?;
    rename_atomically(&temporary, path, "runtime staging file")
}

fn ensure_directory(path: &Path) -> Result<(), ManifestError> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => Err(ManifestError::new(
            "runtime staging directory cannot be a symbolic link",
        )),
        Ok(metadata) if metadata.is_dir() => Ok(()),
        Ok(_) => Err(ManifestError::new(
            "runtime staging path must be a directory",
        )),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            fs::create_dir_all(path).map_err(|error| {
                ManifestError::new(format!("could not create runtime staging directory: {error}"))
            })?;
            match fs::symlink_metadata(path) {
                Ok(metadata) if metadata.file_type().is_symlink() => Err(ManifestError::new(
                    "runtime staging directory cannot be a symbolic link",
                )),
                Ok(metadata) if metadata.is_dir() => Ok(()),
                Ok(_) => Err(ManifestError::new(
                    "runtime staging path must be a directory",
                )),
                Err(error) => Err(ManifestError::new(format!(
                    "could not inspect runtime staging directory: {error}"
                ))),
            }
        }
        Err(error) => Err(ManifestError::new(format!(
            "could not inspect runtime staging directory: {error}"
        ))),
    }
}

fn reject_non_regular(path: &Path) -> Result<(), ManifestError> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            Err(ManifestError::new("runtime staging path cannot be a symbolic link"))
        }
        Ok(metadata) if metadata.is_file() => Ok(()),
        Ok(_) => Err(ManifestError::new(
            "runtime staging path must be a regular file",
        )),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(ManifestError::new(format!(
            "could not inspect runtime staging path: {error}"
        ))),
    }
}

fn remove_regular_file(path: &Path) -> Result<(), ManifestError> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            Err(ManifestError::new("runtime staging path cannot be a symbolic link"))
        }
        Ok(metadata) if metadata.is_file() => fs::remove_file(path)
            .map_err(|error| ManifestError::new(format!("could not remove stale runtime artifact: {error}"))),
        Ok(_) => Err(ManifestError::new(
            "runtime staging path must be a regular file",
        )),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(ManifestError::new(format!(
            "could not inspect runtime staging path: {error}"
        ))),
    }
}

fn partial_hash(path: &Path) -> Result<(u64, Sha256), ManifestError> {
    let metadata = match fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok((0, Sha256::new())),
        Err(error) => {
            return Err(ManifestError::new(format!(
                "could not inspect runtime artifact staging file: {error}"
            )))
        }
    };
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err(ManifestError::new(
            "runtime artifact staging path must be a regular file",
        ));
    }
    let mut file = File::open(path)
        .map_err(|error| ManifestError::new(format!("could not read runtime artifact staging file: {error}")))?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0_u8; COPY_BUFFER_SIZE];
    let mut size = 0_u64;
    loop {
        let read = file
            .read(&mut buffer)
            .map_err(|_| ManifestError::new("could not hash runtime artifact staging file"))?;
        if read == 0 {
            break;
        }
        size = size.saturating_add(read as u64);
        hasher.update(&buffer[..read]);
    }
    Ok((size, hasher))
}

fn verify_existing_file(path: &Path, artifact: &Artifact) -> Result<(), ManifestError> {
    let (size, hasher) = partial_hash(path)?;
    if size != artifact.size_bytes {
        return Err(ManifestError::new("existing runtime artifact has a different size"));
    }
    let digest = hasher.finalize();
    let mut bytes = [0_u8; 32];
    bytes.copy_from_slice(&digest);
    verify_artifact_bytes(artifact, size, bytes)
}

fn promote_verified(paths: &ArtifactPaths) -> Result<(), ManifestError> {
    reject_non_regular(&paths.part)?;
    reject_non_regular(&paths.final_path)?;
    rename_atomically(&paths.part, &paths.final_path, "verified runtime artifact")
}

#[cfg(not(windows))]
fn rename_atomically(from: &Path, to: &Path, description: &str) -> Result<(), ManifestError> {
    fs::rename(from, to)
        .map_err(|error| ManifestError::new(format!("could not promote {description}: {error}")))
}

#[cfg(windows)]
fn rename_atomically(from: &Path, to: &Path, description: &str) -> Result<(), ManifestError> {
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
        return Err(ManifestError::new(format!(
            "could not promote {description}: {}",
            std::io::Error::last_os_error()
        )));
    }
    Ok(())
}

fn is_secure_resource_url(url: &Url) -> bool {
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

fn validate_content_range(
    response: &Response,
    expected_start: u64,
    expected_total: u64,
) -> Result<(), ManifestError> {
    let header = response
        .headers()
        .get(CONTENT_RANGE)
        .ok_or_else(|| ManifestError::new("runtime artifact response omitted Content-Range"))?;
    let value = header
        .to_str()
        .map_err(|_| ManifestError::new("runtime artifact Content-Range is invalid"))?;
    let Some(value) = value.strip_prefix("bytes ") else {
        return Err(ManifestError::new("runtime artifact Content-Range is invalid"));
    };
    let (range, total) = value
        .split_once('/')
        .ok_or_else(|| ManifestError::new("runtime artifact Content-Range is invalid"))?;
    let total = total
        .parse::<u64>()
        .map_err(|_| ManifestError::new("runtime artifact Content-Range is invalid"))?;
    let (start, end) = range
        .split_once('-')
        .ok_or_else(|| ManifestError::new("runtime artifact Content-Range is invalid"))?;
    let start = start
        .parse::<u64>()
        .map_err(|_| ManifestError::new("runtime artifact Content-Range is invalid"))?;
    let end = end
        .parse::<u64>()
        .map_err(|_| ManifestError::new("runtime artifact Content-Range is invalid"))?;
    if start != expected_start || end < start || total != expected_total {
        return Err(ManifestError::new("runtime artifact Content-Range does not match the manifest"));
    }
    if let Some(content_length) = response.content_length() {
        let range_length = end
            .checked_sub(start)
            .and_then(|length| length.checked_add(1))
            .ok_or_else(|| ManifestError::new("runtime artifact Content-Range is invalid"))?;
        if content_length != range_length {
            return Err(ManifestError::new(
                "runtime artifact range length does not match Content-Range",
            ));
        }
    }
    Ok(())
}

fn status_from_state(state: &PersistedState) -> ManifestStatus {
    ManifestStatus {
        phase: state.phase.clone(),
        manifest_id: Some(state.manifest_id.clone()),
        runtime_version: Some(state.runtime_version.clone()),
        total_bytes: state.total_bytes,
        downloaded_bytes: recompute_downloaded_bytes(state),
        artifacts: state
            .artifacts
            .iter()
            .map(|artifact| ManifestArtifactStatus {
                id: artifact.id.clone(),
                component: artifact.component.clone(),
                download_name: artifact.download_name.clone(),
                status: artifact.status.clone(),
                downloaded_bytes: artifact.downloaded_bytes,
                total_bytes: artifact.total_bytes,
                attempts: artifact.attempts,
                error: artifact.error.clone(),
            })
            .collect(),
        error: state.error.clone(),
    }
}

fn plan_from_manifest(verified: &VerifiedEnvelope, state: &PersistedState) -> ManifestPlan {
    let manifest = &verified.envelope.payload;
    let state_by_id = state
        .artifacts
        .iter()
        .map(|artifact| (artifact.id.as_str(), artifact))
        .collect::<std::collections::BTreeMap<_, _>>();
    ManifestPlan {
        manifest_id: manifest.manifest_id.clone(),
        app_version: manifest.release.app_version.clone(),
        runtime_version: manifest.release.runtime_version.clone(),
        channel: manifest.release.channel.clone(),
        total_bytes: state.total_bytes,
        artifacts: manifest
            .artifacts
            .iter()
            .map(|artifact| {
                let current = state_by_id.get(artifact.id.as_str());
                ManifestArtifactPlan {
                    id: artifact.id.clone(),
                    component: artifact.component.clone(),
                    version: artifact.version.clone(),
                    download_name: artifact.download_name.clone(),
                    url: artifact.url.clone(),
                    size_bytes: artifact.size_bytes,
                    sha256: artifact.sha256.clone(),
                    status: current.map_or_else(|| "pending".to_owned(), |item| item.status.clone()),
                    downloaded_bytes: current.map_or(0, |item| item.downloaded_bytes),
                    license: LicensePlan {
                        spdx_id: artifact.license.spdx_id.clone(),
                        notice_url: artifact.license.notice_url.clone(),
                    },
                    provenance: ProvenancePlan {
                        source_url: artifact.provenance.source_url.clone(),
                        source_revision: artifact.provenance.source_revision.clone(),
                        audit_status: artifact.provenance.audit_status.clone(),
                        sbom_url: artifact.provenance.sbom_url.clone(),
                        notices_url: artifact.provenance.notices_url.clone(),
                    },
                }
            })
            .collect(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn artifact_paths_reject_traversal() {
        let artifact = Artifact {
            component: "backend".to_owned(),
            download_name: "../escape.zip".to_owned(),
            id: "backend-bundle".to_owned(),
            license: super::super::manifest::License {
                notice_url: "https://example.com/license".to_owned(),
                spdx_id: "Apache-2.0".to_owned(),
            },
            provenance: super::super::manifest::Provenance {
                source_url: "https://example.com/source".to_owned(),
                source_revision: "revision".to_owned(),
                audit_status: "audited".to_owned(),
                sbom_url: "https://example.com/sbom".to_owned(),
                notices_url: "https://example.com/notices".to_owned(),
            },
            sha256: "00".repeat(32),
            size_bytes: 1,
            url: "https://example.com/backend.zip".to_owned(),
            version: "0.1.0".to_owned(),
        };
        assert!(ArtifactPaths::new(Path::new("."), "manifest", &artifact).is_err());
    }

    #[test]
    fn redirect_urls_remain_strictly_https_resources() {
        assert!(is_secure_resource_url(
            &Url::parse("https://downloads.example.com/runtime.zip").expect("valid URL")
        ));
        for value in [
            "http://downloads.example.com/runtime.zip",
            "https://downloads.example.com/",
            "https://downloads.example.com:443/runtime.zip",
            "https://user@example.com/runtime.zip",
            "https://example.invalid/runtime.zip",
        ] {
            assert!(!is_secure_resource_url(&Url::parse(value).expect("URL parses")));
        }
    }

}
