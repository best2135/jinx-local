//! Process construction and log handling for managed inference components.
//!
//! This module intentionally has no knowledge of Tauri or the signed manifest.
//! Its callers must first turn a verified manifest artifact into a staged
//! executable.  The constructors below validate that the executable remains a
//! regular file beneath that staged root before a process can be launched.

use std::{
    ffi::OsString,
    fs,
    io::{BufRead, BufReader, Read},
    path::{Component, Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex, MutexGuard},
    thread,
};

#[cfg(windows)]
use std::env;

use super::{ComponentError, ComponentName};
use super::process_job::ProcessTree;

pub(crate) const MAX_LOG_LINES: usize = 80;
pub(crate) const MAX_LOG_LINE_CHARS: usize = 500;

/// A file that was extracted from a verified runtime artifact.
///
/// `StagedFile::new` is the only constructor exposed to the parent module. It
/// requires an explicit `verified` assertion from the manifest/staging seam,
/// rejects symlinked path components, and canonicalizes the path so callers
/// cannot substitute an arbitrary global installation or a path outside the
/// staged root.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct StagedFile {
    root: PathBuf,
    path: PathBuf,
}

impl StagedFile {
    pub(crate) fn new(
        root: impl AsRef<Path>,
        path: impl AsRef<Path>,
        verified: bool,
    ) -> Result<Self, ComponentError> {
        let root = root.as_ref().to_path_buf();
        let path = path.as_ref().to_path_buf();
        if !verified {
            return Err(ComponentError::new(
                "managed component artifact has not passed verification",
            ));
        }
        let root = canonical_staged_root(&root)?;
        let path = canonical_staged_file(&root, &path)?;
        Ok(Self { root, path })
    }

    pub(crate) fn path(&self) -> &Path {
        &self.path
    }

    pub(crate) fn root(&self) -> &Path {
        &self.root
    }

    /// Re-check the path immediately before a process spawn. This closes the
    /// ordinary replace-after-staging case even though no path-based process
    /// launch can eliminate every filesystem TOCTOU window.
    pub(crate) fn verify_current(&self) -> Result<(), ComponentError> {
        let current_root = canonical_staged_root(&self.root)?;
        if current_root != self.root {
            return Err(ComponentError::new(
                "managed component staging root changed after verification",
            ));
        }
        let current_path = canonical_staged_file(&self.root, &self.path)?;
        if current_path != self.path {
            return Err(ComponentError::new(
                "managed component executable changed after verification",
            ));
        }
        Ok(())
    }
}

/// An immutable managed executable definition used to build one launch.
#[derive(Debug, Clone)]
pub(crate) struct ProcessSpec {
    pub(crate) component: ComponentName,
    pub(crate) program: StagedFile,
    pub(crate) args: Vec<OsString>,
    pub(crate) working_dir: PathBuf,
    pub(crate) environment: Vec<(OsString, OsString)>,
    /// Candidate directories for native DLL lookup. On Windows this becomes
    /// a staged-only PATH; on other platforms it is intentionally ignored.
    pub(crate) native_dll_dirs: Vec<PathBuf>,
    pub(crate) redactions: Vec<String>,
    pub(crate) port: u16,
}

impl ProcessSpec {
    pub(crate) fn command(&self) -> Result<Command, ComponentError> {
        self.program.verify_current()?;
        if !self.working_dir.is_dir() || path_has_symlink(&self.working_dir)? {
            return Err(ComponentError::new(
                "managed component working directory is not a real directory",
            ));
        }
        let working_dir = fs::canonicalize(&self.working_dir).map_err(|error| {
            ComponentError::new(format!("could not canonicalize managed working directory: {error}"))
        })?;
        if !is_same_or_descendant(self.program.root(), &working_dir) {
            return Err(ComponentError::new(
                "managed component working directory is outside the verified staging root",
            ));
        }

        let mut command = Command::new(self.program.path());
        command
            .args(&self.args)
            .current_dir(&self.working_dir)
            // Do not inherit API secrets, user PATH overrides, proxy settings,
            // or other ambient environment state into a managed child.
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        for (key, value) in &self.environment {
            if !component_environment_key_allowed(key) {
                return Err(ComponentError::new(
                    "managed component environment contains an unapproved key",
                ));
            }
            command.env(key, value);
        }
        if let Some(path) = native_dll_search_path(
            self.program.root(),
            &self.native_dll_dirs,
        )? {
            command.env("PATH", path);
        }
        Ok(command)
    }
}

/// A child process plus the immutable launch data needed by its monitor.
pub(crate) struct ManagedChild {
    pub(crate) tree: ProcessTree,
    pub(crate) spec: ProcessSpec,
}

impl ManagedChild {
    pub(crate) fn new(spec: ProcessSpec, child: Child) -> Result<Arc<Self>, ComponentError> {
        let tree = ProcessTree::attach(child).map_err(ComponentError::new)?;
        Ok(Arc::new(Self { tree, spec }))
    }

