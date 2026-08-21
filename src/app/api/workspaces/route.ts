import { NextResponse } from "next/server";

import { listWorkspaces, openWorkspace } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  try {
    return NextResponse.json(await listWorkspaces());
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const body = await request.json().catch(() => null);
  if (!body || typeof body.relativePath !== "string" || body.relativePath.length > 400) {
    return NextResponse.json({ error: "relativePath must be a short workspace-relative path" }, { status: 400 });
  }
  try {
    return NextResponse.json(await openWorkspace(body.relativePath));
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}
