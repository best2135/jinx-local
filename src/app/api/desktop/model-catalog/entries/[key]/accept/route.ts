import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../../_utils";

export async function POST(request: Request, { params }: { params: Promise<{ key: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { key } = await params;
  if (!key.trim()) return NextResponse.json({ error: "empty catalog entry key" }, { status: 400 });

  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/model-catalog/entries/${encodeURIComponent(key)}/accept`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Internal-Secret": API_SHARED_SECRET },
      body: JSON.stringify({ accepted: true }),
      cache: "no-store",
    });
    return proxyJson(response, "couldn't record model terms acceptance");
  } catch {
    return NextResponse.json({ error: "couldn't record model terms acceptance" }, { status: 502 });
  }
}
