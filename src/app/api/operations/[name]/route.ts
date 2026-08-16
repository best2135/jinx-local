import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { startOperation } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function POST(request: Request, { params }: { params: Promise<{ name: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { name } = await params;
  const { inputArtifactId, prompt, model } = await request.json();
  if (typeof inputArtifactId !== "string" || !inputArtifactId) {
    return NextResponse.json({ error: "missing inputArtifactId" }, { status: 400 });
  }

  try {
    const job = await startOperation(name, LOCAL_USER_ID, inputArtifactId, {
      prompt: typeof prompt === "string" ? prompt : undefined,
      model: typeof model === "string" ? model : undefined,
    });
    return NextResponse.json(job);
  } catch (err) {
    return backendErrorResponse(err, "operations backend unreachable, try again in a sec");
  }
}
