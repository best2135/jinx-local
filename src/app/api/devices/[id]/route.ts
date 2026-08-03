import { NextResponse } from "next/server";

import { BackendError, revokeDevice } from "@/lib/api";

/** Revoke button in the web Settings page's "Paired Devices" list. */
export async function DELETE(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    await revokeDevice(id);
    return NextResponse.json({ ok: true });
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
