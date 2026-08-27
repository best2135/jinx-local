"use client";

import {
  createContext,
  startTransition,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import type { LoraSelection } from "@/lib/api";

interface ImageResult {
  imageBase64: string;
  backend: string;
  model: string;
  prompt: string;
  filename: string;
}

type JobStatus = "queued" | "running" | "done" | "error" | "cancelled" | "interrupted";
type ModelKind = "image" | "video" | "chat";

/** Mirrors api/job_states.py's TERMINAL_STATUSES — a job in any of these
 * states is done polling for, whether it got there via this tab's own
 * "Cancel" button or another client (e.g. a future mobile cancel action). */
const TERMINAL_JOB_STATUSES: ReadonlySet<JobStatus> = new Set(["done", "error", "cancelled", "interrupted"]);

const POLL_INTERVAL_MS = 4000;
const MODEL_DOWNLOAD_POLL_INTERVAL_MS = 2000;

/** "auto" defers to the selected model's own registry default (see api/models/image.json). */
export const IMAGE_RESOLUTIONS = [
  { value: "auto", label: "Auto (model default)" },
  { value: "1024x1024", label: "Square — 1024 × 1024" },
  { value: "896x1152", label: "Portrait — 896 × 1152" },
  { value: "832x1216", label: "Portrait tall — 832 × 1216" },
  { value: "1152x896", label: "Landscape — 1152 × 896" },
  { value: "1216x832", label: "Landscape wide — 1216 × 832" },
  { value: "1248x1824", label: "Portrait XL — 1248 × 1824" },
] as const;

function parseResolution(resolution: string): { width: number; height: number } | null {
  const match = /^(\d+)x(\d+)$/.exec(resolution);
  if (!match) return null;
  return { width: Number(match[1]), height: Number(match[2]) };
}

interface ImageState {
  prompt: string;
  setPrompt: (v: string) => void;
  negativePrompt: string;
  setNegativePrompt: (v: string) => void;
  customizeNegativePrompt: boolean;
  setCustomizeNegativePrompt: (v: boolean) => void;
  model: string;
  setModel: (v: string) => void;
  resolution: string;
  setResolution: (v: string) => void;
  enhance: boolean;
  setEnhance: (v: boolean) => void;
  loras: LoraSelection[];
  setLoras: (v: LoraSelection[]) => void;
  pending: boolean;
  error: string | null;
  warning: string | null;
  result: ImageResult | null;
  jobStatus: JobStatus | null;
  cancelling: boolean;
  generate: () => Promise<void>;
  cancel: () => Promise<void>;
}

interface VideoState {
  prompt: string;
  setPrompt: (v: string) => void;
  negativePrompt: string;
  setNegativePrompt: (v: string) => void;
  customizeNegativePrompt: boolean;
  setCustomizeNegativePrompt: (v: boolean) => void;
  model: string;
  setModel: (v: string) => void;
  sourceImageBase64: string | null;
  setSourceImage: (v: string | null) => void;
  numClips: number;
  setNumClips: (v: number) => void;
  enhance: boolean;
  setEnhance: (v: boolean) => void;
  submitting: boolean;
  error: string | null;
  warning: string | null;
  jobId: string | null;
  jobStatus: JobStatus | null;
  statusText: string | null;
  progress: number | null;
  cancelling: boolean;
  generate: () => Promise<void>;
  generateChain: () => Promise<void>;
  cancel: () => Promise<void>;
}

interface ModelDownloadState {
  kind: ModelKind | null;
  key: string | null;
  status: JobStatus | null;
  progress: number | null;
  statusText: string | null;
  error: string | null;
  start: (kind: ModelKind, key: string) => Promise<void>;
}

const GenerationContext = createContext<{ image: ImageState; video: VideoState; models: ModelDownloadState } | null>(
  null,
);

/**
 * Holds image/video generation state above the routed page components, in
 * the root layout — which stays mounted across client-side navigation, unlike
 * the /image and /video page trees. Without this, navigating away mid-generation
 * unmounts the component that owns the in-flight fetch/poll state, so the
 * result either gets dropped (image) or the status-poll interval gets torn
 * down (video) even though the backend job keeps running.
 */
export function GenerationProvider({ children }: { children: ReactNode }) {
  const [imagePrompt, setImagePrompt] = useState("");
  const [imageNegativePrompt, setImageNegativePrompt] = useState("");
  const [imageCustomizeNegativePrompt, setImageCustomizeNegativePrompt] = useState(false);
  const [imageModel, setImageModel] = useState("");
  const [imageResolution, setImageResolution] = useState("auto");
  const [imageEnhance, setImageEnhance] = useState(true);
  const [imageLoras, setImageLoras] = useState<LoraSelection[]>([]);
  const [imageSubmitting, setImageSubmitting] = useState(false);
  const [imageError, setImageError] = useState<string | null>(null);
  const [imageWarning, setImageWarning] = useState<string | null>(null);
  const [imageResult, setImageResult] = useState<ImageResult | null>(null);
  const [imageJob, setImageJob] = useState<{ jobId: string; model: string; prompt: string } | null>(null);
  const [imageJobStatus, setImageJobStatus] = useState<JobStatus | null>(null);
  const [imageCancelling, setImageCancelling] = useState(false);

  const [videoPrompt, setVideoPrompt] = useState("");
  const [videoNegativePrompt, setVideoNegativePrompt] = useState("");
  const [videoCustomizeNegativePrompt, setVideoCustomizeNegativePrompt] = useState(false);
  const [videoModel, setVideoModel] = useState("");
  const [videoSourceImage, setVideoSourceImage] = useState<string | null>(null);
  const [numClips, setNumClips] = useState(4);
  const [videoEnhance, setVideoEnhance] = useState(true);

  const [videoSubmitting, setVideoSubmitting] = useState(false);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [videoWarning, setVideoWarning] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobStatus, setJobStatus] = useState<JobStatus | null>(null);
  const [jobStatusText, setJobStatusText] = useState<string | null>(null);
  const [jobProgress, setJobProgress] = useState<number | null>(null);

  const [modelKind, setModelKind] = useState<ModelKind | null>(null);
  const [modelKey, setModelKey] = useState<string | null>(null);
  const [modelJobId, setModelJobId] = useState<string | null>(null);
  const [modelStatus, setModelStatus] = useState<JobStatus | null>(null);
  const [modelProgress, setModelProgress] = useState<number | null>(null);
  const [modelStatusText, setModelStatusText] = useState<string | null>(null);
  const [modelError, setModelError] = useState<string | null>(null);

  useEffect(() => {
    if (!modelJobId || (modelStatus && TERMINAL_JOB_STATUSES.has(modelStatus))) return;
    let cancelled = false;

    async function poll() {
      try {
        const res = await fetch(`/api/models/download/status/${modelJobId}`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.error ?? "couldn't check download status");
        if (cancelled) return;
        setModelStatus(data.status);
        setModelProgress(data.progress ?? null);
        setModelStatusText(data.status_text ?? null);
        if (data.status === "error") setModelError(data.error ?? "download failed");
      } catch (err) {
        if (!cancelled) {
          setModelError(err instanceof Error ? err.message : "couldn't check download status");
          setModelStatus("error");
        }
      }
    }

    const id = setInterval(() => void poll(), MODEL_DOWNLOAD_POLL_INTERVAL_MS);
    void poll();
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [modelJobId, modelStatus]);

  const startModelDownload = useCallback(async (kind: ModelKind, key: string) => {
    setModelKind(kind);
    setModelKey(key);
    setModelJobId(null);
    setModelStatus(null);
    setModelProgress(null);
    setModelStatusText(null);
    setModelError(null);

    try {
      const res = await fetch("/api/models/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, key }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start download");
      setModelJobId(data.job_id);
      setModelStatus("queued");
    } catch (err) {
      setModelError(err instanceof Error ? err.message : "couldn't start download");
      setModelStatus("error");
    }
  }, []);

  const [videoCancelling, setVideoCancelling] = useState(false);

  useEffect(() => {
    if (!jobId || (jobStatus && TERMINAL_JOB_STATUSES.has(jobStatus))) return;
    let stopped = false;

    async function poll() {
      try {
        const res = await fetch(`/api/video/status/${jobId}`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.error ?? "couldn't check status");
        if (stopped) return;
        setJobStatus(data.status);
        setJobStatusText(data.status_text ?? null);
        setJobProgress(data.progress ?? null);
        if (data.status === "error") setVideoError(data.error ?? "generation failed");
        if (TERMINAL_JOB_STATUSES.has(data.status)) setVideoCancelling(false);
      } catch (err) {
        if (!stopped) {
          setVideoError(err instanceof Error ? err.message : "couldn't check status");
          setJobStatus("error");
          setVideoCancelling(false);
        }
      }
    }

    const id = setInterval(() => void poll(), POLL_INTERVAL_MS);
    void poll();
    return () => {
      stopped = true;
      clearInterval(id);
    };
  }, [jobId, jobStatus]);

  useEffect(() => {
    if (!imageJob || (imageJobStatus && TERMINAL_JOB_STATUSES.has(imageJobStatus))) return;
    let stopped = false;

    async function loadResult(jobId: string, model: string, prompt: string) {
      try {
        const fileRes = await fetch(`/api/image/result/${jobId}`);
        if (!fileRes.ok) throw new Error("couldn't load the generated image");
        const blob = await fileRes.blob();
        const dataUrl = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result as string);
          reader.onerror = () => reject(reader.error ?? new Error("couldn't read the generated image"));
          reader.readAsDataURL(blob);
        });
        if (stopped) return;
        startTransition(() => {
          setImageResult({
            imageBase64: dataUrl.split(",")[1] ?? "",
            backend: "local",
            model,
            prompt,
            filename: `jinx-${model}-${Date.now()}.png`,
          });
        });
      } catch (err) {
        if (!stopped) setImageError(err instanceof Error ? err.message : "couldn't load the generated image");
      }
    }

    async function poll() {
      try {
        const res = await fetch(`/api/image/status/${imageJob!.jobId}`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.error ?? "couldn't check status");
        if (stopped) return;
        if (data.status === "error") setImageError(data.error ?? "generation failed");
        // Load the result BEFORE publishing the terminal "done" status.
        // imageJobStatus is this effect's own dependency — setting it first
        // would let React re-run the effect (and its cleanup, which sets
        // `stopped = true`) while loadResult's fetch/blob/FileReader chain
        // is still in flight on this exact closure, silently discarding an
        // already-fetched image: the file lands in the archive (the backend
        // job really did finish) but setImageResult never runs, so the page
        // never shows it.
        if (data.status === "done") await loadResult(imageJob!.jobId, imageJob!.model, imageJob!.prompt);
        if (stopped) return;
        setImageJobStatus(data.status);
        if (TERMINAL_JOB_STATUSES.has(data.status)) setImageCancelling(false);
      } catch (err) {
        if (!stopped) {
          setImageError(err instanceof Error ? err.message : "couldn't check status");
          setImageJobStatus("error");
          setImageCancelling(false);
        }
      }
    }

    const id = setInterval(() => void poll(), POLL_INTERVAL_MS);
    void poll();
    return () => {
      stopped = true;
      clearInterval(id);
    };
  }, [imageJob, imageJobStatus]);

  const generateImage = useCallback(async () => {
    const trimmed = imagePrompt.trim();
    if (!trimmed || !imageModel || imageSubmitting) return;

    setImageSubmitting(true);
    setImageError(null);
    setImageWarning(null);
    setImageResult(null);
    setImageJob(null);
    setImageJobStatus(null);
    setImageCancelling(false);

    try {
      const size = parseResolution(imageResolution);
      const res = await fetch("/api/image", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: trimmed,
          model: imageModel,
          enhance: imageEnhance,
          loras: imageLoras,
          ...(imageCustomizeNegativePrompt ? { negativePrompt: imageNegativePrompt.trim() } : {}),
          ...(size ? { width: size.width, height: size.height } : {}),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start generation");
      setImageJob({ jobId: data.job_id, model: imageModel, prompt: trimmed });
      setImageJobStatus("queued");
      setImageWarning(data.warning ?? null);
    } catch (err) {
      setImageError(err instanceof Error ? err.message : "couldn't start generation, try again in a sec");
    } finally {
      setImageSubmitting(false);
    }
  }, [
    imagePrompt,
    imageNegativePrompt,
    imageCustomizeNegativePrompt,
    imageModel,
    imageResolution,
    imageEnhance,
    imageLoras,
    imageSubmitting,
  ]);

  const cancelImageJob = useCallback(async () => {
    if (!imageJob || imageCancelling) return;
    setImageCancelling(true);
    try {
      const res = await fetch(`/api/jobs/${imageJob.jobId}/cancel`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't cancel generation");
      // ok: false means the job already reached a terminal status before this
      // request landed — the next poll tick clears imageCancelling itself.
      if (!data.ok) setImageCancelling(false);
    } catch (err) {
      setImageCancelling(false);
      setImageError(err instanceof Error ? err.message : "couldn't cancel generation");
    }
  }, [imageJob, imageCancelling]);

  const generateVideo = useCallback(async () => {
    const trimmed = videoPrompt.trim();
    if (!trimmed || !videoModel || videoSubmitting) return;

    setVideoSubmitting(true);
    setVideoError(null);
    setVideoWarning(null);
    setJobId(null);
    setJobStatus(null);
    setJobStatusText(null);
    setJobProgress(null);

    try {
      const res = await fetch("/api/video", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: trimmed,
          model: videoModel,
          enhance: videoEnhance,
          ...(videoSourceImage ? { sourceImageBase64: videoSourceImage } : {}),
          ...(videoCustomizeNegativePrompt ? { negativePrompt: videoNegativePrompt.trim() } : {}),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start generation");
      setJobId(data.job_id);
      setJobStatus("queued");
      setVideoWarning(data.warning ?? null);
    } catch (err) {
      setVideoError(err instanceof Error ? err.message : "couldn't start generation");
    } finally {
      setVideoSubmitting(false);
    }
  }, [
    videoPrompt,
    videoNegativePrompt,
    videoCustomizeNegativePrompt,
    videoModel,
    videoSourceImage,
    videoEnhance,
    videoSubmitting,
  ]);

  const generateChain = useCallback(async () => {
    const trimmed = videoPrompt.trim();
    if (!trimmed || videoSubmitting) return;

    setVideoSubmitting(true);
    setVideoError(null);
    setVideoWarning(null);
    setJobId(null);
    setJobStatus(null);
    setJobStatusText(null);
    setJobProgress(null);

    try {
      const res = await fetch("/api/video/chain", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: trimmed,
          numClips,
          model: videoModel,
          enhance: videoEnhance,
          ...(videoSourceImage ? { sourceImageBase64: videoSourceImage } : {}),
          ...(videoCustomizeNegativePrompt ? { negativePrompt: videoNegativePrompt.trim() } : {}),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start generation");
      setJobId(data.job_id);
      setJobStatus("queued");
      setVideoWarning(data.warning ?? null);
    } catch (err) {
      setVideoError(err instanceof Error ? err.message : "couldn't start generation");
    } finally {
      setVideoSubmitting(false);
    }
  }, [
    videoPrompt,
    videoNegativePrompt,
    videoCustomizeNegativePrompt,
    videoModel,
    videoSourceImage,
    numClips,
    videoEnhance,
    videoSubmitting,
  ]);

  const cancelVideoJob = useCallback(async () => {
    if (!jobId || videoCancelling) return;
    setVideoCancelling(true);
    try {
      const res = await fetch(`/api/jobs/${jobId}/cancel`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't cancel generation");
      // ok: false means the job already reached a terminal status before this
      // request landed — the next poll tick will pick that up and clear
      // videoCancelling itself, so nothing else to do here.
      if (!data.ok) setVideoCancelling(false);
    } catch (err) {
      setVideoCancelling(false);
      setVideoError(err instanceof Error ? err.message : "couldn't cancel generation");
    }
  }, [jobId, videoCancelling]);

  const value = useMemo(
    () => ({
      image: {
        prompt: imagePrompt,
        setPrompt: setImagePrompt,
        negativePrompt: imageNegativePrompt,
        setNegativePrompt: setImageNegativePrompt,
        customizeNegativePrompt: imageCustomizeNegativePrompt,
        setCustomizeNegativePrompt: setImageCustomizeNegativePrompt,
        model: imageModel,
        setModel: setImageModel,
        resolution: imageResolution,
        setResolution: setImageResolution,
        enhance: imageEnhance,
        setEnhance: setImageEnhance,
        loras: imageLoras,
        setLoras: setImageLoras,
        pending: imageSubmitting || imageJobStatus === "queued" || imageJobStatus === "running",
        error: imageError,
        warning: imageWarning,
        result: imageResult,
        jobStatus: imageJobStatus,
        cancelling: imageCancelling,
        generate: generateImage,
        cancel: cancelImageJob,
      },
      video: {
        prompt: videoPrompt,
        setPrompt: setVideoPrompt,
        negativePrompt: videoNegativePrompt,
        setNegativePrompt: setVideoNegativePrompt,
        customizeNegativePrompt: videoCustomizeNegativePrompt,
        setCustomizeNegativePrompt: setVideoCustomizeNegativePrompt,
        model: videoModel,
        setModel: setVideoModel,
        sourceImageBase64: videoSourceImage,
        setSourceImage: setVideoSourceImage,
        numClips,
        setNumClips,
        enhance: videoEnhance,
        setEnhance: setVideoEnhance,
        submitting: videoSubmitting,
        error: videoError,
        warning: videoWarning,
        jobId,
        jobStatus,
        statusText: jobStatusText,
        progress: jobProgress,
        cancelling: videoCancelling,
        generate: generateVideo,
        generateChain,
        cancel: cancelVideoJob,
      },
      models: {
        kind: modelKind,
        key: modelKey,
        status: modelStatus,
        progress: modelProgress,
        statusText: modelStatusText,
        error: modelError,
        start: startModelDownload,
      },
    }),
    [
      imagePrompt,
      imageNegativePrompt,
      imageCustomizeNegativePrompt,
      imageModel,
      imageResolution,
      imageEnhance,
      imageLoras,
      imageSubmitting,
      imageJobStatus,
      imageError,
      imageWarning,
      imageResult,
      imageCancelling,
      generateImage,
      cancelImageJob,
      videoPrompt,
      videoNegativePrompt,
      videoCustomizeNegativePrompt,
      videoModel,
      videoSourceImage,
      numClips,
      videoEnhance,
      videoSubmitting,
      videoError,
      videoWarning,
      modelKind,
      modelKey,
      modelStatus,
      modelProgress,
      modelStatusText,
      modelError,
      startModelDownload,
      jobId,
      jobStatus,
      jobStatusText,
      jobProgress,
      videoCancelling,
      generateVideo,
      generateChain,
      cancelVideoJob,
    ],
  );


  return <GenerationContext.Provider value={value}>{children}</GenerationContext.Provider>;
}

export function useGeneration() {
  const ctx = useContext(GenerationContext);
  if (!ctx) throw new Error("useGeneration must be used within GenerationProvider");
  return ctx;
}
