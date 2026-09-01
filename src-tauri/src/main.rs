#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    fs,
    path::PathBuf,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc,
    },
    thread,
};

mod components;
pub(crate) mod credentials;
mod dialog;
mod manifest;
mod manifest_download;
mod native_diagnostics;
mod onboarding;
mod runtime;
mod update;

use components::{ComponentSupervisor, ComponentsStatus, StagedRuntime};
use manifest_download::{ManifestManager, ManifestPlan, ManifestStatus};
use native_diagnostics::{
    NativeDiagnosticsCollector, NativeDiagnosticsInput, NativeDiagnosticsSnapshot,
};
use onboarding::{
    validate_library, LibraryValidation, OnboardingManager, OnboardingState, PreflightReport,
    StarterModelStatus,
};
use runtime::{RuntimeEndpoint, RuntimeStatus, RuntimeSupervisor};
use tauri::{Emitter, Manager, RunEvent, State};
use update::{
    UpdateActivityRequest, UpdateChannelRequest, UpdateManager, UpdatePlan, UpdatePlanRequest,
    UpdateRollbackRequest, UpdateStatus,
};

#[derive(Clone)]
struct LifecycleGate {
    generation: Arc<AtomicU64>,
}

impl Default for LifecycleGate {
    fn default() -> Self {
        Self {
            generation: Arc::new(AtomicU64::new(0)),
        }
    }
}

impl LifecycleGate {
    fn begin(&self) -> u64 {
        self.generation.fetch_add(1, Ordering::AcqRel) + 1
    }

    fn cancel(&self) {
        self.generation.fetch_add(1, Ordering::AcqRel);
    }

    fn active(&self, generation: u64) -> bool {
        self.generation.load(Ordering::Acquire) == generation
    }
}

#[tauri::command]
fn runtime_status(supervisor: State<'_, RuntimeSupervisor>) -> RuntimeStatus {
    supervisor.status()
}

#[tauri::command]
fn components_status(supervisor: State<'_, ComponentSupervisor>) -> ComponentsStatus {
    supervisor.status()
}

#[tauri::command]
fn native_diagnostics_snapshot(
    app: tauri::AppHandle,
    runtime: State<'_, RuntimeSupervisor>,
    components: State<'_, ComponentSupervisor>,
    updater: State<'_, UpdateManager>,
) -> NativeDiagnosticsSnapshot {
    collect_native_diagnostics(&app, &runtime, &components, &updater)
}

#[tauri::command]
fn desktop_save_support_bundle(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    runtime: State<'_, RuntimeSupervisor>,
    components: State<'_, ComponentSupervisor>,
    updater: State<'_, UpdateManager>,
) -> Result<bool, String> {
    if window.label() != "main" {
        return Err("support bundles can only be saved from the main Jinx window".to_owned());
    }
    let snapshot = collect_native_diagnostics(&app, &runtime, &components, &updater);
    native_diagnostics::save_support_bundle(&app, &window, &snapshot)
}

