"use client";

import {
  ArchiveRestore,
  Check,
  CircleAlert,
  Download,
  FileCheck2,
  Loader2,
  ShieldCheck,
  Upload,
} from "lucide-react";
import { useRef, useState } from "react";

import { useJinxClient } from "@/components/JinxClientProvider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Separator } from "@/components/ui/separator";
import type { BackupReview } from "@/lib/jinx-client/types";
import { createBackupFilename, formatBackupBytes } from "./backup-utils";

type ExportState = "idle" | "working" | "saved" | "error";
type InspectState = "idle" | "working" | "ready" | "error";
type ImportState = "idle" | "working" | "saved" | "error";

/** A backup selected by a browser file input or a desktop-native file picker. */
export interface BackupFileSelection {
  file: Blob;
  name: string;
}

export interface BackupWorkspaceProps {
  /**
   * Save the generated archive using the host's download/save flow. The
   * browser route defaults to an ordinary browser download.
   */
  /** Return false when the user cancels a native save dialog. */
  onDownload?: (blob: Blob, filename: string) => void | boolean | Promise<void | boolean>;
  /**
   * Open a host-owned file picker. Returning null means the user cancelled.
   * The browser route defaults to its hidden input when this is omitted.
   */
  onPickFile?: () => Promise<BackupFileSelection | null>;
}

function browserDownload(blob: Blob, filename: string) {
  if (typeof window === "undefined") throw new Error("backup downloads are only available in the browser");
  const url = window.URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => window.URL.revokeObjectURL(url), 0);
}

function reviewTableRows(review: BackupReview) {
  return Object.entries(review.tables).filter(([, count]) => count > 0);
}

function errorMessage(cause: unknown, fallback: string) {
  return cause instanceof Error ? cause.message : fallback;
}

