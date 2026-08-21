import { NextResponse } from "next/server";

import { applyWorkspaceEdit } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function POST(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const body = await request.json().catch(() => null);
  if (
    !body ||
    typeof body.path !== "string" ||
    !body.path ||
    body.path.length > 400 ||
    typeof body.content !== "string" ||
    body.content.length > 3_000_000 ||
    typeof body.expectedSha256 !== "string" ||
    !/^[a-f0-9]{64}$/i.test(body.expectedSha256)
  ) {
    return NextResponse.json({ error: "invalid workspace edit" }, { status: 400 });
  }
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(
      await applyWorkspaceEdit(workspaceId, body.path, body.content, body.expectedSha256),
    );
  } catch (error) {
    return backendErrorResponse(error, "workspace edit could not be applied");
  }
}
