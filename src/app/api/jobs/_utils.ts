import { NextResponse } from "next/server";

export const FASTAPI_URL = process.env.FASTAPI_URL ?? "http://localhost:8000";
export const API_SHARED_SECRET = process.env.API_SHARED_SECRET ?? "";

function backendErrorMessage(payload: unknown, fallback: string) {
  if (!payload || typeof payload !== "object") return fallback;
  const candidate = payload as { detail?: unknown; error?: unknown };
  if (typeof candidate.detail === "string" && candidate.detail.trim()) return candidate.detail;
  if (typeof candidate.error === "string" && candidate.error.trim()) return candidate.error;
  return fallback;
}

async function proxyJson(response: Response, fallback: string) {
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    return NextResponse.json(
      { error: backendErrorMessage(payload, fallback) },
      { status: response.status || 502 },
    );
  }
  return NextResponse.json(payload);
}

export async function proxyJobRequest(
  path: string,
  init: RequestInit | undefined,
  fallback: string,
) {
  try {
    const response = await fetch(`${FASTAPI_URL}${path}`, {
      ...init,
      headers: { ...(init?.headers ?? {}), "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    return proxyJson(response, fallback);
  } catch {
    return NextResponse.json({ error: fallback }, { status: 502 });
  }
}