export function BackupWorkspace({ onDownload, onPickFile }: BackupWorkspaceProps = {}) {
  const client = useJinxClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [includeMedia, setIncludeMedia] = useState(false);
  const [exportState, setExportState] = useState<ExportState>("idle");
  const [exportError, setExportError] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<BackupFileSelection | null>(null);
  const [review, setReview] = useState<BackupReview | null>(null);
  const [inspectState, setInspectState] = useState<InspectState>("idle");
  const [inspectError, setInspectError] = useState<string | null>(null);
  const [importState, setImportState] = useState<ImportState>("idle");
  const [importError, setImportError] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState(false);

  async function exportBackup() {
    setExportState("working");
    setExportError(null);
    try {
      const blob = await client.backup.export(includeMedia);
      if (!blob.size) throw new Error("the backup was empty");
      const saved = await (onDownload ?? browserDownload)(blob, createBackupFilename());
      if (saved === false) {
        setExportState("idle");
        return;
      }
      setExportState("saved");
    } catch (cause) {
      setExportState("error");
      setExportError(errorMessage(cause, "couldn't export a Jinx backup"));
    }
  }

  async function inspectFile(selection: BackupFileSelection | null) {
    if (!selection) {
      setInspectState("idle");
      setInspectError(null);
      return;
    }
    setSelectedFile(selection);
    setReview(null);
    setConfirmed(false);
    setImportState("idle");
    setImportError(null);
    setInspectError(null);
    setInspectState("working");
    try {
      setReview(await client.backup.inspect(selection.file, selection.name));
      setInspectState("ready");
    } catch (cause) {
      setInspectState("error");
      setInspectError(errorMessage(cause, "couldn't inspect that backup"));
    }
  }

  async function chooseBackup() {
    if (inspectState === "working") return;
    if (!onPickFile) {
      fileInputRef.current?.click();
      return;
    }
    setInspectState("working");
    setInspectError(null);
    try {
      await inspectFile(await onPickFile());
    } catch (cause) {
      setInspectState("error");
      setInspectError(errorMessage(cause, "couldn't choose that backup"));
    }
  }

  async function importBackup() {
    if (!selectedFile || !review || !confirmed) return;
    setImportState("working");
    setImportError(null);
    try {
      await client.backup.import(selectedFile.file, selectedFile.name);
      setImportState("saved");
    } catch (cause) {
      setImportState("error");
      setImportError(errorMessage(cause, "couldn't import that backup"));
    }
  }

  const tableRows = review ? reviewTableRows(review) : [];

  return (
    <div className="app-page mx-auto flex w-full max-w-[1080px] flex-1 flex-col gap-8 px-4 py-8 sm:px-6 lg:px-8">
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">Your data</p>
            <h1 className="mt-2 font-display text-3xl font-medium tracking-[-0.03em] sm:text-4xl">Data &amp; Backups</h1>
            <p className="mt-3 max-w-2xl text-sm leading-relaxed text-muted-foreground">
              Export authored state for safekeeping, or review a Jinx Backup before adding it to this workspace.
              Nothing is discovered or imported automatically.
            </p>
          </div>
          <Badge variant="outline" className="gap-1.5 rounded-full px-3 py-1.5">
            <ShieldCheck aria-hidden="true" className="size-3.5" />
            local only
          </Badge>
        </div>
        <Separator />
      </header>

      <section aria-labelledby="export-heading" className="rounded-xl border">
        <div className="flex flex-col gap-5 px-5 py-5 sm:px-6 sm:py-6">
          <div className="flex items-start gap-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-full bg-muted" aria-hidden="true">
              <Download className="size-4" />
            </span>
            <div>
              <h2 id="export-heading" className="text-lg font-medium">Export a backup</h2>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                Save a portable copy of chats, characters, settings, model references, and archive metadata.
                Model weights, runtime files, credentials, and tokens never enter the archive.
              </p>
            </div>
          </div>

          <div className="flex flex-col gap-4 rounded-lg border bg-muted/30 px-4 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3 text-sm">
              <Checkbox id="include-media" checked={includeMedia} onCheckedChange={(value) => setIncludeMedia(value === true)} />
              <label htmlFor="include-media" className="cursor-pointer">
                <span className="block font-medium">Include generated media</span>
                <span className="mt-1 block text-muted-foreground">Copies images and videos from the Jinx Library into this export.</span>
              </label>
            </div>
            <Button type="button" onClick={() => void exportBackup()} disabled={exportState === "working"} className="sm:self-center">
              {exportState === "working" ? <Loader2 aria-hidden="true" className="animate-spin" /> : <Download aria-hidden="true" />}
              {exportState === "working" ? "Preparing…" : "Download backup"}
            </Button>
          </div>
          {exportState === "saved" && (
            <p role="status" className="flex items-center gap-2 text-sm text-foreground">
              <Check aria-hidden="true" className="size-4" /> Backup download started.
            </p>
          )}
          {exportError && <p role="alert" className="text-sm text-destructive">{exportError}</p>}
        </div>
      </section>

      <section aria-labelledby="import-heading" className="rounded-xl border">
        <div className="flex flex-col gap-5 px-5 py-5 sm:px-6 sm:py-6">
          <div className="flex items-start gap-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-full bg-muted" aria-hidden="true">
              <ArchiveRestore className="size-4" />
            </span>
            <div>
              <h2 id="import-heading" className="text-lg font-medium">Review and import</h2>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
                Choose one backup file from your computer. Jinx validates its version, checksums, relationships, and paths before any changes are made.
              </p>
            </div>
          </div>

          <div className="flex flex-col gap-3 rounded-lg border border-dashed px-4 py-5 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              {onPickFile ? (
                <span className="block text-sm font-medium">Backup file</span>
              ) : (
                <label htmlFor="backup-file" className="block text-sm font-medium">Backup file</label>
              )}
              <p className="mt-1 truncate text-sm text-muted-foreground">
                {selectedFile ? `${selectedFile.name} · ${formatBackupBytes(selectedFile.file.size)}` : "No file selected"}
              </p>
            </div>
            {!onPickFile && (
              <input
                ref={fileInputRef}
                id="backup-file"
                type="file"
                accept=".zip,application/zip"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files?.[0] ?? null;
                  event.currentTarget.value = "";
                  void inspectFile(file ? { file, name: file.name } : null);
                }}
              />
            )}
            <Button type="button" variant="outline" onClick={() => void chooseBackup()} disabled={inspectState === "working"}>
              {inspectState === "working" ? <Loader2 aria-hidden="true" className="animate-spin" /> : <Upload aria-hidden="true" />}
              {inspectState === "working" ? "Reviewing…" : "Choose backup"}
            </Button>
          </div>

          {inspectError && (
            <p role="alert" className="flex items-start gap-2 text-sm text-destructive">
              <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" /> {inspectError}
            </p>
          )}

          {review && (
            <div className="flex flex-col gap-5 rounded-lg bg-muted/30 px-4 py-4" aria-labelledby="review-heading">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 id="review-heading" className="font-medium">Ready to review</h3>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Jinx Backup v{review.version} · schema {review.schema_version} · created {new Date(review.created_at).toLocaleString()}
                  </p>
                </div>
                <Badge variant={review.checksums_verified ? "outline" : "destructive"} className="gap-1.5">
                  <FileCheck2 aria-hidden="true" className="size-3.5" />
                  {review.checksums_verified ? "checksums verified" : "checksums failed"}
                </Badge>
              </div>

              <dl className="grid gap-4 text-sm sm:grid-cols-3">
                <div>
                  <dt className="text-muted-foreground">Authored records</dt>
                  <dd className="mt-1 font-medium">{tableRows.reduce((total, [, count]) => total + count, 0).toLocaleString()}</dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">Model references</dt>
                  <dd className="mt-1 font-medium">{review.model_references.length}</dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">Generated media</dt>
                  <dd className="mt-1 font-medium">
                    {review.media_files
                      ? `${review.media_files} included · ${formatBackupBytes(review.media_bytes)}${review.missing_media ? ` · ${review.missing_media} missing` : ""}`
                      : review.missing_media
                        ? `${review.missing_media} missing`
                        : "not included"}
                  </dd>
                </div>
              </dl>

              {tableRows.length > 0 && (
                <div className="flex flex-wrap gap-x-4 gap-y-2 border-t pt-4 text-xs text-muted-foreground">
                  {tableRows.map(([table, count]) => <span key={table}>{table.replaceAll("_", " ")} · {count}</span>)}
                </div>
              )}

              <div className="flex flex-col gap-4 border-t pt-4">
                <div className="flex items-start gap-3 text-sm">
                  <Checkbox id="confirm-backup-import" checked={confirmed} onCheckedChange={(value) => setConfirmed(value === true)} />
                  <label htmlFor="confirm-backup-import" className="cursor-pointer">I reviewed this summary and want to add these records. Existing records are preserved, matching preferences are updated, and an ID conflict stops the import.</label>
                </div>
                <Button type="button" onClick={() => void importBackup()} disabled={!confirmed || importState === "working"} className="w-full sm:w-fit">
                  {importState === "working" ? <Loader2 aria-hidden="true" className="animate-spin" /> : <ArchiveRestore aria-hidden="true" />}
                  {importState === "working" ? "Importing…" : "Import this backup"}
                </Button>
              </div>
            </div>
          )}

          {importState === "saved" && (
            <p role="status" className="flex items-center gap-2 text-sm text-foreground">
              <Check aria-hidden="true" className="size-4" /> Backup imported. Existing records were preserved.
            </p>
          )}
          {importError && (
            <p role="alert" className="flex items-start gap-2 text-sm text-destructive">
              <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" /> {importError}
            </p>
          )}
        </div>
      </section>

      <p className="text-center text-xs leading-relaxed text-muted-foreground">
        Backups never include model weights, managed runtimes, secrets, credentials, device tokens, or Docker/home-directory data.
      </p>
    </div>
  );
}
