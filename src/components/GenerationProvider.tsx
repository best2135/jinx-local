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

const POLL_INTERVAL_MS = 4000;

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

const GenerationContext = createContext<{ image: ImageState; video: VideoState } | null>(null);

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
    if (!trimmed || imagePending) return;

    setImagePending(true);
    setImageError(null);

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
      setImageError(err instanceof Error ? err.message : "generation failed, try again in a sec");
    } finally {
      setImagePending(false);
    }
  }, [imagePrompt, imageModel, imagePending]);

  const generateVideo = useCallback(async () => {
    const trimmed = videoPrompt.trim();
    if (!trimmed || videoSubmitting) return;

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
