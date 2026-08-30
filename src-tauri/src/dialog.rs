//! Native file-dialog seams used by the desktop workspaces.
//!
//! The web application keeps its browser file-input/download fallback.  The
//! Tauri shell uses this module for the three operations that cannot be
//! expressed safely as a browser action: choosing a model folder, saving a
//! generated backup, and opening a backup for inspection.  Dialogs are shown
//! by `tauri-plugin-dialog`; backup bytes cross the bridge only as a
//! base64-encoded, non-secret archive and are never written to a webview
//! storage area.

use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
};

use base64::{engine::general_purpose::STANDARD, Engine as _};
use serde::{Deserialize, Serialize};
use tauri::Manager;
use tauri_plugin_dialog::{DialogExt, FilePath};

const BACKUP_EXTENSION: &str = "zip";
const MAX_FILENAME_BYTES: usize = 240;
// Keep the transfer bounded so a compromised webview cannot make the native
// command allocate an unbounded archive buffer.  Normal Jinx backups are much
// smaller; generated media remains optional and is still allowed to be large.
const MAX_BACKUP_BYTES: usize = 2_147_483_648;

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct SaveBackupRequest {
    pub(crate) filename: String,
    pub(crate) bytes_base64: String,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct OpenBackupResponse {
    pub(crate) filename: String,
    pub(crate) bytes_base64: String,
}

/// Open a native folder picker for the explicit model-asset import boundary.
///
/// The selected path is returned for FastAPI's existing validation.  No scan
/// happens in this command and cancellation is represented by `Ok(None)`.
#[tauri::command]
pub(crate) async fn desktop_pick_folder(app: tauri::AppHandle) -> Result<Option<String>, String> {
    let window = app
        .get_webview_window("main")
        .ok_or_else(|| "the Jinx window is unavailable".to_owned())?;
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("Choose a model folder")
        .blocking_pick_folder();
    let Some(selected) = selected else {
        return Ok(None);
    };
    let path = selected
        .into_path()
        .map_err(|_| "the selected model folder could not be read".to_owned())?;
    validate_selected_folder(&path)?;
    Ok(Some(path.to_string_lossy().into_owned()))
}

/// Show a native Save dialog and atomically write a generated Jinx backup.
///
/// Returning `false` means that the user cancelled the dialog.  The caller
/// treats that as a no-op rather than an error.  The selected path is not
/// returned to JavaScript because the UI does not need it.
#[tauri::command(rename_all = "camelCase")]
pub(crate) async fn desktop_save_backup(
    app: tauri::AppHandle,
    request: SaveBackupRequest,
) -> Result<bool, String> {
    let filename = normalize_suggested_filename(&request.filename)?;
    let window = app
        .get_webview_window("main")
        .ok_or_else(|| "the Jinx window is unavailable".to_owned())?;
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("Save Jinx backup")
        .set_file_name(&filename)
        .add_filter("Jinx Backup", &[BACKUP_EXTENSION])
        .blocking_save_file();
    let Some(selected) = selected else {
        return Ok(false);
    };
    let path = selected_backup_save_path(selected)?;
    let bytes = STANDARD
        .decode(request.bytes_base64.as_bytes())
        .map_err(|_| "the backup data was invalid".to_owned())?;
    if bytes.len() > MAX_BACKUP_BYTES {
        return Err("the backup is too large for the native save dialog".to_owned());
    }
    write_backup_atomically(&path, &bytes)?;
    Ok(true)
}

/// Show a native Open dialog and return the selected backup bytes.
///
/// The dialog only exposes `.zip` files.  Cancellation is `Ok(None)` and does
/// not clear an already reviewed backup in the caller until it explicitly
/// chooses another file.
#[tauri::command]
pub(crate) async fn desktop_open_backup(
    app: tauri::AppHandle,
) -> Result<Option<OpenBackupResponse>, String> {
    let window = app
        .get_webview_window("main")
        .ok_or_else(|| "the Jinx window is unavailable".to_owned())?;
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("Open Jinx backup")
        .add_filter("Jinx Backup", &[BACKUP_EXTENSION])
        .blocking_pick_file();
    let Some(selected) = selected else {
        return Ok(None);
    };
    let path = selected_backup_open_path(selected)?;
    let size = fs::metadata(&path)
        .map_err(|_| "the selected backup could not be read".to_owned())?
        .len();
    if size > MAX_BACKUP_BYTES as u64 {
        return Err("the selected backup is too large to review".to_owned());
    }
    let mut file =
        File::open(&path).map_err(|_| "the selected backup could not be read".to_owned())?;
    let mut bytes = Vec::with_capacity(size as usize);
    file.read_to_end(&mut bytes)
        .map_err(|_| "the selected backup could not be read".to_owned())?;
    let filename = path
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| "the selected backup filename is invalid".to_owned())?
        .to_owned();
    Ok(Some(OpenBackupResponse {
        filename,
        bytes_base64: STANDARD.encode(bytes),
    }))
}

