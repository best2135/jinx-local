#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod runtime;
mod manifest;
mod manifest_download;

use manifest_download::{ManifestManager, ManifestPlan, ManifestStatus};
use runtime::{RuntimeEndpoint, RuntimeStatus, RuntimeSupervisor};
use tauri::{Manager, RunEvent, State};

#[tauri::command]
fn runtime_status(supervisor: State<'_, RuntimeSupervisor>) -> RuntimeStatus {
    supervisor.status()
}

/// The only desktop-owned way for the future handshake adapter to obtain the
/// ephemeral loopback endpoint. The handshake worker owns the HTTP contract;
/// this command only exposes the in-memory transport credentials it needs.
#[tauri::command]
fn desktop_runtime_endpoint(
    supervisor: State<'_, RuntimeSupervisor>,
) -> Result<RuntimeEndpoint, String> {
    supervisor.endpoint()
}

#[tauri::command]
fn runtime_restart(
    app: tauri::AppHandle,
    supervisor: State<'_, RuntimeSupervisor>,
) -> Result<(), String> {
    supervisor.restart(app);
    Ok(())
}

#[tauri::command]
fn runtime_manifest_plan(
    app: tauri::AppHandle,
    manager: State<'_, ManifestManager>,
) -> Result<ManifestPlan, String> {
    manager.plan(&app)
}

#[tauri::command]
fn runtime_manifest_status(
    app: tauri::AppHandle,
    manager: State<'_, ManifestManager>,
) -> ManifestStatus {
    manager.status(&app)
}

#[tauri::command]
fn runtime_manifest_start(
    app: tauri::AppHandle,
    manager: State<'_, ManifestManager>,
) -> Result<(), String> {
    manager.start(app)
}

#[tauri::command]
fn runtime_manifest_cancel(manager: State<'_, ManifestManager>) -> Result<(), String> {
    manager.cancel();
    Ok(())
}

#[tauri::command]
fn runtime_manifest_repair(
    app: tauri::AppHandle,
    manager: State<'_, ManifestManager>,
) -> Result<(), String> {
    manager.repair(&app)
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .manage(RuntimeSupervisor::default())
        .manage(ManifestManager::default())
        .setup(|app| {
            app.state::<RuntimeSupervisor>().start(app.handle().clone());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            runtime_status,
            desktop_runtime_endpoint,
            runtime_restart,
            runtime_manifest_plan,
            runtime_manifest_status,
            runtime_manifest_start,
            runtime_manifest_cancel,
            runtime_manifest_repair
        ])
        .build(tauri::generate_context!())
        .expect("error while building Jinx desktop shell")
        .run(|app, event| {
            match event {
                RunEvent::ExitRequested { .. } | RunEvent::Exit => {
                    app.state::<RuntimeSupervisor>().shutdown();
                    app.state::<ManifestManager>().cancel();
                }
                _ => {}
            }
        });
}
