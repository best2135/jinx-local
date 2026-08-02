import "server-only";

/**
 * Server-only client for the local FastAPI backend (api/). Never call this
 * from client components — the shared secret must stay server-side.
 */

const FASTAPI_URL = process.env.FASTAPI_URL ?? "http://localhost:8000";
const API_SHARED_SECRET = process.env.API_SHARED_SECRET ?? "";

class BackendError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const detail = await res.json().catch(() => ({ detail: res.statusText }));
    throw new BackendError(detail.detail ?? "backend request failed", res.status);
  }
  return res.json() as Promise<T>;
}

async function callBackend<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`${FASTAPI_URL}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Secret": API_SHARED_SECRET,
    },
    body: JSON.stringify(body),
  });
  return handleResponse<T>(res);
}

async function callBackendGet<T>(path: string): Promise<T> {
  const res = await fetch(`${FASTAPI_URL}${path}`, {
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  return handleResponse<T>(res);
}

export interface ChatReply {
  reply: string;
  backend: string;
}

export function sendChatMessage(userId: string, sessionId: string, message: string): Promise<ChatReply> {
  return callBackend<ChatReply>("/chat", { user_id: userId, session_id: sessionId, message });
}

export interface ChatSession {
  id: string;
  title: string;
  updated_at: string;
}

export function listChatSessions(userId: string): Promise<{ sessions: ChatSession[] }> {
  return callBackendGet<{ sessions: ChatSession[] }>(`/chat/sessions?user_id=${encodeURIComponent(userId)}`);
}

export function createChatSession(userId: string): Promise<{ session_id: string }> {
  return callBackend<{ session_id: string }>("/chat/sessions", { user_id: userId });
}

export interface ChatMessage {
  role: string;
  message: string;
  created_at: string;
}

export function getSessionMessages(sessionId: string, userId: string): Promise<{ messages: ChatMessage[] }> {
  return callBackendGet<{ messages: ChatMessage[] }>(
    `/chat/sessions/${sessionId}/messages?user_id=${encodeURIComponent(userId)}`,
  );
}

export async function deleteChatSession(sessionId: string, userId: string): Promise<void> {
  const res = await fetch(`${FASTAPI_URL}/chat/sessions/${sessionId}?user_id=${encodeURIComponent(userId)}`, {
    method: "DELETE",
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  await handleResponse<{ ok: boolean }>(res);
}

export interface ImageResult {
  image_base64: string;
  backend: string;
  model: string;
}

export function generateImage(prompt: string, model: string, userId: string): Promise<ImageResult> {
  return callBackend<ImageResult>("/image", { prompt, model, user_id: userId });
}

export interface ModelInfo {
  key: string;
  label: string;
  hint: string | null;
}

export interface ModelListResult {
  models: ModelInfo[];
}

export function getImageModels(): Promise<ModelListResult> {
  return callBackendGet<ModelListResult>("/image");
}

export function getVideoModels(): Promise<ModelListResult> {
  return callBackendGet<ModelListResult>("/video");
}

export interface VideoJob {
  job_id: string;
}

export function startVideoJob(prompt: string, model: string, userId: string): Promise<VideoJob> {
  return callBackend<VideoJob>("/video", { prompt, model, user_id: userId });
}

export interface VideoJobStatus {
  status: "queued" | "running" | "done" | "error";
  error: string | null;
}

export function getVideoJobStatus(jobId: string): Promise<VideoJobStatus> {
  return callBackendGet<VideoJobStatus>(`/video/status/${jobId}`);
}

/**
 * Raw fetch of the finished video file — not JSON, so this bypasses
 * handleResponse/callBackendGet. The caller (a Route Handler) streams the
 * response straight through to the browser rather than buffering it.
 */
export function fetchVideoResult(jobId: string): Promise<Response> {
  return fetch(`${FASTAPI_URL}/video/result/${jobId}`, {
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
}

export interface GenerationInfo {
  id: string;
  kind: "image" | "video";
  model: string;
  prompt: string;
  created_at: string;
}

export function listArchive(userId: string): Promise<{ generations: GenerationInfo[] }> {
  return callBackendGet<{ generations: GenerationInfo[] }>(`/archive?user_id=${encodeURIComponent(userId)}`);
}

/**
 * Raw fetch of an archived image/video file — mirrors fetchVideoResult, the
 * caller streams the response straight through rather than buffering it.
 */
export function fetchArchiveFile(genId: string, userId: string): Promise<Response> {
  return fetch(`${FASTAPI_URL}/archive/${genId}/file?user_id=${encodeURIComponent(userId)}`, {
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
}

export async function deleteArchiveItem(genId: string, userId: string): Promise<void> {
  const res = await fetch(`${FASTAPI_URL}/archive/${genId}?user_id=${encodeURIComponent(userId)}`, {
    method: "DELETE",
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  await handleResponse<{ ok: boolean }>(res);
}

export interface AssistantSettings {
  name: string;
  system_prompt: string;
}

export function getAssistantSettings(): Promise<AssistantSettings> {
  return callBackendGet<AssistantSettings>("/settings");
}

export async function updateAssistantSettings(name: string, systemPrompt: string): Promise<AssistantSettings> {
  const res = await fetch(`${FASTAPI_URL}/settings`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Secret": API_SHARED_SECRET,
    },
    body: JSON.stringify({ name, system_prompt: systemPrompt }),
  });
  return handleResponse<AssistantSettings>(res);
}

export { BackendError };
