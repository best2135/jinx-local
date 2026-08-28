import { open } from "@tauri-apps/plugin-dialog";
import {
  ArrowRight,
  Check,
  CircleAlert,
  CircleDot,
  Download,
  FolderOpen,
  HardDrive,
  Laptop,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
  Wifi,
  Wrench,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

type ShellState = "starting" | "ready" | "degraded" | "incompatible" | "failed";
type Stage = "welcome" | "preflight" | "library" | "runtime" | "starter" | "workspace";
type View = Stage | "diagnostics";
type CheckStatus = "ready" | "attention" | "unavailable" | "pending";

interface TauriBridge {
  core?: {
    invoke<T>(command: string, args?: Record<string, unknown>): Promise<T>;
  };
  event?: {
    listen<T>(event: string, handler: (event: { payload: T }) => void): Promise<() => void>;
  };
}

declare global {
  interface Window {
    __TAURI__?: TauriBridge;
  }
}

interface RuntimeStatus {
  phase: "starting" | "ready" | "error" | "stopped" | string;
  port: number | null;
  baseUrl: string | null;
  restartAttempts: number;
  error: string | null;
  logTail: string[];
}

interface RuntimeEndpoint {
  baseUrl: string;
  accessToken: string;
}

interface ComponentHealth {
  status: "healthy" | "degraded" | "unavailable";
  detail: string | null;
}

interface CapabilitySupport {
  status: "supported" | "limited" | "unavailable";
  reason: string | null;
}

interface HandshakeSnapshot {
  state: "ready" | "degraded";
  apiVersion: string;
  runtimeManifestVersion: string;
  components: Record<"api" | "ollama" | "comfyui", ComponentHealth>;
  capabilities: Record<"chat" | "image" | "video", CapabilitySupport>;
}

interface OnboardingState {
  version: number;
  stage: Stage;
  libraryPath: string | null;
  preflightCompleted: boolean;
}

interface LibraryValidation {
  valid: boolean;
  path: string;
  status: string;
  detail: string;
}

interface PreflightCheck {
  status: CheckStatus;
  detail: string;
  value: string | null;
}

interface PreflightReport {
  overall: "ready" | "attention" | "unsupported" | string;
  selectedLibrary: string | null;
  platform: PreflightCheck;
  architecture: PreflightCheck;
  windowsBuild: PreflightCheck;
  nvidiaDriver: PreflightCheck;
  disk: PreflightCheck;
  network: PreflightCheck;
}

interface StarterModelStatus {
  status: "pending" | "installed" | "unavailable" | string;
  capability: "chat" | string;
  installed: boolean;
  modelId: string | null;
  detail: string;
}

interface ManifestPlan {
  manifestId: string;
  appVersion: string;
  runtimeVersion: string;
  channel: string;
  totalBytes: number;
  artifacts: ManifestArtifactPlan[];
}

interface ManifestArtifactPlan {
  id: string;
  component: string;
  version: string;
  downloadName: string;
  url: string;
  sizeBytes: number;
  sha256: string;
  status: string;
  downloadedBytes: number;
  license: { spdxId: string; noticeUrl: string };
  provenance: { sourceUrl: string; sourceRevision: string; auditStatus: string; sbomUrl: string; noticesUrl: string };
}

interface ManifestStatus {
  phase: "idle" | "pending" | "downloading" | "cancelled" | "complete" | "error" | string;
  manifestId: string | null;
  runtimeVersion: string | null;
  totalBytes: number;
  downloadedBytes: number;
  artifacts: ManifestArtifactStatus[];
  error: string | null;
}

interface ManifestArtifactStatus {
  id: string;
  component: string;
  downloadName: string;
  status: string;
  downloadedBytes: number;
  totalBytes: number;
  attempts: number;
  error: string | null;
}

interface StartupProblem {
  kind: "incompatible" | "failed";
  message: string;
}

const DEFAULT_ONBOARDING: OnboardingState = {
  version: 1,
  stage: "welcome",
  libraryPath: null,
  preflightCompleted: false,
};

const STAGE_ORDER: Stage[] = ["welcome", "preflight", "library", "runtime", "starter", "workspace"];
const STAGE_LABELS: Record<Stage, string> = {
  welcome: "Welcome",
  preflight: "Check this PC",
  library: "Choose Library",
  runtime: "Prepare runtime",
  starter: "Choose a first model",
  workspace: "Open workspace",
};

const SHELL_LABELS: Record<ShellState, string> = {
  starting: "Starting local runtime",
  ready: "Local runtime ready",
  degraded: "Local runtime with limits",
  incompatible: "Runtime needs an update",
  failed: "Runtime needs attention",
};

const COMPONENT_NAMES = ["api", "ollama", "comfyui"] as const;
const CAPABILITY_NAMES = ["chat", "image", "video"] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function safeMessage(value: unknown, secret = ""): string {
  const message = value instanceof Error ? value.message : typeof value === "string" ? value : "The desktop operation failed.";
  return (secret ? message.split(secret).join("[redacted]") : message).slice(0, 240);
}

function invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const bridge = window.__TAURI__;
  if (!bridge?.core?.invoke) {
    return Promise.reject(new Error("The Jinx desktop bridge is unavailable. Open this page from the desktop app."));
  }
  return bridge.core.invoke<T>(command, args);
}

