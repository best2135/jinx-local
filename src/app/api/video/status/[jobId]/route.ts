import { NextResponse } from "next/server";

import { BackendError, getVideoJobStatus } from "@/lib/api";

export async function GET(_request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;

  try {
    const result = await getVideoJobStatus(jobId);
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "video backend unreachable, try again in a sec" }, { status: 502 });
  }
}
