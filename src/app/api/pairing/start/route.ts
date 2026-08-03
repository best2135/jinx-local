import { NextResponse } from "next/server";

import { BackendError, startPairing } from "@/lib/api";

/**
 * Called from the web Settings page (trusted local traffic, no device token
 * involved) to mint a pairing code + QR payload for a phone to scan.
 */
export async function POST() {
  try {
    const result = await startPairing();
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
