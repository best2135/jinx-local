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

interface ImageResult {
  imageBase64: string;
  backend: string;
  model: string;
  prompt: string;
  filename: string;
}

type JobStatus = "queued" | "running" | "done" | "error";
type ModelKind = "image" | "video" | "chat";

const POLL_INTERVAL_MS = 4000;
const MODEL_DOWNLOAD_POLL_INTERVAL_MS = 2000;

interface ImageState {
  prompt: string;
  setPrompt: (v: string) => void;
  model: string;
  setModel: (v: string) => void;
  pending: boolean;
  error: string | null;
  result: ImageResult | null;
  generate: () => Promise<void>;
}

interface VideoState {
  prompt: string;
  setPrompt: (v: string) => void;
  model: string;
  setModel: (v: string) => void;
  submitting: boolean;
  error: string | null;
  jobId: string | null;
  jobStatus: JobStatus | null;
  generate: () => Promise<void>;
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
  const [imageModel, setImageModel] = useState("");
  const [imagePending, setImagePending] = useState(false);
  const [imageError, setImageError] = useState<string | null>(null);
  const [imageResult, setImageResult] = useState<ImageResult | null>(null);

  const [videoPrompt, setVideoPrompt] = useState("");
  const [videoModel, setVideoModel] = useState("");
  const [videoSubmitting, setVideoSubmitting] = useState(false);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobStatus, setJobStatus] = useState<JobStatus | null>(null);

  const [modelKind, setModelKind] = useState<ModelKind | null>(null);
  const [modelKey, setModelKey] = useState<string | null>(null);
  const [modelJobId, setModelJobId] = useState<string | null>(null);
  const [modelStatus, setModelStatus] = useState<JobStatus | null>(null);
  const [modelProgress, setModelProgress] = useState<number | null>(null);
  const [modelStatusText, setModelStatusText] = useState<string | null>(null);
  const [modelError, setModelError] = useState<string | null>(null);

  useEffect(() => {
    if (!modelJobId || modelStatus === "done" || modelStatus === "error") return;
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

  useEffect(() => {
    if (!jobId || jobStatus === "done" || jobStatus === "error") return;
    let cancelled = false;

    async function poll() {
      try {
        const res = await fetch(`/api/video/status/${jobId}`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.error ?? "couldn't check status");
        if (cancelled) return;
        setJobStatus(data.status);
        if (data.status === "error") setVideoError(data.error ?? "generation failed");
      } catch (err) {
        if (!cancelled) {
          setVideoError(err instanceof Error ? err.message : "couldn't check status");
          setJobStatus("error");
        }
      }
    }

    const id = setInterval(() => void poll(), POLL_INTERVAL_MS);
    void poll();
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [jobId, jobStatus]);

  const generateImage = useCallback(async () => {
    const trimmed = imagePrompt.trim();
    if (!trimmed || !imageModel || imagePending) return;

    setImagePending(true);
    setImageError(null);
    setImageResult(null);

    try {
      const res = await fetch("/api/image", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: trimmed, model: imageModel }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "generation failed");
      startTransition(() => {
        setImageResult({
          imageBase64: data.image_base64,
          backend: data.backend,
          model: data.model,
          prompt: trimmed,
          filename: `jinx-${data.model}-${Date.now()}.png`,
        });
      });
    } catch (err) {
      setImageResult(null);
      setImageError(err instanceof Error ? err.message : "generation failed, try again in a sec");
    } finally {
      setImagePending(false);
    }
  }, [imagePrompt, imageModel, imagePending]);

  const generateVideo = useCallback(async () => {
    const trimmed = videoPrompt.trim();
    if (!trimmed || !videoModel || videoSubmitting) return;

    setVideoSubmitting(true);
    setVideoError(null);
    setJobId(null);
    setJobStatus(null);

    try {
      const res = await fetch("/api/video", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: trimmed, model: videoModel }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error ?? "couldn't start generation");
      setJobId(data.job_id);
      setJobStatus("queued");
    } catch (err) {
      setVideoError(err instanceof Error ? err.message : "couldn't start generation");
    } finally {
      setVideoSubmitting(false);
    }
  }, [videoPrompt, videoModel, videoSubmitting]);

  const value = useMemo(
    () => ({
      image: {
        prompt: imagePrompt,
        setPrompt: setImagePrompt,
        model: imageModel,
        setModel: setImageModel,
        pending: imagePending,
        error: imageError,
        result: imageResult,
        generate: generateImage,
      },
      video: {
        prompt: videoPrompt,
        setPrompt: setVideoPrompt,
        model: videoModel,
        setModel: setVideoModel,
        submitting: videoSubmitting,
        error: videoError,
        jobId,
        jobStatus,
        generate: generateVideo,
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
      imageModel,
      imagePending,
      imageError,
      imageResult,
      generateImage,
      videoPrompt,
      videoModel,
      videoSubmitting,
      videoError,
      modelKind,
      modelKey,
      modelStatus,
      modelProgress,
      modelStatusText,
      modelError,
      startModelDownload,
      jobId,
      jobStatus,
      generateVideo,
    ],
  );

  return <GenerationContext.Provider value={value}>{children}</GenerationContext.Provider>;
}

export function useGeneration() {
  const ctx = useContext(GenerationContext);
  if (!ctx) throw new Error("useGeneration must be used within GenerationProvider");
  return ctx;
}
