import { NextResponse } from "next/server";

import { getChatModelStatus } from "@/lib/api";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request) {
  const tag = new URL(request.url).searchParams.get("tag") ?? "";
  if (!tag.trim()) {
    return NextResponse.json({ error: "empty tag" }, { status: 400 });
  }

  try {
    const result = await getChatModelStatus(tag.trim());
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
