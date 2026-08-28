import { describe, expect, it, vi } from "vitest";

import { createObjectUrlRegistry, downloadBlob } from "./object-url";

describe("client-owned object URLs", () => {
  it("revokes each preview URL once when a workspace releases its media", () => {
    const revoke = vi.fn();
    let nextUrl = 0;
    const registry = createObjectUrlRegistry(
      vi.fn(() => `blob:${++nextUrl}`),
      revoke,
    );
    const first = registry.create(new Blob(["one"]));
    const second = registry.create(new Blob(["two"]));

    expect(registry.size).toBe(2);
    registry.revoke(first);
    registry.revoke(first);
    expect(revoke).toHaveBeenCalledTimes(1);
    expect(revoke).toHaveBeenCalledWith(first);
    expect(registry.size).toBe(1);

    registry.clear();
    expect(revoke).toHaveBeenCalledTimes(2);
    expect(revoke).toHaveBeenLastCalledWith(second);
    expect(registry.size).toBe(0);
  });

  it("revokes a temporary download URL after the browser click", () => {
    const click = vi.fn();
    const remove = vi.fn();
    const revoke = vi.fn();
    const createElement = vi.fn(() => ({
      href: "",
      download: "",
      rel: "",
      click,
      remove,
    }));

    downloadBlob(new Blob(["image"]), "jinx-image.png", {
      createObjectUrl: () => "blob:download",
      revokeObjectUrl: revoke,
      documentRef: { createElement } as unknown as Pick<Document, "createElement">,
      scheduleRevoke: (callback) => callback(),
    });

    expect(createElement).toHaveBeenCalledWith("a");
    expect(click).toHaveBeenCalledTimes(1);
    expect(remove).toHaveBeenCalledTimes(1);
    expect(revoke).toHaveBeenCalledWith("blob:download");
  });
});
