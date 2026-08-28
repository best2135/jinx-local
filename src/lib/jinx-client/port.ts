import type {
  ArchiveGeneration,
  BackupImportResult,
  BackupReview,
  CharacterImportContextInput,
  CharacterImportContextResult,
  ChatReply,
  ChatSession,
  ChatSessionCreateResult,
  ChatSessionDetail,
  ChatSessionUpdate,
  ChatStreamHandlers,
  ChatStreamInput,
  DesktopHandshake,
  JinxCharacterInfo,
  JinxImageJob,
  JinxImageJobStatus,
  JinxImageLoraList,
  JinxModelDownloadStatus,
  JinxModelKind,
  JinxModelInfo,
  ModelCatalogAcceptance,
  ModelCatalogDownloadStatus,
  ModelCatalogSnapshot,
  DiagnosticsSnapshot,
} from "./types";

export type ArchiveOperationName = "upscale_image" | "image_to_video";

export interface RunArchiveOperationInput {
  name: ArchiveOperationName;
  inputArtifactId: string;
  model?: string;
}

export interface ArchivePort {
  clear(): Promise<void>;
  delete(id: string): Promise<void>;
  list(): Promise<ArchiveGeneration[]>;
  readArtifact(id: string): Promise<Blob>;
  runOperation(input: RunArchiveOperationInput): Promise<void>;
}

export interface DiagnosticsPort {
  get(): Promise<DiagnosticsSnapshot>;
  createSupportBundle(): Promise<Blob>;
}

export interface BackupPort {
  export(includeMedia?: boolean): Promise<Blob>;
  inspect(file: Blob, filename?: string): Promise<BackupReview>;
  import(file: Blob, filename?: string): Promise<BackupImportResult>;
}

export interface ModelCatalogPort {
  get(): Promise<ModelCatalogSnapshot>;
  refresh(): Promise<ModelCatalogSnapshot>;
  accept(key: string): Promise<ModelCatalogAcceptance>;
  startDownload(key: string): Promise<{ job_id: string }>;
  getDownloadStatus(jobId: string): Promise<ModelCatalogDownloadStatus>;
  cancelDownload(jobId: string): Promise<{ ok: boolean }>;
}

export interface ChatPort {
  listSessions(query?: string, signal?: AbortSignal): Promise<{ sessions: ChatSession[] }>;
  getSession(id: string, signal?: AbortSignal): Promise<ChatSessionDetail>;
  createSession(input?: {
    model?: string;
    workflow?: string;
    internetEnabled?: boolean;
    characterId?: string;
  }): Promise<ChatSessionCreateResult>;
  updateSession(id: string, update: ChatSessionUpdate): Promise<ChatSession>;
  deleteSession(id: string): Promise<void>;
  branchSession(id: string, messageIndex?: number): Promise<ChatSession>;
  streamMessage(input: ChatStreamInput, handlers?: ChatStreamHandlers, signal?: AbortSignal): Promise<ChatReply>;
  generateScene(sessionId: string, imageModel?: string): Promise<ChatReply>;
  importContext(input: CharacterImportContextInput): Promise<CharacterImportContextResult>;
  readCharacterAvatar(characterId: string, updatedAt?: string | null): Promise<Blob>;
  getCharacters(includeArchived?: boolean): Promise<{ characters: JinxCharacterInfo[]; default_character_id: string | null }>;
}

export interface ImagePort {
  startGeneration(input: {
    prompt: string;
    model: string;
    width?: number;
    height?: number;
    enhance?: boolean;
    loras?: Array<{ id: string; strength: number; region?: "global" | "left" | "right" | "top" | "bottom" }>;
    negativePrompt?: string;
  }): Promise<JinxImageJob>;
  getStatus(jobId: string, signal?: AbortSignal): Promise<JinxImageJobStatus>;
  readResult(jobId: string, signal?: AbortSignal): Promise<Blob>;
  cancel(jobId: string): Promise<{ ok: boolean }>;
  listModels(): Promise<{ models: JinxModelInfo[] }>;
  listLoras(): Promise<JinxImageLoraList>;
}

export interface ModelDownloadPort {
  start(kind: JinxModelKind, key: string): Promise<{ job_id: string }>;
  getStatus(jobId: string): Promise<JinxModelDownloadStatus>;
}

export interface JinxClient {
  handshake(): Promise<DesktopHandshake>;
  archive: ArchivePort;
  chat: ChatPort;
  image: ImagePort;
  modelDownloads: ModelDownloadPort;
  diagnostics: DiagnosticsPort;
  backup: BackupPort;
  modelCatalog: ModelCatalogPort;
}
