import { NextResponse } from "next/server";

export const FASTAPI_URL = process.env.FASTAPI_URL ?? "http://localhost:8000";
export const API_SHARED_SECRET = process.env.API_SHARED_SECRET ?? "";
export const MAX_BACKUP_BYTES = 250 * 1024 * 1024;

export function backendErrorMessage(payload: unknown, fallback: string) {
  if (!payload || typeof payload !== "object") return fallback;
  const candidate = payload as { detail?: unknown; error?: unknown };
  if (typeof candidate.detail === "string" && candidate.detail.trim()) return candidate.detail;
  if (typeof candidate.error === "string" && candidate.error.trim()) return candidate.error;
  return fallback;
}

export async function jsonBackendError(response: Response, fallback: string) {
  const payload = await response.json().catch(() => null);
  return NextResponse.json(
    { error: backendErrorMessage(payload, fallback) },
    { status: response.status || 502 },
  );
}

export function proxyZipResponse(upstream: Response, fallbackFilename: string) {
  if (!upstream.ok || !upstream.body) return null;
  const headers = new Headers({
    "Content-Type": upstream.headers.get("content-type") ?? "application/zip",
    "Content-Disposition":
      upstream.headers.get("content-disposition") ?? `attachment; filename="${fallbackFilename}"`,
    "Cache-Control": "no-store",
  });
  const contentLength = upstream.headers.get("content-length");
  if (contentLength) headers.set("Content-Length", contentLength);
  return new Response(upstream.body, { status: upstream.status, headers });
}
