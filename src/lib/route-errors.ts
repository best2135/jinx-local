import { NextResponse } from "next/server";

import { BackendError } from "@/lib/api";

/** Keep every route's upstream failure contract identical. */
export function backendErrorResponse(error: unknown, fallback: string): NextResponse {
  if (error instanceof BackendError) {
    return NextResponse.json({ error: error.message }, { status: error.status });
  }
  return NextResponse.json({ error: fallback }, { status: 502 });
}

