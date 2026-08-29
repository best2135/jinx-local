import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../../../desktop/model-catalog/_utils";

export async function POST(
  request: Request,
  { params }: { params: Promise<{ jobId: string }> },
) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { jobId } = await params;
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/model-assets/move/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    return proxyJson(response, "couldn't cancel that model move");
  } catch {
    return NextResponse.json({ error: "couldn't cancel that model move" }, { status: 502 });
  }
}
