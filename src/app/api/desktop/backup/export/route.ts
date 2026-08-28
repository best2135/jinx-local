import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import {
  API_SHARED_SECRET,
  FASTAPI_URL,
  backendErrorMessage,
  jsonBackendError,
  proxyZipResponse,
} from "../_utils";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "backup export options are invalid" }, { status: 400 });
  }
  if (!body || typeof body !== "object" || typeof (body as { include_media?: unknown }).include_media !== "boolean") {
    return NextResponse.json({ error: "backup export options are invalid" }, { status: 400 });
  }

  try {
    const upstream = await fetch(`${FASTAPI_URL}/backup/export`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Internal-Secret": API_SHARED_SECRET,
      },
      body: JSON.stringify({ include_media: (body as { include_media: boolean }).include_media }),
      cache: "no-store",
    });
    const response = proxyZipResponse(upstream, "jinx-backup.zip");
    if (response) return response;
    return jsonBackendError(upstream, "couldn't export a Jinx backup");
  } catch {
    return NextResponse.json({ error: backendErrorMessage(null, "couldn't export a Jinx backup") }, { status: 502 });
  }
}
