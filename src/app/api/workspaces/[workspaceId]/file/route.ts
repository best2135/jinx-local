import { NextResponse } from "next/server";

import { getWorkspaceFile, saveWorkspaceFile } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function GET(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  const path = new URL(request.url).searchParams.get("path") ?? "";
  if (!path || path.length > 400) return NextResponse.json({ error: "a valid file path is required" }, { status: 400 });
  try {
    return NextResponse.json(await getWorkspaceFile(workspaceId, path));
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}

export async function PUT(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  const body = await request.json().catch(() => null);
  if (
    !body ||
    typeof body.path !== "string" ||
    !body.path ||
    body.path.length > 400 ||
    typeof body.content !== "string" ||
    body.content.length > 3_000_000 ||
    (body.expectedSha256 !== undefined && body.expectedSha256 !== null && typeof body.expectedSha256 !== "string")
  ) {
    return NextResponse.json({ error: "invalid workspace file payload" }, { status: 400 });
  }
  try {
    return NextResponse.json(
      await saveWorkspaceFile(workspaceId, body.path, body.content, body.expectedSha256 ?? null),
    );
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}
