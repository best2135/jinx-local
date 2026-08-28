import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

const FASTAPI_URL = process.env.FASTAPI_URL ?? "http://localhost:8000";
const API_SHARED_SECRET = process.env.API_SHARED_SECRET ?? "";

export const dynamic = "force-dynamic";

/**
 * Self-hosted adapter for the desktop startup contract. The shared secret is
 * kept in this server route; a future Tauri adapter will authenticate its
 * loopback request with a per-launch bearer token instead.
 */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/handshake/v1`, {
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
            : "desktop startup handshake failed";
      return NextResponse.json({ error: message }, { status: response.status });
    }
    return NextResponse.json(payload);
  } catch {
    return NextResponse.json({ error: "desktop startup handshake unavailable" }, { status: 502 });
  }
}
