import { NextResponse } from "next/server";

import { askNativeWorkspaceAssistant, type CodeAction } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

const ACTIONS = new Set<CodeAction>(["ask", "explain", "fix", "refactor", "tests", "document", "plan"]);

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object") return NextResponse.json({ error: "invalid coding assistant payload" }, { status: 400 });
  const candidate = body as Record<string, unknown>;
  if (typeof candidate.action !== "string" || !ACTIONS.has(candidate.action as CodeAction) || typeof candidate.prompt !== "string" || !candidate.prompt.trim() || !Array.isArray(candidate.files) || candidate.files.length < 1 || candidate.files.length > 9 || candidate.files.some((file) => !file || typeof file !== "object" || typeof (file as Record<string, unknown>).path !== "string" || typeof (file as Record<string, unknown>).content !== "string")) {
    return NextResponse.json({ error: "invalid native coding assistant payload" }, { status: 400 });
  }
  try {
    return NextResponse.json(await askNativeWorkspaceAssistant({
      action: candidate.action as CodeAction,
      prompt: candidate.prompt,
      files: candidate.files as Array<{ path: string; content: string }>,
      activeFile: typeof candidate.activeFile === "string" ? candidate.activeFile : null,
      selectedText: typeof candidate.selectedText === "string" ? candidate.selectedText : null,
      terminalContext: null,
    }));
  } catch (error) {
    return backendErrorResponse(error, "coding assistant unavailable, try again in a sec");
  }
}
