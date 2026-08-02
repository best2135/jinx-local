import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { fetchArchiveFile } from "@/lib/api";

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const upstream = await fetchArchiveFile(id, LOCAL_USER_ID);

  if (!upstream.ok || !upstream.body) {
    const detail = await upstream.json().catch(() => ({ detail: "file not available" }));
    return NextResponse.json({ error: detail.detail ?? "file not available" }, { status: upstream.status || 502 });
  }

  return new Response(upstream.body, {
    status: 200,
    headers: {
      "Content-Type": upstream.headers.get("content-type") ?? "application/octet-stream",
      "Content-Disposition": upstream.headers.get("content-disposition") ?? "inline",
    },
  });
}
