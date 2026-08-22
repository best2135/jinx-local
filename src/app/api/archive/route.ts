import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { deleteAllArchive, listArchive } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await listArchive(LOCAL_USER_ID);
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "archive backend unreachable, try again in a sec");
  }
}

export async function DELETE(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await deleteAllArchive(LOCAL_USER_ID);
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "archive backend unreachable, try again in a sec");
  }
}
