import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { BackendError, deleteArchiveItem } from "@/lib/api";

export async function DELETE(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;

  try {
    await deleteArchiveItem(id, LOCAL_USER_ID);
    return NextResponse.json({ ok: true });
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "archive backend unreachable, try again in a sec" }, { status: 502 });
  }
}
