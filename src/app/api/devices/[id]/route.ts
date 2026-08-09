import { NextResponse } from "next/server";

import { revokeDevice } from "@/lib/api";
import { backendErrorResponse } from "@/lib/route-errors";

/** Revoke button in the web Settings page's "Paired Devices" list. */
export async function DELETE(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    await revokeDevice(id);
    return NextResponse.json({ ok: true });
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
