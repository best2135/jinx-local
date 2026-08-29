import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../desktop/model-catalog/_utils";

export const dynamic = "force-dynamic";

export async function DELETE(
  request: Request,
  { params }: { params: Promise<{ assetId: string }> },
) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { assetId } = await params;
  if (!assetId.trim()) return NextResponse.json({ error: "unknown model asset" }, { status: 400 });
  let body = "{}";
  try {
    const rawBody = await request.text();
    if (rawBody.trim()) body = rawBody;
  } catch {
    // An empty body is handled by FastAPI's default confirmation false.
  }
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/model-assets/${encodeURIComponent(assetId)}/remove`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Internal-Secret": API_SHARED_SECRET },
      body,
      cache: "no-store",
    });
    return proxyJson(response, "couldn't remove that model asset");
  } catch {
    return NextResponse.json({ error: "couldn't remove that model asset" }, { status: 502 });
  }
}
