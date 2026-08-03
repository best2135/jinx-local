import { NextResponse } from "next/server";

import { BackendError, getChatModelStatus } from "@/lib/api";

export async function GET(request: Request) {
  const tag = new URL(request.url).searchParams.get("tag") ?? "";
  if (!tag.trim()) {
    return NextResponse.json({ error: "empty tag" }, { status: 400 });
  }

  try {
    const result = await getChatModelStatus(tag.trim());
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
