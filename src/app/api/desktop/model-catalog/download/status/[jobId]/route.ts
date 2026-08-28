import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../../_utils";

export async function GET(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { jobId } = await params;
  if (!jobId.trim()) return NextResponse.json({ error: "empty catalog download job id" }, { status: 400 });

  try {
    const response = await fetch(
      `${FASTAPI_URL}/desktop/model-catalog/download/status/${encodeURIComponent(jobId)}`,
      { headers: { "X-Internal-Secret": API_SHARED_SECRET }, cache: "no-store" },
    );
    return proxyJson(response, "couldn't check catalog download status");
  } catch {
    return NextResponse.json({ error: "couldn't check catalog download status" }, { status: 502 });
  }
}
