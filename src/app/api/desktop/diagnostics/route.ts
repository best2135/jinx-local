import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

const FASTAPI_URL = process.env.FASTAPI_URL ?? "http://localhost:8000";
const API_SHARED_SECRET = process.env.API_SHARED_SECRET ?? "";

export const dynamic = "force-dynamic";

/**
 * Browser-facing diagnostics adapter. The FastAPI shared secret stays on the
 * server; desktop can later provide the same typed contract through its
 * loopback adapter without exposing this credential to React.
 */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const response = await fetch(`${FASTAPI_URL}/diagnostics`, {
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const message =
        payload && typeof payload === "object" && typeof (payload as { detail?: unknown }).detail === "string"
          ? (payload as { detail: string }).detail
          : payload && typeof payload === "object" && typeof (payload as { error?: unknown }).error === "string"
            ? (payload as { error: string }).error
            : "local diagnostics unavailable";
      return NextResponse.json({ error: message }, { status: response.status });
    }
    return NextResponse.json(payload);
  } catch {
    return NextResponse.json({ error: "local diagnostics unavailable" }, { status: 502 });
  }
}
