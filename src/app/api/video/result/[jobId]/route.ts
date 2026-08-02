import { NextResponse } from "next/server";

import { fetchVideoResult } from "@/lib/api";

export async function GET(_request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;
  const upstream = await fetchVideoResult(jobId);

  if (!upstream.ok || !upstream.body) {
    const detail = await upstream.json().catch(() => ({ detail: "video not available" }));
    return NextResponse.json({ error: detail.detail ?? "video not available" }, { status: upstream.status || 502 });
  }

  return new Response(upstream.body, {
    status: 200,
    headers: {
      "Content-Type": upstream.headers.get("content-type") ?? "video/mp4",
      "Content-Disposition": upstream.headers.get("content-disposition") ?? "inline",
    },
  });
}
