import type { ArchiveGeneration, DesktopHandshake, DiagnosticsSnapshot } from "./types";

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

export interface JinxClient {
  handshake(): Promise<DesktopHandshake>;
  archive: ArchivePort;
  diagnostics: DiagnosticsPort;
}
