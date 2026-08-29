import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../../desktop/model-catalog/_utils";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ assetId: string }> },
) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { assetId } = await params;
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "model move request is invalid" }, { status: 400 });
  }
  if (!body || typeof body !== "object" || typeof (body as { target_root?: unknown }).target_root !== "string") {
    return NextResponse.json({ error: "model move request is invalid" }, { status: 400 });
  }
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/model-assets/${encodeURIComponent(assetId)}/move`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Internal-Secret": API_SHARED_SECRET },
      body: JSON.stringify({ target_root: (body as { target_root: string }).target_root }),
      cache: "no-store",
    });
    return proxyJson(response, "couldn't move that model asset");
  } catch {
    return NextResponse.json({ error: "couldn't move that model asset" }, { status: 502 });
  }
}
