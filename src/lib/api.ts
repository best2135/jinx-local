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

function backendErrorMessage(payload: unknown, fallback: string) {
  if (!payload || typeof payload !== "object") return fallback;
  const candidate = payload as { detail?: unknown; error?: unknown };
  if (typeof candidate.detail === "string" && candidate.detail.trim()) return candidate.detail;
  if (typeof candidate.error === "string" && candidate.error.trim()) return candidate.error;
  return fallback;
}

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const payload = await res.json().catch(() => null);
    throw new BackendError(backendErrorMessage(payload, res.statusText || "backend request failed"), res.status);
  }
  return res.json() as Promise<T>;
}

type JsonObject = Record<string, unknown>;

async function callBackend<T>(path: string, body: JsonObject): Promise<T> {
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

async function callBackendPatch<T>(path: string, body: JsonObject): Promise<T> {
  const res = await fetch(`${FASTAPI_URL}${path}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Secret": API_SHARED_SECRET,
    },
    body: JSON.stringify(body),
  });
  return handleResponse<T>(res);
}

async function callBackendPut<T>(path: string, body: JsonObject): Promise<T> {
  const res = await fetch(`${FASTAPI_URL}${path}`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Secret": API_SHARED_SECRET,
    },
    body: JSON.stringify(body),
  });
  return handleResponse<T>(res);
}

async function callBackendDelete<T>(path: string): Promise<T> {
  const res = await fetch(`${FASTAPI_URL}${path}`, {
    method: "DELETE",
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  return handleResponse<T>(res);
}

export interface ChatReply {
  reply: string;
  backend: string;
  model?: string;
  image?: ChatImageResult | null;
  video?: ChatVideoResult | null;
  image_error?: string | null;
  video_error?: string | null;
  title?: string | null;
  mode?: "chat" | "image_generate" | "image_edit" | "video_generate";
  character_id?: string | null;
  character_name?: string | null;
  memory_changed?: boolean;
}

export type VisualReferenceStatus =
  | "using_character_portrait"
  | "continuing_from_latest_image"
  | "generating_without_reference"
  | "fallback_missing_reference"
  | "model_unsupported";

export interface ChatImageResult {
  generation_id: string;
  prompt: string;
  model: string;
  image_base64: string;
  mode?: "text-to-image" | "image-to-image";
  reference_status?: VisualReferenceStatus | null;
  reference_message?: string | null;
}

export interface ChatVideoResult {
  generation_id: string;
  prompt: string;
  model: string;
}

export interface ChatAttachment {
  kind: "image" | "video";
  generation_id: string;
  prompt: string;
  model: string;
  mode?: "text-to-image" | "image-to-image";
  source?: string;
  reference_status?: VisualReferenceStatus | null;
  reference_message?: string | null;
}

export interface ChatInputImage {
  name: string;
  mime_type: string;
  source_generation_id?: string;
}

export interface ChatInputAttachments {
  kind: "input_images";
  images: ChatInputImage[];
}

export interface ChatRequestOptions {
  allowImageGeneration?: boolean;
  imageModel?: string;
  videoModel?: string;
  imageMode?: "auto" | "chat" | "image_generate" | "image_edit" | "video_generate";
  attachments?: Array<{
    dataBase64: string;
    name?: string;
    mimeType?: string;
    sourceGenerationId?: string;
  }>;
}

export function sendChatMessage(
  userId: string,
  sessionId: string,
  message: string,
  context?: string,
  options: ChatRequestOptions = {},
): Promise<ChatReply> {
  return callBackend<ChatReply>("/chat", {
    user_id: userId,
    session_id: sessionId,
    message,
    ...(context ? { context } : {}),
    ...(options.allowImageGeneration ? { allow_image_generation: true } : {}),
    ...(options.imageModel ? { image_model: options.imageModel } : {}),
    ...(options.videoModel ? { video_model: options.videoModel } : {}),
    ...(options.imageMode && options.imageMode !== "auto" ? { image_mode: options.imageMode } : {}),
    ...(options.attachments?.length
      ? {
          attachments: options.attachments.map((attachment) => ({
            data_base64: attachment.dataBase64,
            ...(attachment.name ? { name: attachment.name } : {}),
            ...(attachment.mimeType ? { mime_type: attachment.mimeType } : {}),
            ...(attachment.sourceGenerationId ? { source_generation_id: attachment.sourceGenerationId } : {}),
          })),
        }
      : {}),
  });
}

export function generateChatScene(
  userId: string,
  sessionId: string,
  imageModel?: string,
): Promise<ChatReply> {
  return callBackend<ChatReply>("/chat/scene", {
    user_id: userId,
    session_id: sessionId,
    ...(imageModel ? { image_model: imageModel } : {}),
  });
}

/**
 * SSE variant of sendChatMessage — the caller (a Route Handler) streams the
 * raw response body straight through rather than buffering it, the same
 * pass-through pattern fetchVideoResult/fetchArchiveFile use.
 */
export function streamChatMessage(
  userId: string,
  sessionId: string,
  message: string,
  context?: string,
  options: ChatRequestOptions = {},
): Promise<Response> {
  return fetch(`${FASTAPI_URL}/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Secret": API_SHARED_SECRET,
    },
    body: JSON.stringify({
      user_id: userId,
      session_id: sessionId,
      message,
      ...(context ? { context } : {}),
      ...(options.allowImageGeneration ? { allow_image_generation: true } : {}),
      ...(options.imageModel ? { image_model: options.imageModel } : {}),
      ...(options.videoModel ? { video_model: options.videoModel } : {}),
      ...(options.imageMode && options.imageMode !== "auto" ? { image_mode: options.imageMode } : {}),
      ...(options.attachments?.length
        ? {
            attachments: options.attachments.map((attachment) => ({
              data_base64: attachment.dataBase64,
              ...(attachment.name ? { name: attachment.name } : {}),
              ...(attachment.mimeType ? { mime_type: attachment.mimeType } : {}),
              ...(attachment.sourceGenerationId ? { source_generation_id: attachment.sourceGenerationId } : {}),
            })),
          }
        : {}),
    }),
  });
}

