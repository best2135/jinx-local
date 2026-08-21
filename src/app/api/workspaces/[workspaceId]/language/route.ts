import { NextResponse } from "next/server";

import { requestWorkspaceLanguage } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function POST(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object" || typeof (body as Record<string, unknown>).path !== "string" || typeof (body as Record<string, unknown>).language !== "string") {
    return NextResponse.json({ error: "invalid language-service request" }, { status: 400 });
  }
  const candidate = body as Record<string, unknown>;
  const operation = candidate.operation === "completion" ? "completion" : "diagnostics";
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await requestWorkspaceLanguage(workspaceId, {
      operation,
      path: candidate.path as string,
      language: candidate.language as string,
      line: typeof candidate.line === "number" ? candidate.line : 1,
      column: typeof candidate.column === "number" ? candidate.column : 1,
    }));
  } catch (error) {
    return backendErrorResponse(error, "language service unavailable, configure a local server first");
  }
}