fn collect_native_diagnostics(
    app: &tauri::AppHandle,
    runtime: &RuntimeSupervisor,
    components: &ComponentSupervisor,
    updater: &UpdateManager,
) -> NativeDiagnosticsSnapshot {
    let update_status = updater.status(app);
    let runtime_status = runtime.status();
    let component_status = components.status();
    NativeDiagnosticsCollector.collect(NativeDiagnosticsInput::from_statuses(
        diagnostics_timestamp(),
        env!("CARGO_PKG_VERSION"),
        Some(update_status.current_runtime_manifest_version.clone()),
        &runtime_status,
        &component_status,
        &update_status,
    ))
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
fn runtime_restart(app: tauri::AppHandle) -> Result<(), String> {
    stop_lifecycle(&app);
    start_lifecycle(app);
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

#[tauri::command]
fn onboarding_state(
    manager: State<'_, OnboardingManager>,
    app: tauri::AppHandle,
) -> Result<OnboardingState, String> {
    manager.state(&app)
}

#[tauri::command]
fn onboarding_set_stage(
    manager: State<'_, OnboardingManager>,
    app: tauri::AppHandle,
    stage: String,
) -> Result<OnboardingState, String> {
    manager.set_stage(&app, stage)
}

#[tauri::command]
fn onboarding_validate_library(
    app: tauri::AppHandle,
    path: String,
) -> Result<LibraryValidation, String> {
    validate_library(&app, path)
}

#[tauri::command]
fn onboarding_set_library(
    manager: State<'_, OnboardingManager>,
    app: tauri::AppHandle,
    path: String,
) -> Result<(OnboardingState, LibraryValidation), String> {
    manager.set_library(&app, path)
}

#[tauri::command(rename_all = "camelCase")]
fn onboarding_preflight(
    manager: State<'_, OnboardingManager>,
    app: tauri::AppHandle,
    library_path: Option<String>,
) -> Result<PreflightReport, String> {
    manager.preflight(&app, library_path)
}

#[tauri::command]
fn onboarding_starter_model_status() -> StarterModelStatus {
    onboarding::starter_model_status()
}

#[tauri::command(rename_all = "camelCase")]
fn onboarding_record_starter_model(
    manager: State<'_, OnboardingManager>,
    app: tauri::AppHandle,
    model_key: String,
    first_chat_session_id: Option<String>,
    complete: Option<bool>,
) -> Result<OnboardingState, String> {
    manager.record_starter_model(&app, model_key, first_chat_session_id, complete)
}

#[tauri::command(rename_all = "camelCase")]
fn onboarding_set_starter_download_job(
    manager: State<'_, OnboardingManager>,
    app: tauri::AppHandle,
    job_id: String,
    model_key: String,
) -> Result<OnboardingState, String> {
    manager.set_starter_download_job(&app, job_id, model_key)
}

#[tauri::command]
fn update_status(app: tauri::AppHandle, manager: State<'_, UpdateManager>) -> UpdateStatus {
    manager.status(&app)
}

#[tauri::command]
fn update_check(
    app: tauri::AppHandle,
    manager: State<'_, UpdateManager>,
) -> Result<UpdateStatus, String> {
    manager.check(&app)
}

#[tauri::command(rename_all = "camelCase")]
fn update_plan(
    app: tauri::AppHandle,
    manager: State<'_, UpdateManager>,
    request: Option<UpdatePlanRequest>,
) -> Result<UpdatePlan, String> {
    manager.plan(&app, request)
}

#[tauri::command(rename_all = "camelCase")]
fn update_set_channel(
    app: tauri::AppHandle,
    manager: State<'_, UpdateManager>,
    request: UpdateChannelRequest,
) -> Result<UpdateStatus, String> {
    manager.set_channel(&app, request)
}

#[tauri::command(rename_all = "camelCase")]
fn update_set_activity(
    app: tauri::AppHandle,
    manager: State<'_, UpdateManager>,
    request: UpdateActivityRequest,
) -> Result<UpdateStatus, String> {
    manager.set_activity(&app, request)
}

#[tauri::command(rename_all = "camelCase")]
fn update_stage(
    app: tauri::AppHandle,
    manager: State<'_, UpdateManager>,
    request: Option<UpdatePlanRequest>,
) -> Result<(), String> {
    manager.stage(app, request)
}

#[tauri::command]
fn update_cancel(manager: State<'_, UpdateManager>) -> Result<(), String> {
    manager.cancel();
    Ok(())
}

#[tauri::command]
fn update_apply_on_restart(
    app: tauri::AppHandle,
    manager: State<'_, UpdateManager>,
) -> Result<UpdateStatus, String> {
    manager.apply_on_restart(&app)
}

#[tauri::command(rename_all = "camelCase")]
fn update_rollback(
    app: tauri::AppHandle,
    manager: State<'_, UpdateManager>,
    request: UpdateRollbackRequest,
) -> Result<UpdatePlan, String> {
    manager.rollback(&app, request)
}

fn unavailable_runtime() -> StagedRuntime {
    StagedRuntime::new(None, None, Default::default())
}

fn publish_components(app: &tauri::AppHandle, supervisor: &ComponentSupervisor) {
    let _ = app.emit("components-status", supervisor.status());
}

fn fail_lifecycle(
    runtime: &RuntimeSupervisor,
    components: &ComponentSupervisor,
    app: &tauri::AppHandle,
    error: String,
) {
    let _ = components.start(unavailable_runtime());
    publish_components(app, components);
    let _ = runtime.fail_startup_if_idle(app, error);
}

fn model_storage_root(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    let root = app
        .path()
        .app_data_dir()
        .map_err(|error| format!("could not locate Jinx application data: {error}"))?
        .join("models");
    fs::create_dir_all(&root)
        .map_err(|error| format!("could not create managed model storage: {error}"))?;
    let metadata = fs::symlink_metadata(&root)
        .map_err(|error| format!("could not inspect managed model storage: {error}"))?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err("managed model storage must be a real directory".to_owned());
    }
    fs::canonicalize(&root)
        .map_err(|error| format!("could not canonicalize managed model storage: {error}"))
}

/// Start the shell's native lifecycle on a worker so the window is available
/// while manifest extraction and component health probes run. Every failure
/// leaves Diagnostics-visible unavailable component state and keeps the shell
/// open for onboarding repair.
fn start_lifecycle(app: tauri::AppHandle) {
    let gate = app.state::<LifecycleGate>().inner().clone();
    let generation = gate.begin();
    let runtime = app.state::<RuntimeSupervisor>().inner().clone();
    let components = app.state::<ComponentSupervisor>().inner().clone();
    let manifest = app.state::<ManifestManager>().inner().clone();
    let onboarding = app.state::<OnboardingManager>().inner().clone();
    let updater = app.state::<UpdateManager>().inner().clone();
    let worker_app = app.clone();
    let thread_runtime = runtime.clone();
    let thread_gate = gate.clone();
    let thread_result = thread::Builder::new()
        .name("jinx-native-lifecycle".to_owned())
        .spawn(move || {
            let library_path = match onboarding.canonical_library_path(&worker_app) {
                Ok(path) => path,
                Err(error) => {
                    if thread_gate.active(generation) {
                        fail_lifecycle(&runtime, &components, &worker_app, error);
                    }
                    return;
                }
            };
            let verified = match manifest.runtime_paths(&worker_app) {
                Ok(paths) => paths,
                Err(error) => {
                    if thread_gate.active(generation) {
                        fail_lifecycle(&runtime, &components, &worker_app, error);
                    }
                    return;
                }
            };
            let models_root = match model_storage_root(&worker_app) {
                Ok(path) => path,
                Err(error) => {
                    if thread_gate.active(generation) {
                        fail_lifecycle(&runtime, &components, &worker_app, error);
                    }
                    return;
                }
            };
            let catalog = match updater.catalog_runtime_config(&worker_app) {
                Ok(config) => config,
                Err(error) => {
                    if thread_gate.active(generation) {
                        fail_lifecycle(&runtime, &components, &worker_app, error);
                    }
                    return;
                }
            };
            let (launch, staged) = match runtime::RuntimeLaunch::from_verified(
                verified,
                components.clone(),
                library_path,
                models_root,
                catalog,
            ) {
                Ok(value) => value,
                Err(error) => {
                    if thread_gate.active(generation) {
                        fail_lifecycle(&runtime, &components, &worker_app, error);
                    }
                    return;
                }
            };

            if !thread_gate.active(generation) {
                return;
            }

            // A chat-beta manifest may omit ComfyUI, in which case the
            // runtime launch profile leaves its endpoint at the
            // loopback-unavailable sentinel and FastAPI reports Image/Video
            // as unavailable. Full manifests still launch both managed
            // components. If a staged component does fail, the supervisor
            // retains its logs and still lets FastAPI start with a bounded
            // capability degradation rather than falling back to a global
            // service.
            let (component_generation, _) = components.start_for_lifecycle(staged);
            publish_components(&worker_app, &components);
            if !thread_gate.active(generation) {
                if let Some(component_generation) = component_generation {
                    components.shutdown_if_generation(component_generation);
                }
                return;
            }
            let runtime_generation = runtime.start_for_lifecycle(worker_app, launch);
            if !thread_gate.active(generation) {
                if let Some(component_generation) = component_generation {
                    components.shutdown_if_generation(component_generation);
                }
                if let Some(runtime_generation) = runtime_generation {
                    runtime.shutdown_if_generation(runtime_generation);
                }
            }
        });
    if thread_result.is_err() {
        if gate.active(generation) {
            let _ = thread_runtime.fail_startup_if_idle(
                &app,
                "could not start the native lifecycle worker".to_owned(),
            );
        }
    }
}

fn diagnostics_timestamp() -> String {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_secs().to_string())
        .unwrap_or_else(|_| "0".to_owned())
}

