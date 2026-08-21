import { NextResponse } from "next/server";

import { getWorkspaceGit } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function GET(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await getWorkspaceGit(workspaceId));
  } catch (error) {
    return backendErrorResponse(error, "couldn't read local Git status");
  }
}
