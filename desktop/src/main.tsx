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
  Pause,
  RefreshCw,
  ShieldCheck,
  Wifi,
  Wrench,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import {
  isSafeCatalogUrl,
  parseModelCatalogDownloadStatus,
  parseModelCatalogSnapshot,
  starterCompatibility,
  type ModelCatalogEntry,
  type ModelCatalogSnapshot,
  type ModelCatalogDownloadStatus,
} from "./catalog";
import { UpdateSurface } from "./update";
import { DesktopWorkspaceHost } from "./workspace-host";
import { createNativeFileDialogBridge, installNativeFileDialogBridge } from "./native-file-dialog";
import type { DownloadsActivity } from "@/components/workspaces/DownloadsWorkspace";
import { Logomark } from "@/components/Logomark";
import { createDesktopJinxClient } from "@/lib/jinx-client/desktop";
import type { JinxClient } from "@/lib/jinx-client/port";
import type { DesktopHandshake } from "@/lib/jinx-client/types";
import "../../src/app/globals.css";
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
  starterModelKey: string | null;
  starterDownloadJobId: string | null;
  firstChatSessionId: string | null;
  completion: OnboardingCompletion | null;
}

interface OnboardingCompletion {
  version: number;
  sessionId: string;
  modelKey: string;
  completedAtUnix: number;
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

interface NativeDiagnosticsSnapshot {
  contractVersion: number;
  collectedAt: string;
  appVersion: string;
  runtimeManifestVersion: string | null;
  runtime: {
    phase: string;
    restartAttempts: number;
    error: string | null;
    logTail: string[];
  };
  updater: {
    phase: string;
    currentRuntimeManifestVersion: string;
    currentCatalogVersion: string;
    action: string | null;
    pendingApply: boolean;
    canRollback: boolean;
    productionTrustReady: boolean;
    error: string | null;
  };
  repairActions: Array<{
    id: string;
    command: string;
    label: string;
    status: string;
    description: string;
    reason: string | null;
  }>;
}

interface CatalogDownloadState extends ModelCatalogDownloadStatus {
  key: string;
  jobId: string;
}

const DEFAULT_ONBOARDING: OnboardingState = {
  version: 1,
  stage: "welcome",
  libraryPath: null,
  preflightCompleted: false,
  starterModelKey: null,
  starterDownloadJobId: null,
  firstChatSessionId: null,
  completion: null,
};

const STAGE_ORDER: Stage[] = ["welcome", "preflight", "library", "runtime", "starter", "workspace"];
const STAGE_LABELS: Record<Stage, string> = {
  welcome: "Welcome",
  preflight: "Check this PC",
  library: "Choose Library",
  runtime: "Prepare runtime",
  starter: "Choose a first model",
  workspace: "First local chat",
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

const nativeFileDialogs = window.__TAURI__?.core?.invoke ? createNativeFileDialogBridge(invoke) : null;

async function catalogFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let secret = "";
  try {
    const endpoint = await invoke<RuntimeEndpoint>("desktop_runtime_endpoint");
    validateEndpoint(endpoint);
    secret = endpoint.accessToken;
    const headers = new Headers(init?.headers);
    headers.set("X-Internal-Secret", secret);
    const response = await fetch(`${endpoint.baseUrl}${path}`, {
      ...init,
      headers,
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
    });
    const raw = await response.text();
    let payload: unknown = null;
    if (raw) {
      try {
        payload = JSON.parse(raw) as unknown;
      } catch {
        throw new Error("The local model catalog returned invalid JSON.");
      }
    }
    if (!response.ok) {
      const detail = isRecord(payload) && typeof payload.detail === "string"
        ? payload.detail
        : isRecord(payload) && typeof payload.error === "string"
          ? payload.error
          : `The local model catalog returned HTTP ${response.status}.`;
      throw new Error(detail);
    }
    return payload as T;
  } catch (cause) {
    throw new Error(safeMessage(cause, secret));
  }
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
  const [nativeDiagnostics, setNativeDiagnostics] = useState<NativeDiagnosticsSnapshot | null>(null);
  const [nativeDiagnosticsError, setNativeDiagnosticsError] = useState<string | null>(null);
  const [handshake, setHandshake] = useState<HandshakeSnapshot | null>(null);
  const [desktopHandshake, setDesktopHandshake] = useState<DesktopHandshake | null>(null);
  const [desktopClient, setDesktopClient] = useState<JinxClient | null>(null);
  const [startupProblem, setStartupProblem] = useState<StartupProblem | null>(null);
  const [preflight, setPreflight] = useState<PreflightReport | null>(null);
  const [libraryPath, setLibraryPath] = useState("");
  const [libraryValidation, setLibraryValidation] = useState<LibraryValidation | null>(null);
  const [starter, setStarter] = useState<StarterModelStatus | null>(null);
  const [manifestPlan, setManifestPlan] = useState<ManifestPlan | null>(null);
  const [manifestStatus, setManifestStatus] = useState<ManifestStatus | null>(null);
  const [manifestRestartPending, setManifestRestartPending] = useState(false);
  const [manifestError, setManifestError] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<ModelCatalogSnapshot | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogRefreshing, setCatalogRefreshing] = useState(false);
  const [acceptanceConfirmed, setAcceptanceConfirmed] = useState<Record<string, boolean>>({});
  const [acceptingModelKey, setAcceptingModelKey] = useState<string | null>(null);
  const [selectedStarterKey, setSelectedStarterKey] = useState<string | null>(null);
  const [modelDownload, setModelDownload] = useState<CatalogDownloadState | null>(null);
  const [backendActivity, setBackendActivity] = useState<DownloadsActivity>({ activeJobs: 0, activeTransfers: 0 });
  const [firstChatPrompt, setFirstChatPrompt] = useState("What can you help me create locally?");
  const [firstChatReply, setFirstChatReply] = useState("");
  const [firstChatStatus, setFirstChatStatus] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const handshakeInFlight = useRef(false);
  const manifestRestartPendingRef = useRef(false);
  const manifestRestartInFlight = useRef(false);
  const mounted = useRef(true);

