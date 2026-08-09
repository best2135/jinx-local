import { NextResponse } from "next/server";

import { startPairing } from "@/lib/api";
import { backendErrorResponse } from "@/lib/route-errors";

/**
 * Called from the web Settings page (trusted local traffic, no device token
 * involved) to mint a pairing code + QR payload for a phone to scan.
 */
export async function POST() {
  try {
    const result = await startPairing();
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