    pub(crate) fn try_wait(&self) -> Result<Option<std::process::ExitStatus>, ComponentError> {
        self.tree
            .try_wait()
            .map_err(ComponentError::new)
    }

    pub(crate) fn stop(&self) {
        self.tree.stop();
    }
}

pub(crate) type LogSink = Arc<dyn Fn(ComponentName, String) + Send + Sync + 'static>;

pub(crate) fn spawn_child(
    spec: ProcessSpec,
    sink: LogSink,
) -> Result<Arc<ManagedChild>, ComponentError> {
    let mut command = spec.command()?;
    let mut child = command
        .spawn()
        .map_err(|error| ComponentError::new(format!("could not launch managed {}: {error}", spec.component.as_str())))?;
    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let managed = ManagedChild::new(spec, child)?;

    if let Some(stdout) = stdout {
        spawn_log_reader(
            Arc::clone(&managed),
            stdout,
            "stdout",
            Arc::clone(&sink),
        );
    }
    if let Some(stderr) = stderr {
        spawn_log_reader(
            Arc::clone(&managed),
            stderr,
            "stderr",
            sink,
        );
    }
    Ok(managed)
}

fn spawn_log_reader<R>(
    managed: Arc<ManagedChild>,
    reader: R,
    stream: &'static str,
    sink: LogSink,
)
where
    R: Read + Send + 'static,
{
    let component = managed.spec.component;
    let redactions = managed.spec.redactions.clone();
    let _ = thread::Builder::new()
        .name(format!("jinx-{}-{stream}-log", component.as_str()))
        .spawn(move || {
            for line in BufReader::new(reader).lines() {
                let line = match line {
                    Ok(line) => line,
                    Err(error) => format!("log read failed: {error}"),
                };
                let line = redact_log_line(&line, &redactions);
                // The supervisor owns the bounded tail. Keeping this helper
                // side-effect free makes its redaction contract easy to test.
                sink(component, format!("[{stream}] {line}"));
            }
        });
}

/// Replace explicit secrets and common bearer/header forms before a line can
/// reach Diagnostics. The function is deliberately conservative: a false
/// positive is preferable to leaking an access token.
pub(crate) fn redact_log_line(line: &str, secrets: &[String]) -> String {
    let mut redacted = line.to_owned();
    for secret in secrets.iter().filter(|secret| !secret.is_empty()) {
        redacted = redacted.replace(secret, "[redacted]");
    }
    redact_after_marker(&redacted, "authorization: bearer ")
        .or_else(|| redact_after_marker(&redacted, "Authorization: Bearer "))
        .or_else(|| redact_after_marker(&redacted, "x-internal-secret: "))
        .or_else(|| redact_after_marker(&redacted, "X-Internal-Secret: "))
        .unwrap_or(redacted)
}

fn redact_after_marker(line: &str, marker: &str) -> Option<String> {
    let lower = line.to_ascii_lowercase();
    let marker_lower = marker.to_ascii_lowercase();
    let start = lower.find(&marker_lower)? + marker.len();
    let end = line[start..]
        .find(|character: char| character.is_ascii_whitespace() || matches!(character, ',' | ';'))
        .map_or(line.len(), |offset| start + offset);
    if end <= start {
        return None;
    }
    let mut output = String::with_capacity(line.len());
    output.push_str(&line[..start]);
    output.push_str("[redacted]");
    output.push_str(&line[end..]);
    Some(output)
}

pub(crate) fn bounded_log_line(line: &str) -> String {
    line.chars().take(MAX_LOG_LINE_CHARS).collect()
}

pub(crate) fn append_bounded_log(logs: &mut std::collections::VecDeque<String>, line: String) {
    if logs.len() >= MAX_LOG_LINES {
        logs.pop_front();
    }
    logs.push_back(bounded_log_line(&line));
}

fn native_dll_search_path(
    root: &Path,
    candidates: &[PathBuf],
) -> Result<Option<OsString>, ComponentError> {
    #[cfg(not(windows))]
    {
        let _ = (root, candidates);
        return Ok(None);
    }

    #[cfg(windows)]
    {
        let mut directories = Vec::new();
        for candidate in candidates {
            if !candidate.is_absolute() || path_has_symlink(candidate)? {
                return Err(ComponentError::new(
                    "managed native DLL directory must be an absolute, real path",
                ));
            }
            let metadata = match fs::symlink_metadata(candidate) {
                Ok(metadata) => metadata,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
                Err(error) => {
                    return Err(ComponentError::new(format!(
                        "could not inspect managed native DLL directory: {error}"
                    )))
                }
            };
            if !metadata.is_dir() {
                return Err(ComponentError::new(
                    "managed native DLL path is not a directory",
                ));
            }
            let canonical = fs::canonicalize(candidate).map_err(|error| {
                ComponentError::new(format!(
                    "could not canonicalize managed native DLL directory: {error}"
                ))
            })?;
            if !is_same_or_descendant(root, &canonical) {
                return Err(ComponentError::new(
                    "managed native DLL directory is outside the verified staging root",
                ));
            }
            if !directories.iter().any(|existing| existing == &canonical) {
                directories.push(canonical);
            }
        }
        env::join_paths(directories)
            .map(Some)
            .map_err(|_| ComponentError::new("managed native DLL path contains an invalid value"))
    }
}

