import { NextResponse } from "next/server";

import { mutateWorkspaceEntry, type WorkspaceEntryMutation } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

function parseMutation(body: unknown): WorkspaceEntryMutation | null {
  if (!body || typeof body !== "object") return null;
  const candidate = body as Record<string, unknown>;
  if (candidate.operation === "create") {
    if (
      typeof candidate.parentPath !== "string" ||
      typeof candidate.name !== "string" ||
      !["file", "directory"].includes(String(candidate.kind))
    ) return null;
    return {
      operation: "create",
      parentPath: candidate.parentPath,
      name: candidate.name,
      kind: candidate.kind as "file" | "directory",
    };
  }
  if (candidate.operation === "rename") {
    if (typeof candidate.path !== "string" || typeof candidate.name !== "string") return null;
    return { operation: "rename", path: candidate.path, name: candidate.name };
  }
  if (candidate.operation === "delete" && typeof candidate.path === "string") {
    return { operation: "delete", path: candidate.path };
  }
  return null;
}

export async function POST(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const mutation = parseMutation(await request.json().catch(() => null));
  if (!mutation) return NextResponse.json({ error: "invalid workspace entry operation" }, { status: 400 });
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await mutateWorkspaceEntry(workspaceId, mutation));
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}
