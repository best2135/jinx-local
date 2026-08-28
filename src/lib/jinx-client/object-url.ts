"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import type { JinxClient } from "./port";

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
    const created = new Map<string, string>();

    if (!enabled || stableIds.length === 0) {
      return () => {
        cancelled = true;
      };
    }

    void Promise.all(
      stableIds.map(async (id) => {
        try {
          const blob = await client.archive.readArtifact(id);
          const objectUrl = URL.createObjectURL(blob);
          if (cancelled) {
            URL.revokeObjectURL(objectUrl);
            return;
          }
          created.set(id, objectUrl);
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
      created.forEach((objectUrl) => URL.revokeObjectURL(objectUrl));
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
  const currentUrlRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (!updatedAt) return () => {
      cancelled = true;
      if (currentUrlRef.current) URL.revokeObjectURL(currentUrlRef.current);
      currentUrlRef.current = null;
    };

    void client.chat
      .readCharacterAvatar(characterId, updatedAt)
      .then((blob) => {
        const objectUrl = URL.createObjectURL(blob);
        if (cancelled) {
          URL.revokeObjectURL(objectUrl);
          return;
        }
        if (currentUrlRef.current) URL.revokeObjectURL(currentUrlRef.current);
        currentUrlRef.current = objectUrl;
        setResolved({ key: requestKey, url: objectUrl });
      })
      .catch(() => {
        // Missing avatars fall back to the initials without affecting chat.
      });

    return () => {
      cancelled = true;
      if (currentUrlRef.current) URL.revokeObjectURL(currentUrlRef.current);
      currentUrlRef.current = null;
    };
  }, [characterId, client, requestKey, updatedAt]);

  return resolved.key === requestKey ? resolved.url : null;
}