function stageToView(stage: Stage): View {
  return stage;
}

function statusIcon(status: string): ReactNode {
  if (status === "ready" || status === "healthy" || status === "supported" || status === "complete" || status === "installed") {
    return <Check size={16} strokeWidth={2.4} aria-hidden="true" />;
  }
  if (status === "attention" || status === "degraded" || status === "limited" || status === "error" || status === "unavailable") {
    return <CircleAlert size={16} aria-hidden="true" />;
  }
  if (status === "cancelled") {
    return <X size={16} aria-hidden="true" />;
  }
  return <CircleDot size={16} aria-hidden="true" />;
}

function CheckRow({ label, check }: { label: string; check: PreflightCheck }): ReactNode {
  return (
    <div className="check-row">
      <span className={`status-mark ${check.status}`}>{statusIcon(check.status)}</span>
      <span className="check-copy">
        <span className="check-label">{label}</span>
        <span className="check-detail">{check.detail}</span>
      </span>
      {check.value ? <span className="check-value">{check.value}</span> : null}
    </div>
  );
}

function ShellStatus({
  state,
  detail,
  onDiagnostics,
}: {
  state: ShellState;
  detail: string;
  onDiagnostics: () => void;
}): ReactNode {
  return (
    <div className={`shell-status ${state}`} role="status" aria-live="polite">
      <span className="status-mark shell-status-mark">{state === "starting" ? <LoaderCircle className="spin" size={16} /> : statusIcon(state)}</span>
      <span className="shell-status-copy">
        <strong>{SHELL_LABELS[state]}</strong>
        <span>{detail}</span>
      </span>
      <button className="text-button" type="button" onClick={onDiagnostics}>
        Diagnostics
      </button>
    </div>
  );
}

function ProgressRail({ view, onboarding }: { view: View; onboarding: OnboardingState }): ReactNode {
  const currentIndex = view === "diagnostics" ? STAGE_ORDER.indexOf(onboarding.stage) : STAGE_ORDER.indexOf(view);
  return (
    <div className="progress-rail">
      <p className="eyebrow">Setup path</p>
      <ol>
        {STAGE_ORDER.slice(0, -1).map((stage, index) => {
          const completed = index < currentIndex || (stage === "workspace" && onboarding.stage === "workspace");
          const current = view === stage;
          return (
            <li className={`${current ? "current" : ""} ${completed ? "completed" : ""}`} key={stage}>
              <span className="rail-index">{completed ? <Check size={13} /> : index + 1}</span>
              <span>{STAGE_LABELS[stage]}</span>
            </li>
          );
        })}
      </ol>
      <div className="rail-note">
        <LockKeyhole size={15} aria-hidden="true" />
        <span>Inference stays on this PC. Tokens exist only while the app is running.</span>
      </div>
    </div>
  );
}

