import { NextResponse } from "next/server";

export const FASTAPI_URL = process.env.FASTAPI_URL ?? "http://localhost:8000";
export const API_SHARED_SECRET = process.env.API_SHARED_SECRET ?? "";

export function backendErrorMessage(payload: unknown, fallback: string) {
  if (!payload || typeof payload !== "object") return fallback;
  const candidate = payload as { detail?: unknown; error?: unknown };
  if (typeof candidate.detail === "string" && candidate.detail.trim()) return candidate.detail;
  if (typeof candidate.error === "string" && candidate.error.trim()) return candidate.error;
  return fallback;
}

export async function jsonBackendError(response: Response, fallback: string) {
  const payload = await response.json().catch(() => null);
  return NextResponse.json({ error: backendErrorMessage(payload, fallback) }, { status: response.status || 502 });
}

export async function proxyJson(response: Response, fallback: string) {
  if (!response.ok) return jsonBackendError(response, fallback);
  return NextResponse.json(await response.json());
}