fn validate_selected_folder(path: &Path) -> Result<(), String> {
    if !path.is_absolute() {
        return Err("the selected model folder must be an absolute path".to_owned());
    }
    let metadata = fs::symlink_metadata(path)
        .map_err(|_| "the selected model folder could not be read".to_owned())?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err("the selected model path must be a real folder".to_owned());
    }
    Ok(())
}

fn normalize_suggested_filename(filename: &str) -> Result<String, String> {
    let trimmed = filename.trim();
    if trimmed.is_empty() || trimmed.len() > MAX_FILENAME_BYTES {
        return Err("the backup filename is invalid".to_owned());
    }
    if trimmed == "."
        || trimmed == ".."
        || trimmed.contains('/')
        || trimmed.contains('\\')
        || trimmed.contains('\0')
    {
        return Err("the backup filename is invalid".to_owned());
    }
    let mut path = PathBuf::from(trimmed);
    match path.extension().and_then(|extension| extension.to_str()) {
        Some(extension) if extension.eq_ignore_ascii_case(BACKUP_EXTENSION) => {}
        None => {
            path.set_extension(BACKUP_EXTENSION);
        }
        _ => return Err("the backup filename must use the .zip extension".to_owned()),
    }
    path.file_name()
        .and_then(|name| name.to_str())
        .map(str::to_owned)
        .ok_or_else(|| "the backup filename is invalid".to_owned())
}

fn selected_path(file_path: FilePath) -> Result<PathBuf, String> {
    let path = file_path
        .into_path()
        .map_err(|_| "the selected path could not be read".to_owned())?;
    if !path.is_absolute() {
        return Err("the selected path must be absolute".to_owned());
    }
    Ok(path)
}

fn selected_backup_save_path(file_path: FilePath) -> Result<PathBuf, String> {
    let mut path = selected_path(file_path)?;
    let filename = path
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| "the backup filename is invalid".to_owned())?;
    let normalized = normalize_suggested_filename(filename)?;
    if normalized != filename {
        path.set_file_name(normalized);
    }
    validate_backup_destination(&path)?;
    Ok(path)
}

fn selected_backup_open_path(file_path: FilePath) -> Result<PathBuf, String> {
    let path = selected_path(file_path)?;
    let extension_is_zip = path
        .extension()
        .and_then(|extension| extension.to_str())
        .is_some_and(|extension| extension.eq_ignore_ascii_case(BACKUP_EXTENSION));
    if !extension_is_zip {
        return Err("choose a Jinx backup with a .zip extension".to_owned());
    }
    let metadata = fs::symlink_metadata(&path)
        .map_err(|_| "the selected backup could not be read".to_owned())?;
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err("the selected backup is not a regular file".to_owned());
    }
    Ok(path)
}

fn validate_backup_destination(path: &Path) -> Result<(), String> {
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .ok_or_else(|| "the backup destination is invalid".to_owned())?;
    let parent_metadata = fs::symlink_metadata(parent)
        .map_err(|_| "the backup destination folder could not be read".to_owned())?;
    if !parent_metadata.is_dir() {
        return Err("the backup destination is not a folder".to_owned());
    }
    if let Ok(metadata) = fs::symlink_metadata(path) {
        if metadata.file_type().is_symlink() || !metadata.is_file() {
            return Err("the backup destination is not a regular file".to_owned());
        }
    }
    Ok(())
}

fn write_backup_atomically(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let filename = path
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| "the backup destination is invalid".to_owned())?;
    let temporary = path.with_file_name(format!(".{filename}.jinx-{}.part", std::process::id()));
    let result = (|| {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temporary)
            .map_err(|_| "could not stage the backup".to_owned())?;
        file.write_all(bytes)
            .and_then(|_| file.sync_all())
            .map_err(|_| "could not write the backup".to_owned())?;
        drop(file);
        if path.exists() {
            fs::remove_file(path).map_err(|_| "could not replace the backup".to_owned())?;
        }
        fs::rename(&temporary, path).map_err(|_| "could not finish saving the backup".to_owned())
    })();
    if result.is_err() {
        let _ = fs::remove_file(&temporary);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::{normalize_suggested_filename, BACKUP_EXTENSION};

    #[test]
    fn normalizes_extension_without_accepting_path_components() {
        assert_eq!(
            normalize_suggested_filename("jinx-backup"),
            Ok(format!("jinx-backup.{BACKUP_EXTENSION}"))
        );
        assert_eq!(
            normalize_suggested_filename("JINX-BACKUP.ZIP"),
            Ok("JINX-BACKUP.ZIP".to_owned())
        );
        assert!(normalize_suggested_filename("../outside.zip").is_err());
        assert!(normalize_suggested_filename("backup.tar").is_err());
    }

    #[test]
    fn rejects_empty_or_oversized_names() {
        assert!(normalize_suggested_filename("").is_err());
        assert!(normalize_suggested_filename(&"a".repeat(241)).is_err());
    }
}
