"use client";

import { useEffect, useMemo, useState } from "react";

import type { JinxClient } from "./port";

export interface ObjectUrlRegistry {
  create(blob: Blob): string;
  revoke(url: string): void;
  clear(): void;
  readonly size: number;
}

/**
 * Keep object URL ownership explicit. Every URL created by the registry is
 * revoked at most once, which makes async blob reads safe when a workspace
 * changes or unmounts before a response arrives.
 */
export function createObjectUrlRegistry(
  createObjectUrl: (blob: Blob) => string = (blob) => URL.createObjectURL(blob),
  revokeObjectUrl: (url: string) => void = (url) => URL.revokeObjectURL(url),
): ObjectUrlRegistry {
  const active = new Set<string>();
  return {
    create(blob) {
      const url = createObjectUrl(blob);
      active.add(url);
      return url;
    },
    revoke(url) {
      if (!active.delete(url)) return;
      revokeObjectUrl(url);
    },
    clear() {
      for (const url of active) revokeObjectUrl(url);
      active.clear();
    },
    get size() {
      return active.size;
    },
  };
}

export interface BlobDownloadDependencies {
  createObjectUrl?: (blob: Blob) => string;
  revokeObjectUrl?: (url: string) => void;
  documentRef?: Pick<Document, "createElement">;
  scheduleRevoke?: (callback: () => void) => void;
}

/** Trigger a browser download from a client-owned blob and promptly release its URL. */
export function downloadBlob(blob: Blob, filename: string, dependencies: BlobDownloadDependencies = {}): void {
  const documentRef = dependencies.documentRef ?? (typeof document === "undefined" ? null : document);
  if (!documentRef) throw new Error("a document is required to download a blob");

  const createObjectUrl = dependencies.createObjectUrl ?? ((value: Blob) => URL.createObjectURL(value));
  const revokeObjectUrl = dependencies.revokeObjectUrl ?? ((url: string) => URL.revokeObjectURL(url));
  const scheduleRevoke = dependencies.scheduleRevoke ?? ((callback: () => void) => window.setTimeout(callback, 0));
  const objectUrl = createObjectUrl(blob);
  try {
    const link = documentRef.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    link.rel = "noopener";
    link.click();
    link.remove();
  } finally {
    scheduleRevoke(() => revokeObjectUrl(objectUrl));
  }
}

/**
 * Resolve protected archive blobs into short-lived object URLs for media
 * elements.  Route URLs are intentionally not exposed to workspace code:
 * this works for both the self-hosted adapter and a future desktop loopback
 * adapter, and every URL is revoked when the requested set changes or the
 * component unmounts.
 */
export function useArchiveObjectUrls(
  client: JinxClient,
  ids: readonly string[],
  enabled = true,
): Readonly<Record<string, string>> {
  const idsKey = ids.join("\u0000");
  // The serialized key is the intentional dependency: callers commonly
  // derive a fresh array on each render, while the requested id set is stable.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const stableIds = useMemo(() => Array.from(new Set(ids.filter((id) => Boolean(id)))), [idsKey]);
  const requestKey = enabled ? idsKey : "";
  const [resolved, setResolved] = useState<{ key: string; urls: Record<string, string> }>({ key: "", urls: {} });

  useEffect(() => {
    let cancelled = false;
    const registry = createObjectUrlRegistry();

    if (!enabled || stableIds.length === 0) {
      return () => {
        cancelled = true;
      };
    }

    void Promise.all(
      stableIds.map(async (id) => {
        try {
          const blob = await client.archive.readArtifact(id);
          const objectUrl = registry.create(blob);
          if (cancelled) {
            registry.revoke(objectUrl);
            return;
          }
          setResolved((current) => ({
            key: requestKey,
            urls: current.key === requestKey ? { ...current.urls, [id]: objectUrl } : { [id]: objectUrl },
          }));
        } catch {
          // A single unavailable artifact should not prevent the rest of the
          // conversation or library from rendering.
        }
      }),
    );

    return () => {
      cancelled = true;
      registry.clear();
    };
  }, [client, enabled, requestKey, stableIds]);

  return resolved.key === requestKey ? resolved.urls : {};
}

/** Resolve a protected character avatar with the same cleanup guarantees. */
export function useCharacterAvatarObjectUrl(
  client: JinxClient,
  characterId: string,
  updatedAt?: string | null,
): string | null {
  const requestKey = updatedAt ? `${characterId}\u0000${updatedAt}` : "";
  const [resolved, setResolved] = useState<{ key: string; url: string | null }>({ key: "", url: null });

  useEffect(() => {
    let cancelled = false;
    const registry = createObjectUrlRegistry();
    if (!updatedAt) return () => {
      cancelled = true;
      registry.clear();
    };

    void client.chat
      .readCharacterAvatar(characterId, updatedAt)
      .then((blob) => {
        const objectUrl = registry.create(blob);
        if (cancelled) {
          registry.revoke(objectUrl);
          return;
        }
        setResolved({ key: requestKey, url: objectUrl });
      })
      .catch(() => {
        // Missing avatars fall back to the initials without affecting chat.
      });

    return () => {
      cancelled = true;
      registry.clear();
    };
  }, [characterId, client, requestKey, updatedAt]);

  return resolved.key === requestKey ? resolved.url : null;
}
