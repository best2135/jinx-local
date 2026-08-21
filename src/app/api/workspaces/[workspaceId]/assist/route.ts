import { NextResponse } from "next/server";

import { askWorkspaceAssistant, type CodeAction } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

const ACTIONS = new Set<CodeAction>(["ask", "explain", "fix", "refactor", "tests", "document", "plan"]);

export async function POST(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object") {
    return NextResponse.json({ error: "invalid coding assistant payload" }, { status: 400 });
  }
  const candidate = body as Record<string, unknown>;
  if (
    typeof candidate.action !== "string" ||
    !ACTIONS.has(candidate.action as CodeAction) ||
    typeof candidate.prompt !== "string" ||
    !candidate.prompt.trim() ||
    candidate.prompt.length > 4_000 ||
    (candidate.activeFile !== undefined && candidate.activeFile !== null && typeof candidate.activeFile !== "string") ||
    (candidate.selectedText !== undefined && candidate.selectedText !== null && typeof candidate.selectedText !== "string") ||
    (candidate.terminalContext !== undefined && candidate.terminalContext !== null && typeof candidate.terminalContext !== "string") ||
    (candidate.contextQuery !== undefined && candidate.contextQuery !== null && typeof candidate.contextQuery !== "string") ||
    (candidate.includeProjectContext !== undefined && typeof candidate.includeProjectContext !== "boolean") ||
    (candidate.referencedFiles !== undefined &&
      (!Array.isArray(candidate.referencedFiles) || candidate.referencedFiles.length > 8 || candidate.referencedFiles.some((item) => typeof item !== "string")))
  ) {
    return NextResponse.json({ error: "invalid coding assistant payload" }, { status: 400 });
  }
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(
      await askWorkspaceAssistant(workspaceId, {
        action: candidate.action as CodeAction,
        prompt: candidate.prompt,
        activeFile: typeof candidate.activeFile === "string" ? candidate.activeFile : null,
        selectedText: typeof candidate.selectedText === "string" ? candidate.selectedText : null,
        referencedFiles: Array.isArray(candidate.referencedFiles) ? candidate.referencedFiles as string[] : [],
        terminalContext: typeof candidate.terminalContext === "string" ? candidate.terminalContext : null,
        contextQuery: typeof candidate.contextQuery === "string" ? candidate.contextQuery : null,
        includeProjectContext: candidate.includeProjectContext === true,
      }),
    );
  } catch (error) {
    return backendErrorResponse(error, "coding assistant unavailable, try again in a sec");
  }
}
