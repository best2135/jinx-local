import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { getModelDownloadStatus } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { jobId } = await params;

  try {
    const result = await getModelDownloadStatus(jobId, LOCAL_USER_ID);
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