export interface ChatSession {
  id: string;
  title: string;
  updated_at: string;
  model: string;
  workflow: string;
  pinned: boolean;
  snippet?: string | null;
  internet_enabled?: boolean | null;
  character_id?: string | null;
  character_name?: string | null;
  character_locked?: boolean;
  temperature: number;
  max_output_tokens: number;
}

export function listChatSessions(userId: string, query?: string): Promise<{ sessions: ChatSession[] }> {
  const params = new URLSearchParams({ user_id: userId });
  if (query) params.set("q", query);
  return callBackendGet<{ sessions: ChatSession[] }>(`/chat/sessions?${params.toString()}`);
}

export function createChatSession(
  userId: string,
  model?: string,
  workflow?: string,
  internetEnabled?: boolean,
  characterId?: string,
): Promise<{
  session_id: string;
  model: string;
  workflow: string;
  internet_enabled?: boolean | null;
  character_id?: string | null;
  character_name?: string | null;
  character_locked?: boolean;
  temperature: number;
  max_output_tokens: number;
}> {
  return callBackend("/chat/sessions", {
    user_id: userId,
    ...(model ? { model } : {}),
    ...(workflow ? { workflow } : {}),
    ...(internetEnabled !== undefined ? { internet_enabled: internetEnabled } : {}),
    ...(characterId ? { character_id: characterId } : {}),
  });
}

export interface ChatMessage {
  role: string;
  message: string;
  created_at: string;
  attachment?: ChatAttachment | ChatInputAttachments | null;
}

export function getSessionMessages(
  sessionId: string,
  userId: string,
): Promise<{
  messages: ChatMessage[];
  model: string;
  workflow?: string;
  internet_enabled?: boolean | null;
  character_id?: string | null;
  character_name?: string | null;
  character_locked?: boolean;
  temperature: number;
  max_output_tokens: number;
}> {
  return callBackendGet(
    `/chat/sessions/${sessionId}/messages?user_id=${encodeURIComponent(userId)}`,
  );
}

export interface ChatSessionUpdate {
  model?: string;
  title?: string;
  pinned?: boolean;
  workflow?: string;
  internet_enabled?: boolean | null;
  update_internet?: boolean;
  character_id?: string | null;
  update_character?: boolean;
  temperature?: number;
  max_output_tokens?: number;
}

export function updateChatSession(
  sessionId: string,
  userId: string,
  update: ChatSessionUpdate,
): Promise<ChatSession> {
  return callBackendPatch<ChatSession>(`/chat/sessions/${sessionId}`, { user_id: userId, ...update });
}

export function updateChatSessionModel(
  sessionId: string,
  userId: string,
  model: string,
): Promise<ChatSession> {
  return updateChatSession(sessionId, userId, { model });
}

export function branchChatSession(
  sessionId: string,
  userId: string,
  messageIndex?: number,
): Promise<ChatSession> {
  return callBackend<ChatSession>(`/chat/sessions/${sessionId}/branch`, {
    user_id: userId,
    ...(messageIndex !== undefined ? { message_index: messageIndex } : {}),
  });
}