  const updateBackendActivity = useCallback((activity: DownloadsActivity) => {
    setBackendActivity(activity);
  }, []);

  useEffect(() => {
    const modelTransferActive = modelDownload?.status === "queued" || modelDownload?.status === "running";
    const request = {
      activeJobs: backendActivity.activeJobs > 0 || modelTransferActive || manifestStatus?.phase === "downloading",
      activeTransfers: backendActivity.activeTransfers > 0 || modelTransferActive || manifestStatus?.phase === "downloading",
    };
    void invoke("update_set_activity", { request }).catch(() => {
      // The browser preview has no Tauri bridge. The desktop bridge remains
      // authoritative when this shell is running inside Tauri.
    });
  }, [backendActivity, manifestStatus?.phase, modelDownload?.status]);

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
      const client = createDesktopJinxClient({
        baseUrl: endpoint.baseUrl,
        accessToken: endpoint.accessToken,
        credentialInvoker: invoke,
      });
      const checked = await client.handshake();
      if (!mounted.current) return;
      const checkedSnapshot = snapshotHandshake(checked, secret);
      setDesktopClient(client);
      setDesktopHandshake(checked);
      setHandshake(checkedSnapshot);
      setStartupProblem(null);
      if (checkedSnapshot.state === "ready") {
        setShellState("ready");
        setShellDetail("The authenticated runtime is ready on this machine.");
      } else {
        setShellState("degraded");
        setShellDetail("The runtime is compatible, but one or more capabilities need attention.");
      }
    } catch (cause) {
      if (!mounted.current) return;
      const message = safeMessage(cause, secret);
      const problem = isStartupProblem(cause)
        ? cause
        : { kind: /unsupported desktop handshake|incompatible pair|contract/i.test(message) ? "incompatible" as const : "failed" as const, message };
      setDesktopClient(null);
      setDesktopHandshake(null);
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
      setDesktopClient(null);
      setDesktopHandshake(null);
      setShellState("failed");
      setShellDetail("The managed FastAPI process stopped. Review diagnostics and retry once.");
      setStartupProblem({ kind: "failed", message: safeMessage(next.error ?? "The managed runtime stopped.") });
    } else if (next.phase === "ready") {
      setShellState("starting");
      setShellDetail("Runtime is listening. Checking its authenticated contract.");
      void checkHandshake();
    } else {
      setDesktopClient(null);
      setDesktopHandshake(null);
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

  const restartRuntime = useCallback(async () => {
    await perform("runtime:restart", async () => {
      setDesktopClient(null);
      setDesktopHandshake(null);
      setHandshake(null);
      setStartupProblem(null);
      setShellState("starting");
      setShellDetail("Restarting the managed runtime once, then checking its contract.");
      await invoke("runtime_restart");
      await refreshRuntime();
    });
  }, [perform, refreshRuntime]);

  const refreshNativeDiagnostics = useCallback(async () => {
    if (!window.__TAURI__?.core) return;
    try {
      const snapshot = await invoke<NativeDiagnosticsSnapshot>("native_diagnostics_snapshot");
      if (mounted.current) {
        setNativeDiagnostics(snapshot);
        setNativeDiagnosticsError(null);
      }
    } catch (cause) {
      if (mounted.current) setNativeDiagnosticsError(safeMessage(cause));
    }
  }, []);

  const restartAfterManifest = useCallback(async () => {
    if (manifestRestartInFlight.current) return;
    manifestRestartInFlight.current = true;
    manifestRestartPendingRef.current = false;
    setManifestRestartPending(false);
    try {
      setDesktopClient(null);
      setDesktopHandshake(null);
      setHandshake(null);
      setStartupProblem(null);
      setShellState("starting");
      setShellDetail("Runtime files are verified. Starting the managed runtime now.");
      await invoke("runtime_restart");
      await refreshRuntime();
      if (mounted.current) setNotice("Verified runtime files are ready. The local runtime has restarted.");
    } catch (cause) {
      if (mounted.current) {
        const message = safeMessage(cause);
        setError(message);
        setStartupProblem({ kind: "failed", message });
      }
    } finally {
      manifestRestartInFlight.current = false;
    }
  }, [refreshRuntime]);

  useEffect(() => {
    if (!manifestRestartPending || manifestStatus?.phase !== "complete") return;
    const timer = window.setTimeout(() => void restartAfterManifest(), 0);
    return () => window.clearTimeout(timer);
  }, [manifestRestartPending, manifestStatus?.phase, restartAfterManifest]);

  // Event delivery is preferred, but polling keeps first-run setup working in
  // WebViews that deny event subscriptions. The flag is set only after the
  // user starts a new staging attempt, so an already-complete manifest never
  // causes a surprise restart on launch.
  useEffect(() => {
    if (!manifestRestartPending) return;
    let active = true;
    const poll = async () => {
      try {
        const status = await invoke<ManifestStatus>("runtime_manifest_status");
        if (active && mounted.current) {
          setManifestStatus(status);
          if (status.phase === "error" || status.phase === "cancelled") {
            manifestRestartPendingRef.current = false;
            setManifestRestartPending(false);
          }
        }
      } catch {
        // The event listener or the next poll can recover from a transient
        // command failure without changing the verified staging state.
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 750);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [manifestRestartPending]);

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
          setSelectedStarterKey(state.starterModelKey);
          if (state.starterDownloadJobId && state.starterModelKey) {
            setModelDownload({
              key: state.starterModelKey,
              jobId: state.starterDownloadJobId,
              status: "queued",
              progress: null,
              status_text: "Reconnecting to the durable download…",
              error: null,
            });
          }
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
        if (payload.phase === "error" || payload.phase === "cancelled") {
          manifestRestartPendingRef.current = false;
          setManifestRestartPending(false);
        }
      }
    });
    return () => {
      mounted.current = false;
      unlisteners.forEach((unlisten) => unlisten());
    };
  }, [applyRuntime, refreshRuntime]);

  useEffect(() => {
    if (view !== "diagnostics" || !window.__TAURI__?.core) return;
    const initialRefresh = window.setTimeout(() => void refreshNativeDiagnostics(), 0);
    const timer = window.setInterval(() => void refreshNativeDiagnostics(), 5000);
    return () => {
      window.clearTimeout(initialRefresh);
      window.clearInterval(timer);
    };
  }, [refreshNativeDiagnostics, view]);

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
        manifestRestartPendingRef.current = true;
        setManifestRestartPending(true);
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
      manifestRestartPendingRef.current = true;
      setManifestRestartPending(true);
      const [plan, status] = await Promise.all([
        invoke<ManifestPlan>("runtime_manifest_plan"),
        invoke<ManifestStatus>("runtime_manifest_status"),
      ]);
      setManifestPlan(plan);
      setManifestStatus(status);
      setNotice("Verified runtime files were checked again. Resume when ready.");
    });
  }, [perform]);

  const runNativeRepair = useCallback(async (action: NativeDiagnosticsSnapshot["repairActions"][number]) => {
    if (action.status !== "supported") return;
    if (action.command === "native_diagnostics_snapshot") {
      await refreshNativeDiagnostics();
    } else if (action.command === "runtime_restart") {
      await restartRuntime();
      await refreshNativeDiagnostics();
    } else if (action.command === "runtime_manifest_repair") {
      await repairManifest();
      await refreshNativeDiagnostics();
    }
  }, [refreshNativeDiagnostics, repairManifest, restartRuntime]);

  const saveNativeSupportBundle = useCallback(async () => {
    if (!nativeFileDialogs) return;
    await perform("diagnostics:save-support-bundle", async () => {
      const saved = await nativeFileDialogs.saveSupportBundle();
      if (saved && mounted.current) {
        setNotice("The support bundle was saved. Review it before sharing.");
      }
    });
  }, [perform]);

  const loadCatalog = useCallback(async (refresh = false) => {
    if (refresh) setCatalogRefreshing(true);
    else setCatalogLoading(true);
    setCatalogError(null);
    try {
      const payload = await catalogFetch<unknown>(refresh ? "/desktop/model-catalog/refresh" : "/desktop/model-catalog");
      const snapshot = parseModelCatalogSnapshot(payload);
      setCatalog(snapshot);
      if (snapshot.status !== "verified") {
        setCatalogError(snapshot.error ?? "The signed model catalog is not available for this desktop.");
      }
    } catch (cause) {
      setCatalog(null);
      setSelectedStarterKey(null);
      setCatalogError(safeMessage(cause));
    } finally {
      setCatalogLoading(false);
      setCatalogRefreshing(false);
    }
  }, []);

  const refreshStarterPreflight = useCallback(async () => {
    try {
      const report = await invoke<PreflightReport>("onboarding_preflight", {
        libraryPath: onboarding.libraryPath,
      });
      if (mounted.current) setPreflight(report);
    } catch {
      // The catalog remains review-only until the local preflight can be read.
    }
  }, [onboarding.libraryPath]);

  const acceptStarterTerms = useCallback(async (entry: ModelCatalogEntry) => {
    if (!acceptanceConfirmed[entry.key]) {
      setCatalogError("Review the source and license, then confirm the acceptance fingerprint before continuing.");
      return;
    }
    setAcceptingModelKey(entry.key);
    setCatalogError(null);
    try {
      const accepted = await catalogFetch<unknown>(`/desktop/model-catalog/entries/${encodeURIComponent(entry.key)}/accept`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ accepted: true }),
      });
      if (!isRecord(accepted) || accepted.key !== entry.key || accepted.accepted !== true || accepted.fingerprint !== entry.acceptance.fingerprint) {
        throw new Error("The model terms acceptance response was invalid.");
      }
      setAcceptanceConfirmed((current) => ({ ...current, [entry.key]: false }));
      await loadCatalog(true);
    } catch (cause) {
      setCatalogError(safeMessage(cause));
    } finally {
      setAcceptingModelKey(null);
    }
  }, [acceptanceConfirmed, loadCatalog]);

  const startStarterDownload = useCallback(async (entry: ModelCatalogEntry) => {
    const compatibility = starterCompatibility(entry, preflight);
    if (!compatibility.compatible) {
      setCatalogError(compatibility.detail);
      return;
    }
    if (entry.action !== "download" || !entry.downloadable || !entry.acceptance.accepted && entry.acceptance.required) {
      setCatalogError("This catalog entry is not authorized for download yet.");
      return;
    }
    await perform(`starter:download:${entry.key}`, async () => {
      const existing = modelDownload?.key === entry.key && modelDownload.jobId ? modelDownload : null;
      if (existing && ["error", "cancelled", "interrupted"].includes(existing.status)) {
        const payload = await catalogFetch<unknown>(`/jobs/${encodeURIComponent(existing.jobId)}/retry?user_id=local`, { method: "POST" });
        if (!isRecord(payload) || payload.ok !== true) throw new Error("The model download could not be retried.");
        setModelDownload((current) => current ? { ...current, status: "queued", status_text: "Queued", error: null } : current);
        return;
      }
      const payload = await catalogFetch<unknown>("/desktop/model-catalog/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: entry.key }),
      });
      if (!isRecord(payload) || typeof payload.job_id !== "string" || !payload.job_id) {
        throw new Error("The model download did not return a valid job id.");
      }
      const next = await invoke<OnboardingState>("onboarding_set_starter_download_job", { jobId: payload.job_id, modelKey: entry.key });
      setOnboarding(next);
      setSelectedStarterKey(entry.key);
      setModelDownload({ key: entry.key, jobId: payload.job_id, status: "queued", progress: null, status_text: null, error: null });
    });
  }, [modelDownload, perform, preflight]);

  const pauseStarterDownload = useCallback(async () => {
    if (!modelDownload?.jobId) return;
    await perform("starter:pause", async () => {
      const payload = await catalogFetch<unknown>(`/jobs/${encodeURIComponent(modelDownload.jobId)}/pause?user_id=local`, { method: "POST" });
      if (!isRecord(payload) || payload.ok !== true) throw new Error("The model download could not be paused.");
      setModelDownload((current) => current ? { ...current, status: "paused", status_text: "Paused" } : current);
    });
  }, [modelDownload, perform]);

  const resumeStarterDownload = useCallback(async () => {
    if (!modelDownload?.jobId) return;
    await perform("starter:resume", async () => {
      const payload = await catalogFetch<unknown>(`/jobs/${encodeURIComponent(modelDownload.jobId)}/resume?user_id=local`, { method: "POST" });
      if (!isRecord(payload) || payload.ok !== true) throw new Error("The model download could not be resumed.");
      setModelDownload((current) => current ? { ...current, status: "queued", status_text: "Queued", error: null } : current);
    });
  }, [modelDownload, perform]);

  const cancelStarterDownload = useCallback(async () => {
    if (!modelDownload?.jobId) return;
    await perform("starter:cancel", async () => {
      const payload = await catalogFetch<unknown>(`/jobs/${encodeURIComponent(modelDownload.jobId)}/cancel?user_id=local`, { method: "POST" });
      if (!isRecord(payload) || payload.ok !== true) throw new Error("The model download could not be cancelled.");
      setModelDownload((current) => current ? { ...current, status: "cancelled", status_text: "Cancelled" } : current);
    });
  }, [modelDownload, perform]);

  const openStarterSource = useCallback((entry: ModelCatalogEntry) => {
    const url = entry.source?.url ?? entry.license?.url ?? entry.rights?.terms_url ?? null;
    if (!isSafeCatalogUrl(url)) {
      setCatalogError("This catalog entry has no safe HTTPS source to open.");
      return;
    }
    const opened = window.open(url, "_blank", "noopener,noreferrer");
    if (!opened) setCatalogError("Your browser blocked the source window. Allow pop-ups to review it manually.");
  }, []);

  const recordStarterModel = useCallback(async () => {
    const entry = catalog?.entries.find((candidate) => candidate.key === selectedStarterKey);
    if (!entry || !entry.installed) {
      setCatalogError("Jinx has not verified this model on disk yet. Refresh the catalog after the download completes.");
      return;
    }
    const compatibility = starterCompatibility(entry, preflight);
    if (!compatibility.compatible || handshake?.capabilities.chat.status !== "supported") {
      setCatalogError("A verified chat capability and a compatible local preflight are required before the first chat.");
      return;
    }
    await perform("starter:record", async () => {
      const next = await invoke<OnboardingState>("onboarding_record_starter_model", { modelKey: entry.key });
      setOnboarding(next);
      setView("workspace");
      setNotice("A verified starter model is ready. Send one local message to finish setup.");
    });
  }, [catalog, handshake, perform, preflight, selectedStarterKey]);

  const completeFirstChat = useCallback(async () => {
    const client = desktopClient;
    const modelKey = onboarding.starterModelKey;
    const prompt = firstChatPrompt.trim();
    if (!client || !desktopHandshake || !modelKey) {
      setError("The authenticated local chat is not ready yet. Retry the runtime, then try again.");
      return;
    }
    if (desktopHandshake.capabilities.chat.status !== "supported") {
      setError("A supported local chat capability is required before setup can finish.");
      return;
    }
    if (!prompt) {
      setError("Enter a short message to start your first local chat.");
      return;
    }

    await perform("onboarding:first-chat", async () => {
      setFirstChatReply("");
      setFirstChatStatus("Starting your local conversation…");
      let sessionId = onboarding.firstChatSessionId;

      if (sessionId) {
        const existing = await client.chat.getSession(sessionId);
        const assistantMessage = existing.messages.find((message) =>
          /^(assistant|chatbot)$/i.test(message.role) && message.message.trim().length > 0,
        );
        if (assistantMessage) {
          const completed = await invoke<OnboardingState>("onboarding_record_starter_model", {
            modelKey,
            firstChatSessionId: sessionId,
            complete: true,
          });
          setOnboarding(completed);
          setNotice("Your first local chat was saved. Jinx is ready to use.");
          return;
        }

        // A failed stream can leave its user turn in the durable chat store.
        // Start a fresh session instead of duplicating that turn on retry.
        if (existing.messages.some((message) => /^(user|human)$/i.test(message.role))) {
          sessionId = null;
        }
      }

      if (!sessionId) {
        const created = await client.chat.createSession({
          model: modelKey,
          workflow: "general",
          internetEnabled: false,
        });
        if (!created.session_id) throw new Error("The local chat session could not be created.");
        sessionId = created.session_id;
        const prepared = await invoke<OnboardingState>("onboarding_record_starter_model", {
          modelKey,
          firstChatSessionId: sessionId,
          complete: false,
        });
        setOnboarding(prepared);
      }

      const reply = await client.chat.streamMessage(
        { sessionId, message: prompt },
        {
          onStatus: (status) => setFirstChatStatus(status),
          onToken: (token) => setFirstChatReply((current) => current + token),
        },
      );
      if (typeof reply.reply !== "string" || !reply.reply.trim()) {
        throw new Error("The local model returned no answer. Retry the first chat.");
      }

      const completed = await invoke<OnboardingState>("onboarding_record_starter_model", {
        modelKey,
        firstChatSessionId: sessionId,
        complete: true,
      });
      setOnboarding(completed);
      setFirstChatReply(reply.reply);
      setNotice("Your first local chat was saved. Jinx is ready to use.");
    });
    setFirstChatStatus(null);
  }, [desktopHandshake, desktopClient, firstChatPrompt, onboarding.firstChatSessionId, onboarding.starterModelKey, perform]);

  useEffect(() => {
    if (view !== "starter") return;
    const timer = window.setTimeout(() => {
      void Promise.all([loadCatalog(), refreshStarterPreflight()]);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [loadCatalog, refreshStarterPreflight, view]);

  const activeModelJobId = modelDownload?.jobId ?? null;
  const activeModelJobStatus = modelDownload?.status ?? null;

  useEffect(() => {
    if (
      view !== "starter" ||
      !activeModelJobId ||
      !activeModelJobStatus ||
      ["done", "error", "cancelled", "interrupted"].includes(activeModelJobStatus)
    ) return;

    let stopped = false;
    let refreshIssued = false;
    const poll = async () => {
      try {
        const payload = await catalogFetch<unknown>(`/desktop/model-catalog/download/status/${encodeURIComponent(activeModelJobId)}`);
        const status = parseModelCatalogDownloadStatus(payload);
        if (stopped || !mounted.current) return;
        setModelDownload((current) => current && current.jobId === activeModelJobId ? { ...current, ...status } : current);
        if (status.status === "error") setCatalogError(status.error ?? "The model download failed.");
        if (status.status === "done" && !refreshIssued) {
          refreshIssued = true;
          await loadCatalog(true);
        }
      } catch (cause) {
        if (!stopped && mounted.current) setCatalogError(safeMessage(cause));
      }
    };

    void poll();
    const timer = window.setInterval(() => void poll(), 2000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [activeModelJobId, activeModelJobStatus, loadCatalog, view]);

  const shellDiagnostics = useMemo(() => {
    const componentDetails = handshake
      ? COMPONENT_NAMES.map((name) => `${name}: ${handshake.components[name].status}`).join(" · ")
      : "No authenticated handshake yet.";
    return `${SHELL_LABELS[shellState]}. ${componentDetails}`;
  }, [handshake, shellState]);

  const isBusy = busyAction !== null;
  const chatAvailable = handshake?.capabilities.chat.status === "supported";
  const starterEntries = useMemo(
    () => (catalog?.status === "verified"
      ? catalog.entries.filter((entry) => entry.kind === "chat" && entry.capabilities.includes("chat"))
      : []),
    [catalog],
  );
  const recommendedStarterEntry = useMemo(
    () => (preflight
      ? starterEntries.find((entry) => entry.action !== "unavailable" && starterCompatibility(entry, preflight).compatible) ?? null
      : null),
    [preflight, starterEntries],
  );
  const selectedStarterEntry = starterEntries.find((entry) => entry.key === selectedStarterKey) ?? null;
  const selectedStarterCompatibility = selectedStarterEntry ? starterCompatibility(selectedStarterEntry, preflight) : null;
  const verifiedStarterReady = Boolean(selectedStarterEntry?.installed && selectedStarterCompatibility?.compatible && chatAvailable);
  const manifestProgress = manifestStatus && manifestStatus.totalBytes > 0
    ? Math.min(100, Math.round((manifestStatus.downloadedBytes / manifestStatus.totalBytes) * 100))
    : 0;

  useEffect(() => {
    if (view !== "starter" || catalog?.status !== "verified" || !recommendedStarterEntry) return;
    const selectedIsKnown = selectedStarterKey !== null && starterEntries.some((entry) => entry.key === selectedStarterKey);
    if (selectedIsKnown) return;
    const timer = window.setTimeout(() => setSelectedStarterKey(recommendedStarterEntry.key), 0);
    return () => window.clearTimeout(timer);
  }, [catalog?.status, recommendedStarterEntry, selectedStarterKey, starterEntries, view]);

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
    const catalogPending = (catalogLoading || catalogRefreshing) && !catalog;
    const catalogVerified = catalog?.status === "verified";
    return (
      <>
        <p className="eyebrow">Step 4 of 4 · model readiness</p>
        <h1>Choose a first local model.</h1>
        <p className="lede">Models are separate from the runtime. Jinx only enables a download from a verified catalog entry, after its source, license, hardware hints, and exact files pass the policy checks.</p>
        <div className="model-readiness"><span className={`status-mark ${!chatAvailable ? "unavailable" : verifiedStarterReady ? "ready" : catalogPending ? "pending" : "attention"}`}>{statusIcon(!chatAvailable ? "unavailable" : verifiedStarterReady ? "installed" : catalogPending ? "pending" : "attention")}</span><div><strong>{!chatAvailable ? "Chat capability is not ready yet" : verifiedStarterReady ? "Verified starter model ready" : catalogPending ? "Checking the signed model catalog" : catalogVerified ? "Choose a verified chat model" : "Model catalog unavailable"}</strong><p>{!chatAvailable ? "The authenticated handshake does not report a chat-capable local component." : verifiedStarterReady ? `${selectedStarterEntry?.label} is installed and re-verified from its catalog hashes.` : catalog?.error ?? starter?.detail ?? "No model has been verified yet."}</p></div></div>
        {catalog ? <div className="runtime-summary catalog-summary"><div><span className="summary-label">Catalog status</span><strong>{catalog.status[0].toUpperCase() + catalog.status.slice(1)}</strong><small>{catalog.catalog_id ?? "No catalog id"}{catalog.catalog_version ? ` · v${catalog.catalog_version}` : ""}</small></div><div><span className="summary-label">Last checked</span><strong>{formatCatalogTimestamp(catalog.verified_at)}</strong><button className="text-button" type="button" disabled={isBusy || catalogRefreshing} onClick={() => void loadCatalog(true)}>{catalogRefreshing ? "Refreshing…" : "Refresh catalog"}</button></div></div> : null}
        {catalogError ? <Callout tone="warning" title={catalog?.status === "stale" ? "Catalog is stale" : catalog?.status === "invalid" ? "Catalog signature or schema failed" : "Catalog is unavailable"} detail={`${catalogError} No model download actions are enabled until a trusted, fresh catalog is available.`} /> : null}
        {!chatAvailable ? <Callout tone="warning" title="Chat capability required" detail="The first local chat is gated on the authenticated handshake reporting a supported chat component." /> : null}
        {catalogPending ? <div className="empty-check" role="status"><LoaderCircle className="spin" size={19} /><span>Reading the verified catalog from the local runtime…</span></div> : null}
        {catalogVerified && starterEntries.length > 0 ? <div className="starter-catalog-list">{starterEntries.map((entry) => {
          const fit = starterCompatibility(entry, preflight);
          const selected = selectedStarterKey === entry.key;
          const active = modelDownload?.key === entry.key ? modelDownload : null;
          const activeDownload = active && ["queued", "running"].includes(active.status);
          const pausedDownload = active?.status === "paused";
          const terminalDownload = active && ["error", "cancelled", "interrupted"].includes(active.status);
          const requiresTerms = entry.action === "review-terms" || (entry.action === "download" && entry.acceptance.required && !entry.acceptance.accepted);
          const sourceUrl = entry.source?.url ?? entry.license?.url ?? entry.rights?.terms_url ?? null;
          const manualSourceUrl = entry.source?.url ?? null;
          const devOnly = entry.provenance.status === "example-only";
          const recommended = recommendedStarterEntry?.key === entry.key;
          const canDownload = fit.compatible && chatAvailable && !devOnly && entry.action === "download" && entry.downloadable && (!entry.acceptance.required || entry.acceptance.accepted);
          const canUseInstalled = fit.compatible && chatAvailable && !devOnly;
          return <article className={`starter-model ${selected ? "selected" : ""}`} key={entry.key}>
            <button className="model-select" type="button" aria-pressed={selected} onClick={() => setSelectedStarterKey(entry.key)}><span><strong>{entry.label}</strong><small>{entry.key} · v{entry.version ?? "unversioned"}</small></span><span className={`catalog-badge ${entry.action}`}>{recommended ? "Recommended · " : ""}{entry.action === "review-terms" ? "Review terms" : entry.action === "import-manually" ? "Import manually" : entry.action === "unavailable" ? "Unavailable" : entry.installed ? "Verified on disk" : "Downloadable"}</span></button>
            <div className="starter-meta"><span><strong>Source</strong><small>{entry.source?.provider ?? "Not supplied"}{entry.source?.revision ? ` · ${entry.source.revision}` : ""}</small></span><span><strong>License / rights</strong><small>{entry.license?.identifier ?? "Not supplied"} · {entry.rights?.commercial_use ?? "unknown"}</small></span><span><strong>Hardware</strong><small>{entry.hardware.gpu_vendor} · {entry.hardware.architectures.join(" / ")} · {entry.hardware.min_vram_gb == null ? "VRAM not specified" : `${entry.hardware.min_vram_gb} GB VRAM min`}</small></span><span><strong>Storage</strong><small>{formatBytes(entry.storage.download_size_bytes)} download · {entry.storage.library_subfolder ?? "model folder"}</small></span></div>
            <p className={`model-fit ${fit.compatible ? "compatible" : "not-compatible"}`}><span className="status-mark">{statusIcon(fit.compatible ? "ready" : "attention")}</span>{fit.detail}</p>
            {devOnly ? <p className="model-policy">Development-only metadata. This entry cannot be downloaded by the desktop onboarding flow.</p> : null}
            {entry.action === "unavailable" ? <p className="model-policy">Unavailable: {entry.blocked_reasons.join(", ") || "the catalog did not authorize acquisition"}.</p> : null}
            {requiresTerms ? <div className="terms-gate"><div><strong>Explicit terms acceptance required</strong><p>Review the declared source and license before Jinx can ask the runtime to download this model.</p><code>Acceptance fingerprint: {entry.acceptance.fingerprint}</code></div><div className="terms-actions">{sourceUrl && isSafeCatalogUrl(sourceUrl) ? <button className="quiet-button" type="button" onClick={() => openStarterSource(entry)}>Open source / terms</button> : <span className="field-help">No safe HTTPS source was supplied.</span>}<label className="acceptance-check"><input type="checkbox" disabled={!sourceUrl || !isSafeCatalogUrl(sourceUrl)} checked={Boolean(acceptanceConfirmed[entry.key])} onChange={(event) => setAcceptanceConfirmed((current) => ({ ...current, [entry.key]: event.target.checked }))} /> <span>I reviewed the source and license for this entry.</span></label><button className="secondary-button" type="button" disabled={isBusy || acceptingModelKey === entry.key || !acceptanceConfirmed[entry.key] || !sourceUrl || !isSafeCatalogUrl(sourceUrl)} onClick={() => void acceptStarterTerms(entry)}>{acceptingModelKey === entry.key ? "Saving…" : "Accept terms"}</button></div></div> : null}
            <div className="starter-actions">{manualSourceUrl && entry.action === "import-manually" ? <button className="secondary-button" type="button" onClick={() => openStarterSource(entry)} disabled={!isSafeCatalogUrl(manualSourceUrl)}>Open upstream source</button> : null}{entry.action === "unavailable" || devOnly ? <span className="field-help">No install action available.</span> : null}{entry.installed ? <button className="primary-button" type="button" disabled={isBusy || !canUseInstalled} onClick={() => { setSelectedStarterKey(entry.key); if (selected) void recordStarterModel(); }}>{selected ? "Use verified model" : "Select this model first"} <Check size={16} /></button> : null}{!entry.installed && entry.action === "download" ? activeDownload ? <><button className="secondary-button" type="button" disabled={isBusy} onClick={() => void pauseStarterDownload()}><Pause size={16} /> Pause</button><button className="quiet-button" type="button" disabled={isBusy} onClick={() => void cancelStarterDownload()}>Cancel</button></> : pausedDownload ? <><button className="secondary-button" type="button" disabled={isBusy} onClick={() => void resumeStarterDownload()}><RefreshCw size={16} /> Resume</button><button className="quiet-button" type="button" disabled={isBusy} onClick={() => void cancelStarterDownload()}>Cancel</button></> : <button className="primary-button" type="button" disabled={isBusy || !canDownload} onClick={() => void startStarterDownload(entry)}>{terminalDownload ? "Retry download" : "Download starter"} <Download size={16} /></button> : null}</div>
            {active && active.status !== "done" ? <div className="model-download-status" role="status" aria-live="polite"><div className="progress-track"><span style={{ width: `${Math.round(Math.max(0, Math.min(1, active.progress ?? 0)) * 100)}%` }} /></div><small>{active.status_text ?? (active.status === "queued" ? "Queued…" : active.status === "paused" ? "Paused" : `${Math.round((active.progress ?? 0) * 100)}% downloaded`)}{active.error ? ` · ${active.error}` : ""}</small></div> : null}
          </article>;
        })}</div> : null}
        {catalogVerified && starterEntries.length === 0 ? <Callout tone="neutral" title="No chat model is available in this catalog" detail="The verified catalog contains no chat entry authorized for onboarding. Image/video entries are intentionally not substituted for a first chat." /> : null}
        <div className="action-row split-actions"><button className="quiet-button" type="button" onClick={() => setView("diagnostics")}>Open diagnostics</button><div className="button-cluster">{verifiedStarterReady ? <button className="primary-button" type="button" disabled={isBusy} onClick={() => void recordStarterModel()}>Start first local chat <ArrowRight size={17} /></button> : <span className="field-help">{chatAvailable ? "Install a verified starter model to continue." : "A supported chat capability is required before setup can continue."}</span>}</div></div>
      </>
    );
  };

  const renderWorkspace = () => {
    const firstChatBusy = busyAction === "onboarding:first-chat";
    const firstChatReady = Boolean(desktopClient && desktopHandshake && chatAvailable && onboarding.starterModelKey);
    return (
      <>
        <p className="eyebrow">Final step · first local chat</p>
        <h1>Send your first local message.</h1>
        <p className="lede">Your first conversation is the last setup check. Jinx saves the conversation in the local chat store and records only a sanitized completion receipt. The prompt and reply stay out of onboarding state.</p>
        <div className="workspace-handoff"><div className="handoff-icon"><Check size={22} /></div><div><strong>{onboarding.firstChatSessionId ? "First chat can resume safely" : "Runtime connection verified"}</strong><p>{shellState === "ready" ? "The authenticated loopback runtime is ready. Nothing leaves this PC unless you explicitly enable a network tool later." : "The runtime handoff is available, but the local chat capability still needs attention."}</p></div></div>
        <div className="capability-grid">{CAPABILITY_NAMES.map((name) => { const capability = handshake?.capabilities[name]; return <div className="capability-row" key={name}><span className={`status-mark ${capability?.status ?? "pending"}`}>{statusIcon(capability?.status ?? "pending")}</span><span><strong>{name[0].toUpperCase() + name.slice(1)}</strong><small>{capability?.reason ?? (capability?.status === "supported" ? "Available locally" : "Waiting for a verified component")}</small></span></div>; })}</div>
        <div className="folder-form">
          <label htmlFor="first-chat-prompt">First message</label>
          <div className="input-row"><input id="first-chat-prompt" value={firstChatPrompt} onChange={(event) => setFirstChatPrompt(event.target.value.slice(0, 500))} disabled={firstChatBusy} autoComplete="off" /></div>
          <p className="field-help">This message creates a normal durable conversation. If the app restarts, Jinx can detect a completed response and finish setup without sending it twice.</p>
        </div>
        {firstChatStatus ? <div className="empty-check" role="status" aria-live="polite"><LoaderCircle className="spin" size={19} /><span>{firstChatStatus}</span></div> : null}
        {firstChatReply ? <Callout tone="success" title="Local response received" detail={firstChatReply} /> : null}
        {!firstChatReady ? <Callout tone="warning" title="Local chat is not ready" detail="Retry the managed runtime or open Diagnostics. Setup remains unfinished until a verified local response is saved." /> : null}
        <div className="action-row split-actions"><button className="quiet-button" type="button" onClick={() => setView("diagnostics")}>Open diagnostics</button><button className="primary-button" type="button" disabled={isBusy || !firstChatReady} onClick={() => void completeFirstChat()}>{firstChatBusy ? "Waiting for local response…" : onboarding.firstChatSessionId ? "Resume first chat" : "Start first local chat"} <ArrowRight size={17} /></button></div>
      </>
    );
  };

  const renderDiagnostics = () => (
    <>
      <p className="eyebrow">Diagnostics · bounded and local</p>
      <h1>See what Jinx knows.</h1>
      <p className="lede">Diagnostics only shows the managed process, the authenticated handshake, and checks from this setup. It never prints or stores the loopback access token.</p>
      <div className="diagnostic-summary"><span className={`status-mark ${shellState}`}>{statusIcon(shellState)}</span><div><strong>{SHELL_LABELS[shellState]}</strong><p>{shellDiagnostics}</p></div></div>
      <div className="diagnostic-grid"><div><span className="summary-label">Runtime phase</span><strong>{runtimeStatus?.phase ?? "unknown"}</strong><small>{runtimeStatus?.baseUrl ? `Loopback port ${runtimeStatus.port}` : "No endpoint exposed"}</small></div><div><span className="summary-label">Handshake</span><strong>{handshake ? handshake.state : "not checked"}</strong><small>{handshake?.apiVersion ?? "not available"} · {handshake?.runtimeManifestVersion ?? "not available"}</small></div></div>
      {nativeDiagnostics ? <div className="diagnostic-native" aria-live="polite"><div className="diagnostic-grid"><div><span className="summary-label">Native snapshot</span><strong>{nativeDiagnostics.runtime.phase}</strong><small>Collected {nativeDiagnostics.collectedAt}</small></div><div><span className="summary-label">Updater</span><strong>{nativeDiagnostics.updater.phase}</strong><small>Catalog {nativeDiagnostics.updater.currentCatalogVersion}</small></div></div><div className="action-row"><div className="button-cluster">{nativeDiagnostics.repairActions.filter((action) => action.command !== "update_rollback").map((action) => <button className={action.id === "check-again" ? "quiet-button" : "secondary-button"} type="button" key={action.id} disabled={isBusy || action.status !== "supported"} title={action.reason ?? action.description} onClick={() => void runNativeRepair(action)}>{action.label}</button>)}</div></div></div> : null}
      {nativeDiagnosticsError ? <Callout tone="warning" title="Native diagnostics unavailable" detail={nativeDiagnosticsError} /> : null}
      {nativeFileDialogs ? <div className="diagnostic-native support-bundle-review"><p className="summary-label">Support bundle</p><p className="field-help">Review the included facts, then save a sanitized JSON snapshot locally. Nothing is uploaded automatically.</p><div className="support-bundle-lists"><div><strong>Included</strong><span>Versions, component and capability status, plus bounded redacted errors and logs.</span></div><div><strong>Excluded</strong><span>Credentials, tokens, prompts, conversations, media, model weights, databases, and absolute paths.</span></div></div><button className="secondary-button" type="button" disabled={isBusy} onClick={() => void saveNativeSupportBundle()}><Download size={16} />{busyAction === "diagnostics:save-support-bundle" ? "Preparing bundle…" : "Save support bundle"}</button></div> : null}
      {handshake ? <div className="check-list compact">{COMPONENT_NAMES.map((name) => <div className="check-row" key={name}><span className={`status-mark ${handshake.components[name].status}`}>{statusIcon(handshake.components[name].status)}</span><span className="check-copy"><span className="check-label">{name}</span><span className="check-detail">{handshake.components[name].detail ?? "No detail reported."}</span></span></div>)}</div> : null}
      {runtimeStatus?.logTail.length ? <details className="log-details"><summary>Managed runtime log tail</summary><pre>{runtimeStatus.logTail.join("\n")}</pre></details> : null}
      {startupProblem ? <Callout tone={startupProblem.kind === "incompatible" ? "warning" : "danger"} title={startupProblem.kind === "incompatible" ? "Contract mismatch" : "Startup failed"} detail={startupProblem.message} /> : null}
      <UpdateSurface />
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

  if (view === "workspace" && onboarding.completion && desktopClient && desktopHandshake) {
    return (
      <DesktopWorkspaceHost
        client={desktopClient}
        handshake={desktopHandshake}
        runtimeState={shellState}
        runtimeDetail={shellDetail}
        onRetryRuntime={() => void restartRuntime()}
        onActivityChange={updateBackendActivity}
        nativeDialogs={nativeFileDialogs ?? undefined}
      />
    );
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">skip to content</a>
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark"><Logomark size={18} /></span><span><strong>Jinx</strong><small>Private AI on your PC</small></span></div>
        <div className="sidebar-rule" />
        <ProgressRail view={view} onboarding={onboarding} />
        <div className="sidebar-footer"><span>Windows 11 · NVIDIA first</span><span>Desktop beta</span></div>
      </aside>
      <main id="main-content" tabIndex={-1} className="main-content">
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

function snapshotHandshake(payload: DesktopHandshake, secret: string): HandshakeSnapshot {
  const components = {} as HandshakeSnapshot["components"];
  for (const name of COMPONENT_NAMES) {
    const component = payload.components[name];
    components[name] = { status: component.status as ComponentHealth["status"], detail: typeof component.detail === "string" ? safeMessage(component.detail, secret) : null };
  }
  const capabilities = {} as HandshakeSnapshot["capabilities"];
  for (const name of CAPABILITY_NAMES) {
    const capability = payload.capabilities[name];
    capabilities[name] = { status: capability.status as CapabilitySupport["status"], reason: typeof capability.reason === "string" ? safeMessage(capability.reason, secret) : null };
  }
  const allHealthy = COMPONENT_NAMES.every((name) => components[name].status === "healthy");
  const allSupported = CAPABILITY_NAMES.every((name) => capabilities[name].status === "supported");
  return { state: allHealthy && allSupported ? "ready" : "degraded", apiVersion: payload.api_version, runtimeManifestVersion: payload.runtime_manifest_version, components, capabilities };
}

function isStartupProblem(value: unknown): value is StartupProblem {
  return isRecord(value) && (value.kind === "failed" || value.kind === "incompatible") && typeof value.message === "string";
}

function formatBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes) || bytes < 0) return "not available";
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

function formatCatalogTimestamp(value: string | null): string {
  if (!value) return "Not available";
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return value.slice(0, 32);
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(timestamp);
}

function initializeDesktopTheme() {
  try {
    const stored = localStorage.getItem("theme");
    const theme = stored === "light" || stored === "dark"
      ? stored
      : window.matchMedia("(prefers-color-scheme: dark)").matches
        ? "dark"
        : "light";
    document.documentElement.setAttribute("data-theme", theme);
  } catch {
    document.documentElement.setAttribute("data-theme", "light");
  }
}

initializeDesktopTheme();
if (nativeFileDialogs) installNativeFileDialogBridge(nativeFileDialogs);
createRoot(document.getElementById("root")!).render(<App />);
