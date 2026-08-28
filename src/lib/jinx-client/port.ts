import type {
  ArchiveGeneration,
  BackupImportResult,
  BackupReview,
  DesktopHandshake,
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

export interface JinxClient {
  handshake(): Promise<DesktopHandshake>;
  archive: ArchivePort;
  diagnostics: DiagnosticsPort;
  backup: BackupPort;
}
