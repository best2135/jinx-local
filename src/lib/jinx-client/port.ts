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
  JinxCharacterInput,
  JinxCharacterInfo,
  JinxCharacterNote,
  JinxCredentialInput,
  JinxCredentialMetadata,
  JinxCredentialReference,
  JinxDeviceInfo,
  JinxImageJob,
  JinxImageLoraInfo,
  JinxImageJobStatus,
  JinxImageLoraList,
  JinxModelAsset,
  JinxModelAssetImportResult,
  JinxModelAssetKind,
  JinxModelAssetMoveStatus,
  JinxModelAssetRemovalPreview,
  JinxDownloadQueueSnapshot,
  JinxModelDownloadStatus,
  JinxModelKind,
  JinxModelInfo,
  JinxPairingStart,
  JinxSettings,
  JinxSettingsCapabilities,
  JinxSettingsUpdate,
  JinxSystemHealth,
  ModelCatalogAcceptance,
  ModelCatalogDownloadStatus,
  ModelCatalogSnapshot,
  DiagnosticsSnapshot,
  JinxLibraryValidation,
  JinxStorageMoveStatus,
  JinxStorageStatus,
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

export interface StoragePort {
  get(): Promise<JinxStorageStatus>;
  validate(path: string): Promise<JinxLibraryValidation>;
  move(targetRoot: string): Promise<{ job_id: string }>;
  resume(targetRoot: string): Promise<{ job_id: string }>;
  getMoveStatus(jobId: string): Promise<JinxStorageMoveStatus>;
  cancelMove(jobId: string): Promise<{ ok: boolean }>;
  rollbackMove(): Promise<{ status: string; move_id: string | null }>;
}

export interface DiagnosticsPort {
  get(): Promise<DiagnosticsSnapshot>;
  createSupportBundle(): Promise<Blob>;
}

export interface SettingsPort {
  readonly capabilities: JinxSettingsCapabilities;
  readonly credentials: {
    readonly available: boolean;
    listMetadata(): Promise<JinxCredentialMetadata[]>;
    store(input: JinxCredentialInput): Promise<JinxCredentialReference>;
    delete(reference: JinxCredentialReference): Promise<void>;
  };
  get(): Promise<JinxSettings>;
  update(input: JinxSettingsUpdate): Promise<JinxSettings>;
}

export interface CharacterPort {
  list(includeArchived?: boolean): Promise<{ characters: JinxCharacterInfo[]; default_character_id: string | null }>;
  create(input: JinxCharacterInput): Promise<JinxCharacterInfo>;
  update(id: string, input: Partial<JinxCharacterInput>): Promise<JinxCharacterInfo>;
  setDefault(id: string | null): Promise<{ character_id: string | null }>;
  listNotes(id: string): Promise<{ notes: JinxCharacterNote[] }>;
  createNote(id: string, input: Pick<JinxCharacterNote, "type" | "title" | "keywords" | "content">): Promise<JinxCharacterNote>;
  updateNote(id: string, noteId: string, input: Pick<JinxCharacterNote, "title" | "keywords" | "content">): Promise<JinxCharacterNote>;
  deleteNote(id: string, noteId: string): Promise<{ ok: boolean }>;
  archive(id: string): Promise<JinxCharacterInfo>;
  restore(id: string): Promise<JinxCharacterInfo>;
  delete(id: string): Promise<{ ok: boolean }>;
  importContext(input: CharacterImportContextInput): Promise<CharacterImportContextResult>;
  readAvatar(id: string, updatedAt?: string | null): Promise<Blob>;
  updateAvatar(id: string, data: Blob, contentType: string): Promise<JinxCharacterInfo>;
  deleteAvatar(id: string): Promise<JinxCharacterInfo>;
}

export interface LoraPort {
  list(): Promise<JinxImageLoraList>;
  update(
    id: string,
    input: Pick<JinxImageLoraInfo, "label" | "family" | "trigger_words" | "default_strength">,
  ): Promise<JinxImageLoraInfo>;
}

export interface ModelAssetsPort {
  list(kind?: JinxModelAssetKind): Promise<{ assets: JinxModelAsset[] }>;
  importFolder(path: string, kind: JinxModelAssetKind): Promise<JinxModelAssetImportResult>;
  removalPreview(id: string): Promise<JinxModelAssetRemovalPreview>;
  remove(id: string, options?: { confirm?: boolean; deleteFiles?: boolean }): Promise<{
    ok: boolean;
    asset_id: string;
    files_deleted: boolean;
  }>;
  move(id: string, targetRoot: string): Promise<{ job_id: string }>;
  resumeMove(jobId: string): Promise<{ job_id: string }>;
  getMoveStatus(jobId: string): Promise<JinxModelAssetMoveStatus>;
  cancelMove(jobId: string): Promise<{ ok: boolean }>;
  rollbackMove(): Promise<{ status: string; move_id: string | null }>;
}

export interface SystemPort {
  get(): Promise<JinxSystemHealth>;
}

export interface ConnectionsPort {
  readonly mobilePairing: boolean;
  list(): Promise<{ devices: JinxDeviceInfo[] }>;
  startPairing(network?: "lan" | "tailscale"): Promise<JinxPairingStart>;
  revoke(id: string): Promise<{ ok: boolean }>;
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

export interface DownloadsPort {
  list(): Promise<JinxDownloadQueueSnapshot>;
  pause(jobId: string): Promise<{ ok: boolean; status: string }>;
  resume(jobId: string): Promise<{ ok: boolean; status: string }>;
  cancel(jobId: string): Promise<{ ok: boolean }>;
  retry(jobId: string): Promise<{ ok: boolean; status: string }>;
  remove(jobId: string): Promise<{ ok: boolean; status: string }>;
}

export interface JinxClient {
  handshake(): Promise<DesktopHandshake>;
  archive: ArchivePort;
  storage: StoragePort;
  settings: SettingsPort;
  characters: CharacterPort;
  loras: LoraPort;
  modelAssets: ModelAssetsPort;
  system: SystemPort;
  connections: ConnectionsPort;
  chat: ChatPort;
  image: ImagePort;
  modelDownloads: ModelDownloadPort;
  downloads: DownloadsPort;
  diagnostics: DiagnosticsPort;
  backup: BackupPort;
  modelCatalog: ModelCatalogPort;
}