function App() {
  const [onboarding, setOnboarding] = useState<OnboardingState>(DEFAULT_ONBOARDING);
  const [view, setView] = useState<View>("welcome");
  const [shellState, setShellState] = useState<ShellState>("starting");
  const [shellDetail, setShellDetail] = useState("Checking the managed runtime.");
  const [runtimeStatus, setRuntimeStatus] = useState<RuntimeStatus | null>(null);
  const [handshake, setHandshake] = useState<HandshakeSnapshot | null>(null);
  const [startupProblem, setStartupProblem] = useState<StartupProblem | null>(null);
  const [preflight, setPreflight] = useState<PreflightReport | null>(null);
  const [libraryPath, setLibraryPath] = useState("");
  const [libraryValidation, setLibraryValidation] = useState<LibraryValidation | null>(null);
  const [starter, setStarter] = useState<StarterModelStatus | null>(null);
  const [manifestPlan, setManifestPlan] = useState<ManifestPlan | null>(null);
  const [manifestStatus, setManifestStatus] = useState<ManifestStatus | null>(null);
  const [manifestError, setManifestError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const handshakeInFlight = useRef(false);
  const mounted = useRef(true);

  const perform = useCallback(async (action: string, task: () => Promise<void>) => {
    setBusyAction(action);
    setError(null);
    try {
      await task();
    } catch (cause) {
      if (mounted.current) setError(safeMessage(cause));
    } finally {
      if (mounted.current) setBusyAction(null);
    }
  }, []);

  const checkHandshake = useCallback(async () => {
    if (handshakeInFlight.current) return;
    handshakeInFlight.current = true;
    let secret = "";
    try {
      const endpoint = await invoke<RuntimeEndpoint>("desktop_runtime_endpoint");
      validateEndpoint(endpoint);
      secret = endpoint.accessToken;
      const response = await fetch(`${endpoint.baseUrl}/desktop/handshake/v1`, {
        headers: { "X-Internal-Secret": secret },
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`The local runtime returned HTTP ${response.status}.`);
      const payload: unknown = await response.json();
      const checked = validateHandshake(payload, secret);
      if (!mounted.current) return;
      setHandshake(checked);
      setStartupProblem(null);
      if (checked.state === "ready") {
        setShellState("ready");
        setShellDetail("The authenticated runtime is ready on this machine.");
      } else {
        setShellState("degraded");
        setShellDetail("The runtime is compatible, but one or more capabilities need attention.");
      }
    } catch (cause) {
      if (!mounted.current) return;
      const problem = isStartupProblem(cause) ? cause : { kind: "failed" as const, message: safeMessage(cause, secret) };
      setHandshake(null);
      setStartupProblem(problem);
      setShellState(problem.kind);
      setShellDetail(problem.message);
    } finally {
      handshakeInFlight.current = false;
    }
  }, []);

  // Keep this callback stable so the event subscription is installed once,
  // while the in-flight guard avoids duplicate checks for the initial event.
  const applyRuntime = useCallback((next: RuntimeStatus) => {
    if (!mounted.current) return;
    setRuntimeStatus(next);
    if (next.phase === "error") {
      setShellState("failed");
      setShellDetail("The managed FastAPI process stopped. Review diagnostics and retry once.");
      setStartupProblem({ kind: "failed", message: safeMessage(next.error ?? "The managed runtime stopped.") });
    } else if (next.phase === "ready") {
      setShellState("starting");
      setShellDetail("Runtime is listening. Checking its authenticated contract.");
      void checkHandshake();
    } else {
      setHandshake(null);
      setStartupProblem(null);
      setShellState("starting");
      setShellDetail("Starting the managed runtime. This usually takes a few seconds.");
    }
  }, [checkHandshake]);

  const refreshRuntime = useCallback(async () => {
    const next = await invoke<RuntimeStatus>("runtime_status");
    applyRuntime(next);
  }, [applyRuntime]);

  useEffect(() => {
    mounted.current = true;
    const unlisteners: Array<() => void> = [];
    const listen = async <T,>(event: string, handler: (payload: T) => void) => {
      const eventApi = window.__TAURI__?.event;
      if (!eventApi) return;
      try {
        const unlisten = await eventApi.listen<T>(event, ({ payload }) => handler(payload));
        if (mounted.current) unlisteners.push(unlisten);
        else unlisten();
      } catch {
        // Event subscriptions are an optimization; command polling and retry
        // remain the authoritative path when a webview denies the listener.
      }
    };

    void (async () => {
      try {
        const state = await invoke<OnboardingState>("onboarding_state");
        if (mounted.current) {
          setOnboarding(state);
          setView(stageToView(state.stage));
          setLibraryPath(state.libraryPath ?? "");
        }
      } catch (cause) {
        if (mounted.current) setError(safeMessage(cause));
      }
      try {
        const starterStatus = await invoke<StarterModelStatus>("onboarding_starter_model_status");
        if (mounted.current) setStarter(starterStatus);
      } catch {
        // The starter state is optional until the signed catalog is available.
      }
      try {
        await refreshRuntime();
      } catch (cause) {
        if (mounted.current) {
          setShellState("failed");
          setShellDetail(safeMessage(cause));
          setStartupProblem({ kind: "failed", message: safeMessage(cause) });
        }
      }
    })();

    void listen<RuntimeStatus>("runtime-status", applyRuntime);
    void listen<ManifestStatus>("runtime-manifest-status", (payload) => {
      if (mounted.current) {
        setManifestStatus(payload);
        if (payload.phase === "error") setManifestError(safeMessage(payload.error));
      }
    });
    return () => {
      mounted.current = false;
      unlisteners.forEach((unlisten) => unlisten());
    };
  }, [applyRuntime, refreshRuntime]);

  useEffect(() => {
    if (view !== "runtime") return;
    let active = true;
    void (async () => {
      try {
        const [plan, status] = await Promise.all([
          invoke<ManifestPlan>("runtime_manifest_plan"),
          invoke<ManifestStatus>("runtime_manifest_status"),
        ]);
        if (active) {
          setManifestPlan(plan);
          setManifestStatus(status);
        }
      } catch (cause) {
        if (active) {
          setManifestPlan(null);
          setManifestError(safeMessage(cause));
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [view]);

  useEffect(() => {
    if (view !== "starter" || starter) return;
    void invoke<StarterModelStatus>("onboarding_starter_model_status")
      .then((next) => {
        if (mounted.current) setStarter(next);
      })
      .catch(() => undefined);
  }, [starter, view]);

  const moveTo = useCallback(
    async (stage: Stage, nextView: View = stage) => {
      if (stage === "runtime") setManifestError(null);
      await perform(`stage:${stage}`, async () => {
        const next = await invoke<OnboardingState>("onboarding_set_stage", { stage });
        setOnboarding(next);
        setView(nextView);
        setNotice(null);
      });
    },
    [perform],
  );

  const chooseLibrary = useCallback(async () => {
    await perform("library:choose", async () => {
      const selected = await open({ directory: true, multiple: false, title: "Choose your Jinx Library" });
      if (typeof selected === "string") {
        setLibraryPath(selected);
        setLibraryValidation(null);
        setNotice("Folder selected. Validate it before continuing.");
      }
    });
  }, [perform]);

  const validateAndSaveLibrary = useCallback(async () => {
    await perform("library:validate", async () => {
      const result = await invoke<[OnboardingState, LibraryValidation]>("onboarding_set_library", {
        path: libraryPath,
      });
      const [next, validation] = result;
      setLibraryValidation(validation);
      if (!validation.valid) {
        setError(validation.detail);
        return;
      }
      setOnboarding(next);
      setLibraryPath(validation.path);
      setNotice("Library location saved. Run the preflight again for this volume.");
      setPreflight(null);
    });
  }, [libraryPath, perform]);

  const runPreflight = useCallback(async (): Promise<boolean> => {
    let ready = false;
    await perform("preflight:run", async () => {
      const report = await invoke<PreflightReport>("onboarding_preflight", {
        libraryPath: libraryPath.trim() || null,
      });
      setPreflight(report);
      ready = report.overall === "ready";
      if (ready) {
        setOnboarding((current) => ({
          ...current,
          preflightCompleted: true,
          libraryPath: report.selectedLibrary ?? current.libraryPath,
        }));
        setNotice("This PC meets the current desktop beta checks.");
      } else {
        setNotice("Review the checks below before downloading the managed runtime.");
      }
    });
    return ready;
  }, [libraryPath, perform]);

  const loadManifest = useCallback(async () => {
    await perform("runtime:refresh", async () => {
      setManifestError(null);
      try {
        const [plan, status] = await Promise.all([
          invoke<ManifestPlan>("runtime_manifest_plan"),
          invoke<ManifestStatus>("runtime_manifest_status"),
        ]);
        setManifestPlan(plan);
        setManifestStatus(status);
      } catch (cause) {
        const message = safeMessage(cause);
        setManifestError(message);
        throw cause;
      }
    });
  }, [perform]);

  const startManifest = useCallback(async () => {
    await perform("runtime:start", async () => {
      setManifestError(null);
      try {
        await invoke("runtime_manifest_start");
        const status = await invoke<ManifestStatus>("runtime_manifest_status");
        setManifestStatus(status);
      } catch (cause) {
        setManifestError(safeMessage(cause));
        throw cause;
      }
    });
  }, [perform]);

  const cancelManifest = useCallback(async () => {
    await perform("runtime:cancel", async () => {
      await invoke("runtime_manifest_cancel");
      setNotice("Download paused. Your verified progress is kept for the next resume.");
    });
  }, [perform]);

  const repairManifest = useCallback(async () => {
    await perform("runtime:repair", async () => {
      setManifestError(null);
      await invoke("runtime_manifest_repair");
      const [plan, status] = await Promise.all([
        invoke<ManifestPlan>("runtime_manifest_plan"),
        invoke<ManifestStatus>("runtime_manifest_status"),
      ]);
      setManifestPlan(plan);
      setManifestStatus(status);
      setNotice("Verified runtime files were checked again. Resume when ready.");
    });
  }, [perform]);

  const restartRuntime = useCallback(async () => {
    await perform("runtime:restart", async () => {
      setHandshake(null);
      setStartupProblem(null);
      setShellState("starting");
      setShellDetail("Restarting the managed runtime once, then checking its contract.");
      await invoke("runtime_restart");
      await refreshRuntime();
    });
  }, [perform, refreshRuntime]);

  const shellDiagnostics = useMemo(() => {
    const componentDetails = handshake
      ? COMPONENT_NAMES.map((name) => `${name}: ${handshake.components[name].status}`).join(" · ")
      : "No authenticated handshake yet.";
    return `${SHELL_LABELS[shellState]}. ${componentDetails}`;
  }, [handshake, shellState]);

  const isBusy = busyAction !== null;
  const chatAvailable = handshake?.capabilities.chat.status === "supported";
  const manifestProgress = manifestStatus && manifestStatus.totalBytes > 0
    ? Math.min(100, Math.round((manifestStatus.downloadedBytes / manifestStatus.totalBytes) * 100))
    : 0;

  const renderWelcome = () => (
    <>
      <p className="eyebrow">First run · private by default</p>
      <h1>Private AI, set up once.</h1>
      <p className="lede">Jinx keeps inference on your Windows PC. We will check the machine, ask where your Library lives, and stage the signed runtime only when you approve.</p>
      <div className="principles-list" aria-label="Jinx desktop principles">
        <div><span className="principle-icon"><LockKeyhole size={17} /></span><span><strong>No account for local work</strong><small>Your chats and generated media stay in your local workspace.</small></span></div>
        <div><span className="principle-icon"><ShieldCheck size={17} /></span><span><strong>Verified components</strong><small>Runtime files are checked before they can be promoted.</small></span></div>
        <div><span className="principle-icon"><Laptop size={17} /></span><span><strong>Windows 11 · NVIDIA first</strong><small>Jinx will not install drivers or inspect unrelated folders.</small></span></div>
      </div>
      <div className="action-row">
        <button className="primary-button" type="button" disabled={isBusy} onClick={() => void moveTo("preflight")}>
          Check this PC <ArrowRight size={17} aria-hidden="true" />
        </button>
      </div>
    </>
  );

  const renderPreflight = () => (
    <>
      <p className="eyebrow">Step 1 of 4 · local preflight</p>
      <h1>Let’s check this PC.</h1>
      <p className="lede">This is a bounded check for the desktop beta. It reads platform, architecture, NVIDIA driver, and free space; it does not install anything or scan your home folders.</p>
      <div className="section-heading"><div><h2>Compatibility</h2><p>Run this again after choosing a Library on another volume.</p></div><button className="secondary-button" type="button" disabled={isBusy} onClick={() => void runPreflight()}><RefreshCw size={16} className={busyAction === "preflight:run" ? "spin" : ""} /> Run check</button></div>
      <div className="check-list">
        {preflight ? <>
          <CheckRow label="Operating system" check={preflight.platform} />
          <CheckRow label="Architecture" check={preflight.architecture} />
          <CheckRow label="Windows build" check={preflight.windowsBuild} />
          <CheckRow label="NVIDIA driver" check={preflight.nvidiaDriver} />
          <CheckRow label="Library volume" check={preflight.disk} />
          <CheckRow label="Download access" check={preflight.network} />
        </> : <div className="empty-check"><Laptop size={20} /><span>Run the check to see only the requirements Jinx needs.</span></div>}
      </div>
      {preflight?.overall === "unsupported" ? <Callout tone="warning" title="The beta is Windows-first" detail="This build targets Windows 11 with an NVIDIA driver. You can still inspect the flow here, but it cannot stage a desktop runtime on this platform." /> : null}
      <div className="action-row split-actions">
        <button className="quiet-button" type="button" onClick={() => setView("diagnostics")}>Open diagnostics</button>
        <button className="primary-button" type="button" disabled={isBusy} onClick={() => void moveTo("library")}>
          Choose Library <ArrowRight size={17} aria-hidden="true" />
        </button>
      </div>
    </>
  );

  const renderLibrary = () => (
    <>
      <p className="eyebrow">Step 2 of 4 · storage</p>
      <h1>Choose where Jinx keeps your work.</h1>
      <p className="lede">The Jinx Library owns generated media and portable metadata. Keep it separate from the managed runtime so you can move or back it up without reinstalling the app.</p>
      <div className="folder-form">
        <label htmlFor="library-path">Jinx Library folder</label>
        <div className="input-row"><input id="library-path" value={libraryPath} onChange={(event) => { setLibraryPath(event.target.value); setLibraryValidation(null); }} placeholder="C:\\Users\\you\\Jinx Library" autoComplete="off" spellCheck={false} /><button className="secondary-button icon-button" type="button" disabled={isBusy} onClick={() => void chooseLibrary()} aria-label="Choose a folder"><FolderOpen size={17} /><span className="visually-hidden">Choose a folder</span></button></div>
        <p className="field-help">Choose an existing folder. Jinx will not create or recursively scan it during setup.</p>
      </div>
      {libraryValidation ? <Callout tone={libraryValidation.valid ? "success" : "warning"} title={libraryValidation.valid ? "Library location ready" : "Choose another folder"} detail={libraryValidation.detail} /> : null}
      <div className="action-row split-actions"><button className="quiet-button" type="button" onClick={() => setView("preflight")}>Back to preflight</button><div className="button-cluster"><button className="secondary-button" type="button" disabled={isBusy || !libraryPath.trim()} onClick={() => void validateAndSaveLibrary()}>Validate folder</button><button className="primary-button" type="button" disabled={isBusy || !libraryValidation?.valid} onClick={() => void (async () => { if (await runPreflight()) await moveTo("runtime"); })()}>Prepare runtime <ArrowRight size={17} /></button></div></div>
    </>
  );

  const renderRuntime = () => {
    const phase = manifestStatus?.phase ?? "idle";
    const running = phase === "downloading" || busyAction === "runtime:start";
    const complete = phase === "complete";
    return (
      <>
        <p className="eyebrow">Step 3 of 4 · verified runtime</p>
        <h1>Prepare your local runtime.</h1>
        <p className="lede">Jinx stages the signed Windows components into app-owned storage. Downloads resume from verified progress and can be cancelled at any point.</p>
        {manifestError ? <Callout tone="warning" title="Signed runtime release unavailable" detail={manifestError} /> : null}
        {manifestPlan ? <>
          <div className="runtime-summary"><div><span className="summary-label">Release</span><strong>{manifestPlan.runtimeVersion}</strong><small>{manifestPlan.channel} · {manifestPlan.manifestId}</small></div><div><span className="summary-label">Download</span><strong>{formatBytes(manifestPlan.totalBytes)}</strong><small>{manifestProgress}% verified</small></div></div>
          <div className="progress-track" aria-label={`Runtime download ${manifestProgress}% complete`} role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={manifestProgress}><span style={{ width: `${manifestProgress}%` }} /></div>
          <div className="artifact-list">{manifestPlan.artifacts.map((artifact) => { const status = manifestStatus?.artifacts.find((candidate) => candidate.id === artifact.id); return <div className="artifact-row" key={artifact.id}><span className={`status-mark ${status?.status ?? artifact.status}`}>{statusIcon(status?.status ?? artifact.status)}</span><span className="artifact-copy"><strong>{artifact.component}</strong><small>{artifact.version} · {artifact.downloadName}</small></span><span className="artifact-size">{formatBytes(artifact.sizeBytes)}</span></div>; })}</div>
        </> : <div className="empty-check"><HardDrive size={20} /><span>The signed release plan will appear here when this build has a compatible catalog.</span></div>}
        <p className="disclosure"><ShieldCheck size={15} /> No artifact is executable until its exact size, hash, and signature checks pass.</p>
        <div className="action-row split-actions"><button className="quiet-button" type="button" onClick={() => setView("diagnostics")}>Open diagnostics</button><div className="button-cluster">{running ? <button className="secondary-button" type="button" disabled={isBusy} onClick={() => void cancelManifest()}><X size={16} /> Pause</button> : null}<button className="secondary-button" type="button" disabled={isBusy} onClick={() => void loadManifest()}><RefreshCw size={16} /> Refresh plan</button>{complete ? <button className="primary-button" type="button" disabled={isBusy} onClick={() => void moveTo("starter")}>Continue <ArrowRight size={17} /></button> : <button className="primary-button" type="button" disabled={isBusy || !manifestPlan || running} onClick={() => void startManifest()}>{phase === "cancelled" ? "Resume download" : phase === "error" ? "Retry download" : "Start download"} <DownloadIcon /></button>}</div></div>
        {manifestError ? <div className="action-row"><button className="quiet-button" type="button" disabled={isBusy} onClick={() => void repairManifest()}><Wrench size={16} /> Repair staged files</button></div> : null}
      </>
    );
  };

  const renderStarter = () => {
    const pending = !starter || starter.status === "pending";
    const unavailable = !chatAvailable;
    return (
      <>
        <p className="eyebrow">Step 4 of 4 · model readiness</p>
        <h1>Choose a first local model.</h1>
        <p className="lede">Models are separate from the runtime. Jinx will only show a download after the signed Model Library catalog and license terms are available.</p>
        <div className="model-readiness"><span className={`status-mark ${unavailable ? "unavailable" : pending ? "pending" : "ready"}`}>{statusIcon(unavailable ? "unavailable" : pending ? "pending" : "installed")}</span><div><strong>{unavailable ? "Chat capability is not ready yet" : pending ? "Starter model catalog pending" : "Starter model ready"}</strong><p>{unavailable ? "The authenticated handshake does not report a chat-capable local component." : starter?.detail ?? "No model has been verified yet."}</p></div></div>
        {pending ? <Callout tone="neutral" title="No model is installed by this step" detail="The catalog integration is still pending in this build. Jinx will not invent a model, mirror a gated weight, or claim installation before verification." /> : null}
        <div className="action-row split-actions"><button className="quiet-button" type="button" onClick={() => setView("diagnostics")}>Open diagnostics</button><button className="primary-button" type="button" disabled={isBusy || unavailable} onClick={() => void moveTo("workspace")}>Open ready workspace <ArrowRight size={17} /></button></div>
      </>
    );
  };

  const renderWorkspace = () => (
    <>
      <p className="eyebrow">Local workspace · authenticated handoff</p>
      <h1>Your local workspace is ready.</h1>
      <p className="lede">The desktop shell has authenticated the managed runtime. Start with a first chat when a compatible chat model is installed from Model Library.</p>
      <div className="workspace-handoff"><div className="handoff-icon"><Check size={22} /></div><div><strong>Runtime connection verified</strong><p>{shellState === "ready" ? "Loopback API is ready and the desktop token remains in memory only." : "The runtime handoff is available, with the current capability limits shown below."}</p></div></div>
      <div className="capability-grid">{CAPABILITY_NAMES.map((name) => { const capability = handshake?.capabilities[name]; return <div className="capability-row" key={name}><span className={`status-mark ${capability?.status ?? "pending"}`}>{statusIcon(capability?.status ?? "pending")}</span><span><strong>{name[0].toUpperCase() + name.slice(1)}</strong><small>{capability?.reason ?? (capability?.status === "supported" ? "Available locally" : "Waiting for a verified component")}</small></span></div>; })}</div>
      <div className="chat-handoff"><p className="eyebrow">First chat</p><p>{chatAvailable ? "A chat-capable component is available. Model Library will handle the next explicit download and license acceptance." : "Install a verified chat model from Model Library to begin."}</p><button className="secondary-button" type="button" onClick={() => setView("diagnostics")}>View runtime details</button></div>
    </>
  );

  const renderDiagnostics = () => (
    <>
      <p className="eyebrow">Diagnostics · bounded and local</p>
      <h1>See what Jinx knows.</h1>
      <p className="lede">Diagnostics only shows the managed process, the authenticated handshake, and checks from this setup. It never prints or stores the loopback access token.</p>
      <div className="diagnostic-summary"><span className={`status-mark ${shellState}`}>{statusIcon(shellState)}</span><div><strong>{SHELL_LABELS[shellState]}</strong><p>{shellDiagnostics}</p></div></div>
      <div className="diagnostic-grid"><div><span className="summary-label">Runtime phase</span><strong>{runtimeStatus?.phase ?? "unknown"}</strong><small>{runtimeStatus?.baseUrl ? `Loopback port ${runtimeStatus.port}` : "No endpoint exposed"}</small></div><div><span className="summary-label">Handshake</span><strong>{handshake ? handshake.state : "not checked"}</strong><small>{handshake?.apiVersion ?? "—"} · {handshake?.runtimeManifestVersion ?? "—"}</small></div></div>
      {handshake ? <div className="check-list compact">{COMPONENT_NAMES.map((name) => <div className="check-row" key={name}><span className={`status-mark ${handshake.components[name].status}`}>{statusIcon(handshake.components[name].status)}</span><span className="check-copy"><span className="check-label">{name}</span><span className="check-detail">{handshake.components[name].detail ?? "No detail reported."}</span></span></div>)}</div> : null}
      {runtimeStatus?.logTail.length ? <details className="log-details"><summary>Managed runtime log tail</summary><pre>{runtimeStatus.logTail.join("\n")}</pre></details> : null}
      {startupProblem ? <Callout tone={startupProblem.kind === "incompatible" ? "warning" : "danger"} title={startupProblem.kind === "incompatible" ? "Contract mismatch" : "Startup failed"} detail={startupProblem.message} /> : null}
      <div className="action-row split-actions"><button className="quiet-button" type="button" onClick={() => setView(stageToView(onboarding.stage))}>Back to setup</button><button className="primary-button" type="button" disabled={isBusy} onClick={() => void restartRuntime()}><RefreshCw size={16} className={busyAction === "runtime:restart" ? "spin" : ""} /> Retry startup</button></div>
    </>
  );

  const viewContent: Record<View, ReactNode> = {
    welcome: renderWelcome(),
    preflight: renderPreflight(),
    library: renderLibrary(),
    runtime: renderRuntime(),
    starter: renderStarter(),
    workspace: renderWorkspace(),
    diagnostics: renderDiagnostics(),
  };

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">J</span><span><strong>Jinx</strong><small>Private AI on your PC</small></span></div>
        <div className="sidebar-rule" />
        <ProgressRail view={view} onboarding={onboarding} />
        <div className="sidebar-footer"><span>Windows 11 · NVIDIA first</span><span>Desktop beta</span></div>
      </aside>
      <main className="main-content">
        <header className="topbar"><div><p className="eyebrow">Local-first workspace</p><p className="topbar-title">Get set up, then get to work.</p></div><span className="secure-label"><LockKeyhole size={14} /> On-device inference</span></header>
        <ShellStatus state={shellState} detail={shellDetail} onDiagnostics={() => setView("diagnostics")} />
        {notice ? <div className="notice" role="status"><Check size={16} />{notice}<button type="button" onClick={() => setNotice(null)} aria-label="Dismiss notice"><X size={14} /></button></div> : null}
        {error ? <div className="notice error-notice" role="alert"><CircleAlert size={16} />{error}<button type="button" onClick={() => setError(null)} aria-label="Dismiss error"><X size={14} /></button></div> : null}
        <div className="content-layout"><section className="content-panel">{viewContent[view]}</section><aside className="context-panel">{view === "welcome" ? <><p className="eyebrow">Before you begin</p><h2>One guided path.</h2><p>Runtime, Library, and models are separate choices. You can pause downloads and resume later.</p><div className="context-divider" /><div className="context-fact"><Wifi size={16} /><span><strong>Online once</strong><small>Needed for signed runtime and model downloads.</small></span></div><div className="context-fact"><HardDrive size={16} /><span><strong>Your storage</strong><small>Generated media lives in the Library you choose.</small></span></div></> : <><p className="eyebrow">Current scope</p><h2>{view === "diagnostics" ? "Make the next action clear." : STAGE_LABELS[view]}</h2><p>{view === "runtime" ? "This screen owns download progress and repair." : view === "starter" ? "No model is bundled with the desktop installer." : "Jinx only advances after the current check is explicit."}</p></>}</aside></div>
      </main>
    </div>
  );
}

function Callout({ tone, title, detail }: { tone: "success" | "warning" | "danger" | "neutral"; title: string; detail: string }): ReactNode {
  return <div className={`callout ${tone}`}><span className="status-mark">{statusIcon(tone === "success" ? "ready" : tone === "danger" ? "error" : tone === "warning" ? "attention" : "pending")}</span><span><strong>{title}</strong><small>{detail}</small></span></div>;
}

function DownloadIcon(): ReactNode {
  return <Download size={17} aria-hidden="true" />;
}

function validateEndpoint(endpoint: RuntimeEndpoint): void {
  if (!isRecord(endpoint) || typeof endpoint.baseUrl !== "string" || typeof endpoint.accessToken !== "string" || endpoint.accessToken.length < 32) {
    throw new Error("The local runtime endpoint is unavailable.");
  }
  try {
    const url = new URL(endpoint.baseUrl);
    const loopback = url.hostname === "127.0.0.1" || url.hostname === "localhost";
    const port = Number(url.port);
    if (url.protocol !== "http:" || !loopback || !Number.isInteger(port) || port < 1 || port > 65535 || url.pathname !== "/" || url.search || url.hash || url.username || url.password) throw new Error("not loopback");
  } catch {
    throw new Error("The local runtime endpoint is unavailable.");
  }
}

function validateHandshake(payload: unknown, secret: string): HandshakeSnapshot {
  if (!isRecord(payload) || payload.contract_version !== 1) throw { kind: "incompatible", message: "This desktop and local runtime use different handshake contracts." } satisfies StartupProblem;
  if (payload.api_version !== "0.1.0") throw { kind: "incompatible", message: "This desktop and local backend API are not a compatible pair." } satisfies StartupProblem;
  if (payload.runtime_manifest_version !== "desktop-v1") throw { kind: "incompatible", message: "This desktop and local runtime manifest are not a compatible pair." } satisfies StartupProblem;
  const components = {} as HandshakeSnapshot["components"];
  for (const name of COMPONENT_NAMES) {
    const component = isRecord(payload.components) ? payload.components[name] : null;
    if (!isRecord(component) || !["healthy", "degraded", "unavailable"].includes(String(component.status))) throw { kind: "incompatible", message: "The local runtime returned an invalid component contract." } satisfies StartupProblem;
    components[name] = { status: component.status as ComponentHealth["status"], detail: typeof component.detail === "string" ? safeMessage(component.detail, secret) : null };
  }
  const capabilities = {} as HandshakeSnapshot["capabilities"];
  for (const name of CAPABILITY_NAMES) {
    const capability = isRecord(payload.capabilities) ? payload.capabilities[name] : null;
    if (!isRecord(capability) || !["supported", "limited", "unavailable"].includes(String(capability.status))) throw { kind: "incompatible", message: "The local runtime returned an invalid capability contract." } satisfies StartupProblem;
    capabilities[name] = { status: capability.status as CapabilitySupport["status"], reason: typeof capability.reason === "string" ? safeMessage(capability.reason, secret) : null };
  }
  const allHealthy = COMPONENT_NAMES.every((name) => components[name].status === "healthy");
  const allSupported = CAPABILITY_NAMES.every((name) => capabilities[name].status === "supported");
  return { state: allHealthy && allSupported ? "ready" : "degraded", apiVersion: String(payload.api_version), runtimeManifestVersion: String(payload.runtime_manifest_version), components, capabilities };
}

function isStartupProblem(value: unknown): value is StartupProblem {
  return isRecord(value) && (value.kind === "failed" || value.kind === "incompatible") && typeof value.message === "string";
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = -1;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 10 || unit < 1 ? 0 : 1)} ${units[unit]}`;
}

createRoot(document.getElementById("root")!).render(<App />);
