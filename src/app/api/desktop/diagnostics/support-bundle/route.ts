import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

const FASTAPI_URL = process.env.FASTAPI_URL ?? "http://localhost:8000";
const API_SHARED_SECRET = process.env.API_SHARED_SECRET ?? "";

export const dynamic = "force-dynamic";

/** Create and stream a bundle only after an explicit user action. */
export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const upstream = await fetch(`${FASTAPI_URL}/diagnostics/support-bundle`, {
      method: "POST",
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });

    if (!upstream.ok || !upstream.body) {
      const payload = await upstream.json().catch(() => null);
      const message =
        payload && typeof payload === "object" && typeof (payload as { detail?: unknown }).detail === "string"
          ? (payload as { detail: string }).detail
          : payload && typeof payload === "object" && typeof (payload as { error?: unknown }).error === "string"
            ? (payload as { error: string }).error
            : "couldn't create a support bundle";
      return NextResponse.json({ error: message }, { status: upstream.status || 502 });
    }

    const headers = new Headers({
      "Content-Type": upstream.headers.get("content-type") ?? "application/zip",
      "Content-Disposition": upstream.headers.get("content-disposition") ?? 'attachment; filename="jinx-support.zip"',
    });
    const contentLength = upstream.headers.get("content-length");
    if (contentLength) headers.set("Content-Length", contentLength);
    return new Response(upstream.body, { status: upstream.status, headers });
  } catch {
    return NextResponse.json({ error: "couldn't create a support bundle" }, { status: 502 });
  }
}
