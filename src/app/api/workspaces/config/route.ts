import { NextResponse } from "next/server";

import { getWorkspaceConfig } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  try {
    return NextResponse.json(await getWorkspaceConfig());
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}
