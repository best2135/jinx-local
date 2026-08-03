import { NextResponse } from "next/server";

import { BackendError, completePairing } from "@/lib/api";

/**
 * Called by the phone itself (over LAN/Tailscale, no device token yet — that's
 * exactly what this endpoint issues) to redeem a pairing code scanned from
 * the web Settings page's QR code.
 */
export async function POST(request: Request) {
  const { code, device_name: deviceName } = await request.json();
  if (typeof code !== "string" || !code.trim()) {
    return NextResponse.json({ error: "missing code" }, { status: 400 });
  }

  try {
    const result = await completePairing(code.trim(), typeof deviceName === "string" ? deviceName : "");
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
