/**
 * Typed bridge for the small set of host-owned file operations used by the
 * desktop workspaces.  The browser build never installs this bridge and keeps
 * its ordinary file-input/download behavior.
 */

export interface NativeBackupFileSelection {
  file: Blob;
  name: string;
}

export interface NativeFileDialogBridge {
  pickFolder(): Promise<string | null>;
  saveBackup(blob: Blob, filename: string): Promise<boolean>;
  saveSupportBundle(): Promise<boolean>;
  pickBackup(): Promise<NativeBackupFileSelection | null>;
}

export type NativeDialogInvoker = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

interface NativeBackupPayload {
  filename: string;
  bytesBase64: string;
}

declare global {
  interface Window {
    __JINX_NATIVE_FILE_DIALOGS__?: NativeFileDialogBridge;
  }
}

function encodeBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return globalThis.btoa(binary);
}

function decodeBase64(value: string): Uint8Array {
  let binary: string;
  try {
    binary = globalThis.atob(value);
  } catch {
    throw new Error("the selected backup data was invalid");
  }
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

function validateBackupPayload(value: unknown): NativeBackupPayload {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("the selected backup data was invalid");
  }
  const candidate = value as Record<string, unknown>;
  if (typeof candidate.filename !== "string" || !candidate.filename.trim() || typeof candidate.bytesBase64 !== "string") {
    throw new Error("the selected backup data was invalid");
  }
  return { filename: candidate.filename, bytesBase64: candidate.bytesBase64 };
}

export function createNativeFileDialogBridge(invoke: NativeDialogInvoker): NativeFileDialogBridge {
  return {
    async pickFolder() {
      const selected = await invoke<unknown>("desktop_pick_folder");
      if (selected === null) return null;
      if (typeof selected !== "string" || !selected.trim()) throw new Error("the selected model folder was invalid");
      return selected;
    },
    async saveBackup(blob, filename) {
      const bytes = new Uint8Array(await blob.arrayBuffer());
      return invoke<boolean>("desktop_save_backup", {
        request: { filename, bytesBase64: encodeBase64(bytes) },
      }).then((saved) => {
        if (typeof saved !== "boolean") throw new Error("the native backup save response was invalid");
        return saved;
      });
    },
    async saveSupportBundle() {
      return invoke<boolean>("desktop_save_support_bundle").then((saved) => {
        if (typeof saved !== "boolean") throw new Error("the native support-bundle save response was invalid");
        return saved;
      });
    },
    async pickBackup() {
      const payload = await invoke<unknown>("desktop_open_backup");
      if (payload === null) return null;
      const { filename, bytesBase64 } = validateBackupPayload(payload);
      const bytes = decodeBase64(bytesBase64);
      const buffer = new ArrayBuffer(bytes.byteLength);
      new Uint8Array(buffer).set(bytes);
      return {
        name: filename,
        file: new Blob([buffer], { type: "application/zip" }),
      };
    },
  };
}

export function installNativeFileDialogBridge(bridge: NativeFileDialogBridge): void {
  if (typeof window !== "undefined") window.__JINX_NATIVE_FILE_DIALOGS__ = bridge;
}

export function uninstallNativeFileDialogBridge(bridge: NativeFileDialogBridge): void {
  if (typeof window !== "undefined" && window.__JINX_NATIVE_FILE_DIALOGS__ === bridge) {
    delete window.__JINX_NATIVE_FILE_DIALOGS__;
  }
}
