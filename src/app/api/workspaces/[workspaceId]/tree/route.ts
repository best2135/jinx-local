import { NextResponse } from "next/server";

import { getWorkspaceTree } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function GET(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  const url = new URL(request.url);
  const path = url.searchParams.get("path") ?? "";
  if (path.length > 400) return NextResponse.json({ error: "path is too long" }, { status: 400 });
  try {
    return NextResponse.json(await getWorkspaceTree(workspaceId, path));
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}
