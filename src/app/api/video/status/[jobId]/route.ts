import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { BackendError, getVideoJobStatus } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

export async function GET(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { jobId } = await params;

  try {
    const result = await getVideoJobStatus(jobId, LOCAL_USER_ID);
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "video backend unreachable, try again in a sec" }, { status: 502 });
  }
}
