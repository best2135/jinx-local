#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod runtime;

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

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .manage(RuntimeSupervisor::default())
        .setup(|app| {
            app.state::<RuntimeSupervisor>().start(app.handle().clone());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            runtime_status,
            desktop_runtime_endpoint,
            runtime_restart
        ])
        .build(tauri::generate_context!())
        .expect("error while building Jinx desktop shell")
        .run(|app, event| {
            match event {
                RunEvent::ExitRequested { .. } | RunEvent::Exit => {
                    app.state::<RuntimeSupervisor>().shutdown();
                }
                _ => {}
            }
        });
}
