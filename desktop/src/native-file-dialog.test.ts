import { describe, expect, it, vi } from "vitest";

import { createNativeFileDialogBridge, type NativeDialogInvoker } from "./native-file-dialog";

function decode(value: string) {
  return new TextDecoder().decode(Uint8Array.from(globalThis.atob(value), (character) => character.charCodeAt(0)));
}

describe("native file-dialog bridge", () => {
  it("returns a selected model folder and preserves cancellation", async () => {
    const invoke = vi.fn() as unknown as ReturnType<typeof vi.fn> & NativeDialogInvoker;
    invoke.mockResolvedValueOnce("C:\\Users\\you\\ComfyUI\\models").mockResolvedValueOnce(null);
    const bridge = createNativeFileDialogBridge(invoke);

    await expect(bridge.pickFolder()).resolves.toBe("C:\\Users\\you\\ComfyUI\\models");
    await expect(bridge.pickFolder()).resolves.toBeNull();
    expect(invoke).toHaveBeenNthCalledWith(1, "desktop_pick_folder");
    expect(invoke).toHaveBeenNthCalledWith(2, "desktop_pick_folder");
  });

  it("saves backup bytes through the native command and reports cancel", async () => {
    const invoke = vi.fn() as unknown as ReturnType<typeof vi.fn> & NativeDialogInvoker;
    invoke.mockResolvedValueOnce(true).mockResolvedValueOnce(false);
    const bridge = createNativeFileDialogBridge(invoke);
    const blob = new Blob(["backup-bytes"], { type: "application/zip" });

    await expect(bridge.saveBackup(blob, "jinx-backup.zip")).resolves.toBe(true);
    await expect(bridge.saveBackup(blob, "jinx-backup.zip")).resolves.toBe(false);
    expect(invoke).toHaveBeenNthCalledWith(1, "desktop_save_backup", {
      request: { filename: "jinx-backup.zip", bytesBase64: btoa("backup-bytes") },
    });
  });

  it("saves the reviewed native diagnostics snapshot through the native command", async () => {
    const invoke = vi.fn() as unknown as ReturnType<typeof vi.fn> & NativeDialogInvoker;
    invoke.mockResolvedValueOnce(true).mockResolvedValueOnce(false);
    const bridge = createNativeFileDialogBridge(invoke);

    await expect(bridge.saveSupportBundle()).resolves.toBe(true);
    await expect(bridge.saveSupportBundle()).resolves.toBe(false);
    expect(invoke).toHaveBeenNthCalledWith(1, "desktop_save_support_bundle");
    expect(invoke).toHaveBeenNthCalledWith(2, "desktop_save_support_bundle");
  });

  it("turns the native open response into a browser-compatible File selection", async () => {
    const invoke = vi.fn() as unknown as ReturnType<typeof vi.fn> & NativeDialogInvoker;
    invoke.mockResolvedValueOnce({ filename: "selected.zip", bytesBase64: btoa("selected-bytes") });
    const bridge = createNativeFileDialogBridge(invoke);

    const selected = await bridge.pickBackup();
    expect(selected?.name).toBe("selected.zip");
    await expect(selected?.file.text()).resolves.toBe("selected-bytes");
    expect(invoke).toHaveBeenCalledWith("desktop_open_backup");
    expect(decode(btoa("selected-bytes"))).toBe("selected-bytes");
  });
});