export async function deleteChatSession(sessionId: string, userId: string): Promise<void> {
  const res = await fetch(`${FASTAPI_URL}/chat/sessions/${sessionId}?user_id=${encodeURIComponent(userId)}`, {
    method: "DELETE",
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  await handleResponse<{ ok: boolean }>(res);
}

export interface WorkspaceConfig {
  configured: boolean;
  root_name: string;
  error: string | null;
  max_file_bytes: number;
}

export interface WorkspaceInfo {
  id: string;
  relative_path: string;
  name: string;
  created_at: string;
  last_opened_at: string;
  active: boolean;
}

export interface WorkspaceEntry {
  name: string;
  path: string;
  kind: "file" | "directory" | "other";
  size: number | null;
  modified_at: number;
  language: string | null;
}

export interface WorkspaceTree {
  path: string;
  entries: WorkspaceEntry[];
  truncated: boolean;
}

export interface WorkspaceFile {
  path: string;
  name: string;
  language: string;
  content: string;
  size: number;
  sha256: string;
  modified_at: number;
}

export function getWorkspaceConfig(): Promise<WorkspaceConfig> {
  return callBackendGet<WorkspaceConfig>("/workspaces/config");
}

export function listWorkspaces(userId = "local"): Promise<{ workspaces: WorkspaceInfo[] }> {
  return callBackendGet<{ workspaces: WorkspaceInfo[] }>(
    `/workspaces?user_id=${encodeURIComponent(userId)}`,
  );
}

export function openWorkspace(relativePath: string, userId = "local"): Promise<WorkspaceInfo> {
  return callBackend<WorkspaceInfo>("/workspaces", { user_id: userId, relative_path: relativePath });
}

export function setWorkspaceActive(
  workspaceId: string,
  active: boolean,
  userId = "local",
): Promise<WorkspaceInfo> {
  return callBackendPatch<WorkspaceInfo>(
    `/workspaces/${encodeURIComponent(workspaceId)}?active=${active ? "true" : "false"}&user_id=${encodeURIComponent(userId)}`,
    {},
  );
}

export function deleteWorkspace(workspaceId: string, userId = "local"): Promise<{ ok: boolean }> {
  return callBackendDelete<{ ok: boolean }>(
    `/workspaces/${encodeURIComponent(workspaceId)}?user_id=${encodeURIComponent(userId)}`,
  );
}

export function getWorkspaceTree(
  workspaceId: string,
  path = "",
  userId = "local",
): Promise<WorkspaceTree> {
  const params = new URLSearchParams({ user_id: userId, path });
  return callBackendGet<WorkspaceTree>(
    `/workspaces/${encodeURIComponent(workspaceId)}/tree?${params.toString()}`,
  );
}

export function getWorkspaceFile(
  workspaceId: string,
  path: string,
  userId = "local",
): Promise<WorkspaceFile> {
  const params = new URLSearchParams({ user_id: userId, path });
  return callBackendGet<WorkspaceFile>(
    `/workspaces/${encodeURIComponent(workspaceId)}/file?${params.toString()}`,
  );
}

export function saveWorkspaceFile(
  workspaceId: string,
  path: string,
  content: string,
  expectedSha256: string | null,
  userId = "local",
): Promise<WorkspaceFile> {
  return callBackendPut<WorkspaceFile>(`/workspaces/${encodeURIComponent(workspaceId)}/file`, {
    user_id: userId,
    path,
    content,
    ...(expectedSha256 ? { expected_sha256: expectedSha256 } : {}),
  });
}

export type WorkspaceEntryMutation =
  | { operation: "create"; parentPath: string; name: string; kind: "file" | "directory" }
  | { operation: "rename"; path: string; name: string }
  | { operation: "delete"; path: string };

export function mutateWorkspaceEntry(
  workspaceId: string,
  mutation: WorkspaceEntryMutation,
  userId = "local",
): Promise<{ ok?: boolean; entry?: WorkspaceEntry }> {
  return callBackend<{ ok?: boolean; entry?: WorkspaceEntry }>(
    `/workspaces/${encodeURIComponent(workspaceId)}/entries`,
    {
      user_id: userId,
      operation: mutation.operation,
      ...(mutation.operation === "create"
        ? { parent_path: mutation.parentPath, name: mutation.name, kind: mutation.kind }
        : { path: mutation.path, ...(mutation.operation === "rename" ? { name: mutation.name } : {}) }),
    },
  );
}

export function searchWorkspace(
  workspaceId: string,
  query: string,
  userId = "local",
): Promise<{ results: Array<{ path: string; line: number | null; preview: string }> }> {
  const params = new URLSearchParams({ user_id: userId, q: query });
  return callBackendGet<{ results: Array<{ path: string; line: number | null; preview: string }> }>(
    `/workspaces/${encodeURIComponent(workspaceId)}/search?${params.toString()}`,
  );
}

export type WorkspaceIndexStatus = "idle" | "queued" | "running" | "ready" | "error";

export interface WorkspaceIndexMeta {
  workspace_id: string;
  status: WorkspaceIndexStatus;
  scanned_files: number;
  indexed_files: number;
  symbol_count: number;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
}

export interface WorkspaceIndexResult {
  path: string;
  line: number | null;
  preview: string;
  kind: "match" | "symbol";
  score: number;
  symbols: Array<{ name: string; line: number; kind: string }>;
}

export function startWorkspaceIndex(workspaceId: string, userId = "local"): Promise<WorkspaceIndexMeta> {
  return callBackend<WorkspaceIndexMeta>(
    `/workspaces/${encodeURIComponent(workspaceId)}/index?user_id=${encodeURIComponent(userId)}`,
    {},
  );
}

export function getWorkspaceIndexStatus(workspaceId: string, userId = "local"): Promise<WorkspaceIndexMeta> {
  return callBackendGet<WorkspaceIndexMeta>(
    `/workspaces/${encodeURIComponent(workspaceId)}/index?user_id=${encodeURIComponent(userId)}`,
  );
}

export function searchWorkspaceIndex(
  workspaceId: string,
  query: string,
  mode: "all" | "symbols" | "references" = "all",
  userId = "local",
): Promise<{ status: WorkspaceIndexMeta; results: WorkspaceIndexResult[] }> {
  const params = new URLSearchParams({ user_id: userId, q: query, mode });
  return callBackendGet<{ status: WorkspaceIndexMeta; results: WorkspaceIndexResult[] }>(
    `/workspaces/${encodeURIComponent(workspaceId)}/intelligence/search?${params.toString()}`,
  );
}

export interface WorkspaceGitSnapshot {
  available: boolean;
  branch: string | null;
  tracking: string | null;
  ahead: number;
  behind: number;
  clean: boolean;
  changes: Array<{ code: string; path: string }>;
  diff: string;
  commits: Array<{ sha: string; date: string; author: string; subject: string }>;
}

export function getWorkspaceGit(workspaceId: string, userId = "local"): Promise<WorkspaceGitSnapshot> {
  return callBackendGet<WorkspaceGitSnapshot>(
    `/workspaces/${encodeURIComponent(workspaceId)}/git?user_id=${encodeURIComponent(userId)}`,
  );
}

export interface WorkspaceTask {
  id: string;
  label: string;
  command: string;
  kind: "script" | "make" | "test" | "check";
  source: string;
}

export function listWorkspaceTasks(workspaceId: string, userId = "local"): Promise<{ tasks: WorkspaceTask[] }> {
  return callBackendGet<{ tasks: WorkspaceTask[] }>(
    `/workspaces/${encodeURIComponent(workspaceId)}/tasks?user_id=${encodeURIComponent(userId)}`,
  );
}

export interface WorkspaceLanguageResponse {
  available: boolean;
  language: string;
  diagnostics: Array<{ severity?: number; message?: string; range?: { start?: { line?: number; character?: number }; end?: { line?: number; character?: number } } }>;
  items: Array<{ label?: string; kind?: number; detail?: string; insertText?: string }>;
}

export function requestWorkspaceLanguage(
  workspaceId: string,
  request: { operation: "diagnostics" | "completion"; path: string; language: string; line?: number; column?: number },
  userId = "local",
): Promise<WorkspaceLanguageResponse> {
  return callBackend<WorkspaceLanguageResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/language`,
    { user_id: userId, ...request },
  );
}

export type CodeAction = "ask" | "explain" | "fix" | "refactor" | "tests" | "document" | "plan";

export interface CodeAssistEdit {
  path: string;
  original_sha256: string;
  proposed_content: string;
  diff: string;
  rationale: string;
}

export interface CodeAssistResponse {
  answer: string;
  action: CodeAction;
  model: string;
  files_considered: string[];
  retrieved_files: string[];
  steps: string[];
  commands: Array<{ command: string; purpose: string }>;
  edits: CodeAssistEdit[];
}

export interface CodeAssistRequest {
  action: CodeAction;
  prompt: string;
  activeFile?: string | null;
  selectedText?: string | null;
  referencedFiles?: string[];
  terminalContext?: string | null;
  contextQuery?: string | null;
  includeProjectContext?: boolean;
}

export function askWorkspaceAssistant(
  workspaceId: string,
  request: CodeAssistRequest,
  userId = "local",
): Promise<CodeAssistResponse> {
  return callBackend<CodeAssistResponse>(
    `/workspaces/${encodeURIComponent(workspaceId)}/assist`,
    {
      user_id: userId,
      action: request.action,
      prompt: request.prompt,
      ...(request.activeFile ? { active_file: request.activeFile } : {}),
      ...(request.selectedText ? { selected_text: request.selectedText } : {}),
      ...(request.referencedFiles?.length ? { referenced_files: request.referencedFiles } : {}),
      ...(request.terminalContext ? { terminal_context: request.terminalContext } : {}),
      ...(request.contextQuery ? { context_query: request.contextQuery } : {}),
      ...(request.includeProjectContext ? { include_project_context: true } : {}),
    },
  );
}

export function askNativeWorkspaceAssistant(
  request: CodeAssistRequest & { files: Array<{ path: string; content: string }> },
): Promise<CodeAssistResponse> {
  return callBackend<CodeAssistResponse>("/workspaces/assist-inline", {
    action: request.action,
    prompt: request.prompt,
    files: request.files,
    ...(request.activeFile ? { active_file: request.activeFile } : {}),
    ...(request.selectedText ? { selected_text: request.selectedText } : {}),
    ...(request.terminalContext ? { terminal_context: request.terminalContext } : {}),
  });
}

export function applyWorkspaceEdit(
  workspaceId: string,
  path: string,
  content: string,
  expectedSha256: string,
  userId = "local",
): Promise<WorkspaceFile> {
  return callBackend<WorkspaceFile>(
    `/workspaces/${encodeURIComponent(workspaceId)}/edits/apply`,
    { user_id: userId, path, content, expected_sha256: expectedSha256 },
  );
}

export interface WorkspaceTerminalStart {
  terminal_id: string;
  token: string;
  expires_in: number;
  websocket_path: string;
}

export function startWorkspaceTerminal(workspaceId: string, userId = "local"): Promise<WorkspaceTerminalStart> {
  return callBackend<WorkspaceTerminalStart>(
    `/workspaces/${encodeURIComponent(workspaceId)}/terminal?user_id=${encodeURIComponent(userId)}`,
    {},
  );
}

export interface ImageJob {
  job_id: string;
  warning?: string | null;
}

export function generateImage(
  prompt: string,
  model: string,
  userId: string,
  width?: number,
  height?: number,
  enhance = true,
  loras: LoraSelection[] = [],
  negativePrompt?: string,
): Promise<ImageJob> {
  return callBackend<ImageJob>("/image", {
    prompt,
    model,
    user_id: userId,
    enhance,
    loras,
    ...(width ? { width } : {}),
    ...(height ? { height } : {}),
    ...(negativePrompt !== undefined ? { negative_prompt: negativePrompt } : {}),
  });
}


export interface ImageJobStatus {
  status: "queued" | "running" | "done" | "error" | "cancelled" | "interrupted";
  error: string | null;
  status_text: string | null;
  progress: number | null;
}

export function getImageJobStatus(jobId: string, userId: string): Promise<ImageJobStatus> {
  return callBackendGet<ImageJobStatus>(`/image/status/${jobId}?user_id=${encodeURIComponent(userId)}`);
}

/**
 * Raw fetch of the finished image file — mirrors fetchVideoResult, the
 * caller streams the response straight through rather than buffering it.
 */
export function fetchImageResult(jobId: string, userId: string, range?: string | null): Promise<Response> {
  const headers: Record<string, string> = { "X-Internal-Secret": API_SHARED_SECRET };
  if (range) headers["Range"] = range;
  return fetch(`${FASTAPI_URL}/image/result/${jobId}?user_id=${encodeURIComponent(userId)}`, { headers });
}

export interface ModelInfo {
  key: string;
  label: string;
  hint: string | null;
  type: string | null;
  lora_family?: string | null;
  installed: boolean;
  size_gb: number | null;
  license: "open" | "gated-hf" | "gated-civitai" | null;
  license_note: string | null;
  source_url: string | null;
  downloadable: boolean;
  capabilities: string[];
  negative_prompt_supported: boolean;
  default_negative_prompt: string | null;
}

export interface ModelListResult {
  models: ModelInfo[];
}

export type LoraRegion = "global" | "left" | "right" | "top" | "bottom";

export interface LoraSelection {
  id: string;
  strength: number;
  region?: LoraRegion;
}


export interface ImageLoraInfo {
  id: string;
  label: string;
  family: "sdxl" | "illustrious" | "flux" | "unconfigured";
  trigger_words: string[];
  default_strength: number;
  installed: boolean;
  compatible_model_keys: string[];
  created_at: string;
  updated_at: string;
}

export interface ImageLoraListResult {
  loras: ImageLoraInfo[];
  max_stack_size: number;
}

export function getImageLoras(): Promise<ImageLoraListResult> {
  return callBackendGet<ImageLoraListResult>("/image/loras");
}

export function updateImageLora(
  id: string,
  input: Pick<ImageLoraInfo, "label" | "family" | "trigger_words" | "default_strength">,
): Promise<ImageLoraInfo> {
  return callBackendPatch<ImageLoraInfo>(`/image/loras/${encodeURIComponent(id)}`, input);
}

export interface ChatModelListResult extends ModelListResult {
  default_model: string;
}

export function getImageModels(): Promise<ModelListResult> {
  return callBackendGet<ModelListResult>("/image");
}

export function getVideoModels(): Promise<ModelListResult> {
  return callBackendGet<ModelListResult>("/video");
}

export function getChatModels(): Promise<ChatModelListResult> {
  return callBackendGet<ChatModelListResult>("/models/chat");
}

export type ModelKind = "image" | "video" | "chat";

export interface ModelDownloadJob {
  job_id: string;
}

export function startModelDownload(kind: ModelKind, key: string, userId = "local"): Promise<ModelDownloadJob> {
  return callBackend<ModelDownloadJob>("/models/download", { kind, key, user_id: userId });
}

export interface ModelDownloadStatus {
  status: "queued" | "running" | "done" | "error";
  progress: number | null;
  status_text: string | null;
  error: string | null;
}

export function getModelDownloadStatus(jobId: string, userId = "local"): Promise<ModelDownloadStatus> {
  return callBackendGet<ModelDownloadStatus>(
    `/models/download/status/${jobId}?user_id=${encodeURIComponent(userId)}`,
  );
}

export function getChatModelStatus(tag: string): Promise<{ installed: boolean }> {
  return callBackendGet<{ installed: boolean }>(`/models/chat-status?tag=${encodeURIComponent(tag)}`);
}

export interface VideoJob {
  job_id: string;
  warning?: string | null;
}

export function startVideoJob(
  prompt: string,
  model: string,
  userId: string,
  sourceImageBase64?: string,
  enhance = true,
  negativePrompt?: string,
): Promise<VideoJob> {
  return callBackend<VideoJob>("/video", {
    prompt,
    model,
    user_id: userId,
    enhance,
    ...(sourceImageBase64 ? { source_image_base64: sourceImageBase64 } : {}),
    ...(negativePrompt !== undefined ? { negative_prompt: negativePrompt } : {}),
  });
}

export function startVideoChainJob(
  prompt: string,
  numClips: number,
  userId: string,
  sourceImageBase64?: string,
  model?: string,
  enhance = true,
  negativePrompt?: string,
): Promise<VideoJob> {
  return callBackend<VideoJob>("/video/chain", {
    prompt,
    num_clips: numClips,
    user_id: userId,
    enhance,
    ...(sourceImageBase64 ? { source_image_base64: sourceImageBase64 } : {}),
    ...(model ? { model } : {}),
    ...(negativePrompt !== undefined ? { negative_prompt: negativePrompt } : {}),
  });
}


export interface VideoJobStatus {
  status: "queued" | "running" | "done" | "error" | "cancelled" | "interrupted";
  error: string | null;
  status_text: string | null;
  progress: number | null;
}

export function getVideoJobStatus(jobId: string, userId: string): Promise<VideoJobStatus> {
  return callBackendGet<VideoJobStatus>(
    `/video/status/${jobId}?user_id=${encodeURIComponent(userId)}`,
  );
}

export interface JobCancelResult {
  ok: boolean;
}

/**
 * Kind-agnostic — works for any job id (video, model download), since
 * cancellation is cooperative at the backend's job_runner/db layer, not
 * per-kind. `ok: false` means the job already reached a terminal status
 * before this request landed — a no-op, not an error.
 */
export function cancelJob(jobId: string, userId: string): Promise<JobCancelResult> {
  return callBackend<JobCancelResult>(`/jobs/${jobId}/cancel?user_id=${encodeURIComponent(userId)}`, {});
}

export interface OperationJob {
  job_id: string;
}

/**
 * Dispatches a cross-modal operation (e.g. "upscale_image", "image_to_video")
 * through the fixed table in api/operations.py — takes an existing archived
 * artifact as input, produces a new one provenance-linked to it.
 */
export function startOperation(
  name: string,
  userId: string,
  inputArtifactId: string,
  options: { prompt?: string; model?: string } = {},
): Promise<OperationJob> {
  return callBackend<OperationJob>(`/operations/${name}`, {
    user_id: userId,
    input_artifact_id: inputArtifactId,
    ...(options.prompt ? { prompt: options.prompt } : {}),
    ...(options.model ? { model: options.model } : {}),
  });
}

/**
 * Raw fetch of the finished video file — not JSON, so this bypasses
 * handleResponse/callBackendGet. The caller (a Route Handler) streams the
 * response straight through to the browser rather than buffering it.
 * `range` is forwarded verbatim so FastAPI's FileResponse (which already
 * supports HTTP Range) can serve partial content for seeking/scrubbing.
 */
export function fetchVideoResult(jobId: string, userId: string, range?: string | null): Promise<Response> {
  const headers: Record<string, string> = { "X-Internal-Secret": API_SHARED_SECRET };
  if (range) headers["Range"] = range;
  return fetch(`${FASTAPI_URL}/video/result/${jobId}?user_id=${encodeURIComponent(userId)}`, { headers });
}

export interface GenerationInfo {
  id: string;
  kind: "image" | "video";
  model: string;
  prompt: string;
  created_at: string;
  job_id?: string | null;
  parent_id?: string | null;
  operation?: string | null;
  params_json?: string | null;
  session_id?: string | null;
}

export function listArchive(userId: string): Promise<{ generations: GenerationInfo[] }> {
  return callBackendGet<{ generations: GenerationInfo[] }>(`/archive?user_id=${encodeURIComponent(userId)}`);
}

/**
 * Raw fetch of an archived image/video file — mirrors fetchVideoResult, the
 * caller streams the response straight through rather than buffering it.
 */
export function fetchArchiveFile(genId: string, userId: string, range?: string | null): Promise<Response> {
  const headers: Record<string, string> = { "X-Internal-Secret": API_SHARED_SECRET };
  if (range) headers["Range"] = range;
  return fetch(`${FASTAPI_URL}/archive/${genId}/file?user_id=${encodeURIComponent(userId)}`, { headers });
}

export async function deleteArchiveItem(genId: string, userId: string): Promise<void> {
  const res = await fetch(`${FASTAPI_URL}/archive/${genId}?user_id=${encodeURIComponent(userId)}`, {
    method: "DELETE",
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  await handleResponse<{ ok: boolean }>(res);
}

export async function deleteAllArchive(userId: string): Promise<{ deleted_count: number }> {
  const res = await fetch(`${FASTAPI_URL}/archive?user_id=${encodeURIComponent(userId)}`, {
    method: "DELETE",
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  return handleResponse<{ ok: boolean; deleted_count: number }>(res);
}

export interface AssistantSettings {
  name: string;
  tagline: string;
  system_prompt: string;
  hf_token: string;
  chat_model: string;
  image_model: string;
  video_model: string;
  internet_enabled: boolean;
  mcp_servers: McpServerConfig[];
  tool_router_model: string;
  default_character_id: string | null;
}

export interface McpServerConfig {
  name: string;
  url: string;
  enabled: boolean;
  credential_ref?: string | null;
}

export interface CharacterInfo {
  id: string;
  user_id: string;
  name: string;
  role: string;
  goal: string;
  backstory: string;
  style_instructions: string;
  model_override: string | null;
  allow_web_search: boolean;
  allow_web_fetch: boolean;
  allowed_mcp_urls: string[];
  lora_defaults: Record<string, LoraSelection[]>;
  import_source: string | null;
  avatar_updated_at: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CharacterInput {
  name: string;
  role: string;
  goal: string;
  backstory?: string;
  style_instructions?: string;
  model_override?: string | null;
  allow_web_search?: boolean;
  allow_web_fetch?: boolean;
  allowed_mcp_urls?: string[];
  lora_defaults?: Record<string, LoraSelection[]>;
}

export interface CharacterNote {
  id: string;
  character_id: string;
  type: "memory" | "lore";
  title: string;
  keywords: string;
  content: string;
  normalized_hash: string;
  source_session_id: string | null;
  auto_generated: boolean;
  created_at: string;
  updated_at: string;
}

export function listCharacters(
  userId: string,
  includeArchived = false,
): Promise<{ characters: CharacterInfo[]; default_character_id: string | null }> {
  const params = new URLSearchParams({ user_id: userId });
  if (includeArchived) params.set("include_archived", "true");
  return callBackendGet(`/characters?${params.toString()}`);
}

export function createCharacter(userId: string, input: CharacterInput): Promise<CharacterInfo> {
  return callBackend("/characters", { user_id: userId, ...input });
}

export function updateCharacter(
  characterId: string,
  userId: string,
  input: Partial<CharacterInput>,
): Promise<CharacterInfo> {
  return callBackendPatch(`/characters/${encodeURIComponent(characterId)}`, {
    user_id: userId,
    ...input,
    ...(Object.prototype.hasOwnProperty.call(input, "model_override")
      ? { update_model_override: true }
      : {}),
  });
}

export function setCharacterArchived(
  characterId: string,
  userId: string,
  archived: boolean,
): Promise<CharacterInfo> {
  return callBackend(`/characters/${encodeURIComponent(characterId)}/${archived ? "archive" : "restore"}`, {
    user_id: userId,
  });
}

export function setDefaultCharacter(userId: string, characterId: string | null) {
  return callBackendPut<{ character_id: string | null }>("/characters/default", {
    user_id: userId,
    character_id: characterId,
  });
}

export function listCharacterNotes(characterId: string, userId: string) {
  return callBackendGet<{ notes: CharacterNote[] }>(
    `/characters/${encodeURIComponent(characterId)}/notes?user_id=${encodeURIComponent(userId)}`,
  );
}

export function createCharacterNote(
  characterId: string,
  userId: string,
  input: Pick<CharacterNote, "type" | "title" | "keywords" | "content">,
) {
  return callBackend<CharacterNote>(`/characters/${encodeURIComponent(characterId)}/notes`, {
    user_id: userId,
    ...input,
  });
}

export function updateCharacterNote(
  characterId: string,
  noteId: string,
  userId: string,
  input: Pick<CharacterNote, "title" | "keywords" | "content">,
) {
  return callBackendPatch<CharacterNote>(
    `/characters/${encodeURIComponent(characterId)}/notes/${encodeURIComponent(noteId)}`,
    { user_id: userId, ...input },
  );
}

export function deleteCharacterNote(characterId: string, noteId: string, userId: string) {
  return callBackendDelete<{ ok: boolean }>(
    `/characters/${encodeURIComponent(characterId)}/notes/${encodeURIComponent(noteId)}?user_id=${encodeURIComponent(userId)}`,
  );
}

export function fetchCharacterAvatar(characterId: string, userId: string): Promise<Response> {
  const params = new URLSearchParams({ user_id: userId });
  return fetch(
    `${FASTAPI_URL}/characters/${encodeURIComponent(characterId)}/avatar?${params.toString()}`,
    { headers: { "X-Internal-Secret": API_SHARED_SECRET } },
  );
}

export async function updateCharacterAvatar(
  characterId: string,
  userId: string,
  data: ArrayBuffer,
  contentType: string,
): Promise<CharacterInfo> {
  const params = new URLSearchParams({ user_id: userId });
  const response = await fetch(
    `${FASTAPI_URL}/characters/${encodeURIComponent(characterId)}/avatar?${params.toString()}`,
    {
      method: "PUT",
      headers: {
        "Content-Type": contentType,
        "X-Internal-Secret": API_SHARED_SECRET,
      },
      body: data,
    },
  );
  return handleResponse<CharacterInfo>(response);
}

export async function deleteCharacterAvatar(
  characterId: string,
  userId: string,
): Promise<CharacterInfo> {
  const params = new URLSearchParams({ user_id: userId });
  const response = await fetch(
    `${FASTAPI_URL}/characters/${encodeURIComponent(characterId)}/avatar?${params.toString()}`,
    {
      method: "DELETE",
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
    },
  );
  return handleResponse<CharacterInfo>(response);
}

export function deleteCharacter(characterId: string, userId: string): Promise<{ ok: boolean }> {
  return callBackendDelete<{ ok: boolean }>(
    `/characters/${encodeURIComponent(characterId)}?user_id=${encodeURIComponent(userId)}`,
  );
}

export function importBrowserCharacterContext(
  userId: string,
  input: {
    assistant_name: string;
    persona: string;
    memories: string[];
    lore: Array<{ id: string; title: string; keywords: string; content: string }>;
    active_session_id?: string;
  },
) {
  return callBackend<{ character: CharacterInfo; created: boolean; attached: boolean }>(
    "/characters/import-context",
    { user_id: userId, ...input },
  );
}

export function getAssistantSettings(): Promise<AssistantSettings> {
  return callBackendGet<AssistantSettings>("/settings");
}

export async function updateAssistantSettings(
  name: string,
  tagline: string,
  systemPrompt: string,
  hfToken: string,
  chatModel: string,
  imageModel = "",
  videoModel = "",
  internetEnabled = false,
  mcpServers: McpServerConfig[] = [],
  toolRouterModel = "qwen3.5:9b",
): Promise<AssistantSettings> {
  const res = await fetch(`${FASTAPI_URL}/settings`, {
    method: "PUT",
    headers: {
      "Content-Type": "application/json",
      "X-Internal-Secret": API_SHARED_SECRET,
    },
    body: JSON.stringify({
      name,
      tagline,
      system_prompt: systemPrompt,
      hf_token: hfToken,
      chat_model: chatModel,
      image_model: imageModel,
      video_model: videoModel,
      internet_enabled: internetEnabled,
      mcp_servers: mcpServers,
      tool_router_model: toolRouterModel,
    }),
  });
  return handleResponse<AssistantSettings>(res);
}

export interface PairingStart {
  code: string;
  expires_at: string;
}

export function startPairing(): Promise<PairingStart> {
  return callBackend<PairingStart>("/pairing/start", {});
}

export interface PairingComplete {
  device_id: string;
  token: string;
}

export function completePairing(code: string, deviceName: string): Promise<PairingComplete> {
  return callBackend<PairingComplete>("/pairing/complete", { code, device_name: deviceName });
}

export interface DeviceValidation {
  valid: boolean;
  device_id: string | null;
}

export function validateDevice(token: string): Promise<DeviceValidation> {
  return callBackend<DeviceValidation>("/devices/validate", { token });
}

export interface DeviceInfo {
  id: string;
  name: string;
  created_at: string;
  last_seen_at: string;
  revoked: boolean;
}

export function listDevices(): Promise<{ devices: DeviceInfo[] }> {
  return callBackendGet<{ devices: DeviceInfo[] }>("/devices");
}

export async function revokeDevice(deviceId: string): Promise<void> {
  const res = await fetch(`${FASTAPI_URL}/devices/${deviceId}`, {
    method: "DELETE",
    headers: { "X-Internal-Secret": API_SHARED_SECRET },
  });
  await handleResponse<{ ok: boolean }>(res);
}

export interface GpuInfo {
  index: number;
  name: string;
  utilization_pct: number;
  vram_used_mb: number;
  vram_total_mb: number;
  temp_c: number;
}

export interface ContainerInfo {
  name: string;
  status: "healthy" | "down";
}

export interface SystemHealth {
  gpu: GpuInfo[];
  containers: ContainerInfo[];
}

export function getSystemHealth(): Promise<SystemHealth> {
  return callBackendGet<SystemHealth>("/system/health");
}

export { BackendError };
