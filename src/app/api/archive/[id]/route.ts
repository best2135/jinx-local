import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { deleteArchiveItem } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { id } = await params;

  try {
    await deleteArchiveItem(id, LOCAL_USER_ID);
    return NextResponse.json({ ok: true });
  } catch (err) {
    return backendErrorResponse(err, "archive backend unreachable, try again in a sec");
  }
}
