import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../../desktop/model-catalog/_utils";

export const dynamic = "force-dynamic";

export async function GET(
  request: Request,
  { params }: { params: Promise<{ assetId: string }> },
) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { assetId } = await params;
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/model-assets/${encodeURIComponent(assetId)}/removal-preview`, {
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    return proxyJson(response, "couldn't inspect model removal");
  } catch {
    return NextResponse.json({ error: "couldn't inspect model removal" }, { status: 502 });
  }
}
