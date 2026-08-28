import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../../_utils";

export async function POST(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { jobId } = await params;
  if (!jobId.trim()) return NextResponse.json({ error: "empty catalog download job id" }, { status: 400 });

  try {
    const response = await fetch(
      `${FASTAPI_URL}/desktop/model-catalog/download/${encodeURIComponent(jobId)}/cancel`,
      { method: "POST", headers: { "X-Internal-Secret": API_SHARED_SECRET }, cache: "no-store" },
    );
    return proxyJson(response, "couldn't cancel the catalog download");
  } catch {
    return NextResponse.json({ error: "couldn't cancel the catalog download" }, { status: 502 });
  }
}