/// Stop GPU-owning components before FastAPI and before the Tauri process
/// exits. This ordering is shared by explicit restart and window shutdown.
fn stop_lifecycle(app: &tauri::AppHandle) {
    app.state::<LifecycleGate>().inner().cancel();
    let components = app.state::<ComponentSupervisor>().inner().clone();
    components.shutdown();
    publish_components(app, &components);
    app.state::<RuntimeSupervisor>().shutdown();
    app.state::<ManifestManager>().cancel();
    app.state::<UpdateManager>().cancel();
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .manage(LifecycleGate::default())
        .manage(RuntimeSupervisor::default())
        .manage(ComponentSupervisor::default())
        .manage(ManifestManager::default())
        .manage(OnboardingManager::default())
        .manage(UpdateManager::default())
        .setup(|app| {
            if let Ok(true) = app
                .state::<UpdateManager>()
                .resume_pending_on_startup(&app.handle())
            {
                app.handle().exit(0);
                return Ok(());
            }
            start_lifecycle(app.handle().clone());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            runtime_status,
            components_status,
            native_diagnostics_snapshot,
            desktop_save_support_bundle,
            desktop_runtime_endpoint,
            runtime_restart,
            runtime_manifest_plan,
            runtime_manifest_status,
            runtime_manifest_start,
            runtime_manifest_cancel,
            runtime_manifest_repair,
            onboarding_state,
            onboarding_set_stage,
            onboarding_validate_library,
            onboarding_set_library,
            onboarding_preflight,
            onboarding_starter_model_status,
            onboarding_record_starter_model,
            onboarding_set_starter_download_job,
            update_status,
            update_check,
            update_plan,
            update_set_channel,
            update_set_activity,
            update_stage,
            update_cancel,
            update_apply_on_restart,
            update_rollback,
            dialog::desktop_pick_folder,
            dialog::desktop_save_backup,
            dialog::desktop_open_backup,
            credentials::credential_store,
            credentials::credential_delete,
            credentials::credential_list_metadata
        ])
        .build(tauri::generate_context!())
        .expect("error while building Jinx desktop shell")
        .run(|app, event| match event {
            RunEvent::ExitRequested { .. } | RunEvent::Exit => {
                stop_lifecycle(app);
            }
            _ => {}
        });
}
