import { NextResponse } from "next/server";

import { deleteWorkspace, setWorkspaceActive } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function PATCH(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  const body = await request.json().catch(() => null);
  if (!body || typeof body.active !== "boolean") {
    return NextResponse.json({ error: "active must be a boolean" }, { status: 400 });
  }
  try {
    return NextResponse.json(await setWorkspaceActive(workspaceId, body.active));
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}

export async function DELETE(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await deleteWorkspace(workspaceId));
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}
