import { NextResponse } from "next/server";

import { getWorkspaceIndexStatus, startWorkspaceIndex } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function POST(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await startWorkspaceIndex(workspaceId));
  } catch (error) {
    return backendErrorResponse(error, "couldn't start the workspace index");
  }
}

export async function GET(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await getWorkspaceIndexStatus(workspaceId));
  } catch (error) {
    return backendErrorResponse(error, "couldn't read workspace index status");
  }
}
