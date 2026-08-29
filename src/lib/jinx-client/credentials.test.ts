import { describe, expect, it, vi } from "vitest";

import { createTauriCredentialPort, createUnavailableCredentialPort } from "./credentials";

describe("desktop credential boundary", () => {
  it("exposes only opaque references and metadata to the webview", async () => {
    const invoke = vi.fn(async (command: string): Promise<unknown> => {
      if (command === "credential_store") return { kind: "huggingFace", id: "default" };
      if (command === "credential_list_metadata") {
        return [{ reference: { kind: "mcp", id: "docs" }, updatedAtUnixMs: 123 }];
      }
      return undefined;
    });
    const credentials = createTauriCredentialPort(invoke);

    await expect(credentials.store({ kind: "huggingFace", id: "default", secret: "hf-private" })).resolves.toEqual({
      kind: "huggingFace",
      id: "default",
    });
    await expect(credentials.listMetadata()).resolves.toEqual([
      { reference: { kind: "mcp", id: "docs" }, updatedAtUnixMs: 123 },
    ]);
    await credentials.delete({ kind: "mcp", id: "docs" });

    expect(invoke).toHaveBeenNthCalledWith(1, "credential_store", {
      request: { kind: "huggingFace", id: "default", secret: "hf-private" },
    });
    expect(invoke).toHaveBeenNthCalledWith(2, "credential_list_metadata");
    expect(invoke).toHaveBeenNthCalledWith(3, "credential_delete", {
      reference: { kind: "mcp", id: "docs" },
    });
    expect(invoke.mock.calls.map(([command]) => command)).not.toContain("credential_read");
  });

  it("replaces native errors with secret-safe action messages", async () => {
    const invoke = vi.fn(async () => {
      throw new Error("Windows target Jinx\\Credentials\\v1\\hfdefault rejected hf-private");
    });
    const credentials = createTauriCredentialPort(invoke);

    await expect(credentials.store({ kind: "huggingFace", id: "default", secret: "hf-private" })).rejects.toMatchObject({
      message: "couldn't save credential",
    });
    await expect(credentials.store({ kind: "huggingFace", id: "default", secret: "hf-private" })).rejects.not.toHaveProperty(
      "message",
      expect.stringContaining("hf-private"),
    );
  });

  it("fails closed when no native bridge is supplied", async () => {
    const credentials = createUnavailableCredentialPort();
    expect(credentials.available).toBe(false);
    await expect(credentials.listMetadata()).rejects.toMatchObject({ status: 501 });
    await expect(credentials.delete({ kind: "mcp", id: "docs" })).rejects.toMatchObject({ status: 501 });
  });
});