fn component_environment_key_allowed(key: &OsString) -> bool {
    matches!(
        key.to_str(),
        Some("OLLAMA_HOST")
            | Some("OLLAMA_MODELS")
            | Some("PYTHONUNBUFFERED")
            | Some("PYTHONNOUSERSITE")
            | Some("COMFYUI_MODELS_DIR")
    )
}

fn canonical_staged_root(root: &Path) -> Result<PathBuf, ComponentError> {
    if !root.is_absolute() {
        return Err(ComponentError::new(
            "managed component staging root must be absolute",
        ));
    }
    if path_has_symlink(root)? {
        return Err(ComponentError::new(
            "managed component staging root cannot contain a symlink",
        ));
    }
    let metadata = fs::symlink_metadata(root).map_err(|error| {
        ComponentError::new(format!("could not inspect managed staging root: {error}"))
    })?;
    if !metadata.is_dir() {
        return Err(ComponentError::new(
            "managed component staging root must be a directory",
        ));
    }
    fs::canonicalize(root)
        .map_err(|error| ComponentError::new(format!("could not canonicalize managed staging root: {error}")))
}

fn canonical_staged_file(root: &Path, path: &Path) -> Result<PathBuf, ComponentError> {
    if !path.is_absolute() {
        return Err(ComponentError::new(
            "managed component executable must be an absolute staged path",
        ));
    }
    if path_has_symlink(path)? {
        return Err(ComponentError::new(
            "managed component executable cannot contain a symlink",
        ));
    }
    let metadata = fs::symlink_metadata(path).map_err(|error| {
        ComponentError::new(format!("could not inspect managed executable: {error}"))
    })?;
    if !metadata.is_file() {
        return Err(ComponentError::new(
            "managed component executable must be a regular file",
        ));
    }
    let canonical = fs::canonicalize(path).map_err(|error| {
        ComponentError::new(format!("could not canonicalize managed executable: {error}"))
    })?;
    if !is_descendant(root, &canonical) {
        return Err(ComponentError::new(
            "managed component executable is outside the verified staging root",
        ));
    }
    Ok(canonical)
}

pub(crate) fn validate_staged_directory(root: &Path, path: &Path) -> Result<PathBuf, ComponentError> {
    if !path.is_absolute() {
        return Err(ComponentError::new(
            "managed component directory must be an absolute staged path",
        ));
    }
    let canonical_root = canonical_staged_root(root)?;
    if path_has_symlink(path)? {
        return Err(ComponentError::new(
            "managed component directory cannot contain a symlink",
        ));
    }
    let metadata = fs::symlink_metadata(path).map_err(|error| {
        ComponentError::new(format!("could not inspect managed component directory: {error}"))
    })?;
    if !metadata.is_dir() {
        return Err(ComponentError::new(
            "managed component directory must be a directory",
        ));
    }
    let canonical = fs::canonicalize(path).map_err(|error| {
        ComponentError::new(format!("could not canonicalize managed component directory: {error}"))
    })?;
    if !is_same_or_descendant(&canonical_root, &canonical) {
        return Err(ComponentError::new(
            "managed component directory is outside the verified staging root",
        ));
    }
    Ok(canonical)
}

fn path_has_symlink(path: &Path) -> Result<bool, ComponentError> {
    let mut current = PathBuf::new();
    for component in path.components() {
        match component {
            Component::Prefix(_) | Component::RootDir => {
                current.push(Path::new(component.as_os_str()))
            }
            Component::CurDir => {}
            Component::ParentDir => {
                current.push(Path::new(component.as_os_str()));
            }
            Component::Normal(value) => current.push(Path::new(value)),
        }
        match fs::symlink_metadata(&current) {
            Ok(metadata) if metadata.file_type().is_symlink() => return Ok(true),
            Ok(_) => {}
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(false),
            Err(error) => {
                return Err(ComponentError::new(format!(
                    "could not inspect managed component path: {error}"
                )))
            }
        }
    }
    Ok(false)
}

fn is_descendant(root: &Path, path: &Path) -> bool {
    #[cfg(windows)]
    {
        let root = root.to_string_lossy().to_ascii_lowercase();
        let path = path.to_string_lossy().to_ascii_lowercase();
        if path == root {
            return false;
        }
        let Some(remainder) = path.strip_prefix(&root) else {
            return false;
        };
        remainder.starts_with('\\') || remainder.starts_with('/')
    }
    #[cfg(not(windows))]
    {
        path.strip_prefix(root).is_ok() && path != root
    }
}

fn is_same_or_descendant(root: &Path, path: &Path) -> bool {
    if root == path {
        return true;
    }
    is_descendant(root, path)
}

pub(crate) fn lock<'a, T>(mutex: &'a Mutex<T>) -> MutexGuard<'a, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}
