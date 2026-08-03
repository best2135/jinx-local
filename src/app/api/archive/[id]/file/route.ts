import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { fetchArchiveFile } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

export async function GET(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { id } = await params;
  const upstream = await fetchArchiveFile(id, LOCAL_USER_ID, request.headers.get("range"));

  if (!upstream.ok || !upstream.body) {
    const detail = await upstream.json().catch(() => ({ detail: "file not available" }));
    return NextResponse.json({ error: detail.detail ?? "file not available" }, { status: upstream.status || 502 });
  }

  const headers = new Headers({
    "Content-Type": upstream.headers.get("content-type") ?? "application/octet-stream",
    "Content-Disposition": upstream.headers.get("content-disposition") ?? "inline",
  });
  const acceptRanges = upstream.headers.get("accept-ranges");
  if (acceptRanges) headers.set("Accept-Ranges", acceptRanges);
  const contentRange = upstream.headers.get("content-range");
  if (contentRange) headers.set("Content-Range", contentRange);
  const contentLength = upstream.headers.get("content-length");
  if (contentLength) headers.set("Content-Length", contentLength);

  return new Response(upstream.body, { status: upstream.status, headers });
}
