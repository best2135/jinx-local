import { networkInterfaces } from "node:os";

import { NextResponse } from "next/server";

import { startPairing } from "@/lib/api";
import { backendErrorResponse } from "@/lib/route-errors";

// A phone scanning the pairing QR needs an address that resolves to *this*
// machine from the phone's network, not the desktop browser's own idea of
// "localhost" — window.location.origin on the client is wrong whenever
// Settings is opened at http://localhost:3000 (works fine on desktop,
// meaningless to a phone). Detect LAN- and Tailscale-reachable addresses
// server-side instead, independent of how the browser got here. Which one
// to use in the QR is a choice only the caller (Settings page) can make: a
// plain private-LAN IP only works while the phone is on the same Wi-Fi, and
// a Tailscale address only works once the phone has joined the same tailnet
// — see the `network` request field below.
const EXCLUDED_INTERFACE_PATTERN = /^(docker|br-|veth|virbr)/i;

function isTailscaleAddress(address: string): boolean {
  const match = /^100\.(\d{1,3})\./.exec(address);
  if (!match) return false;
  const second = Number(match[1]);
  return second >= 64 && second <= 127;
}

function isPrivateLanAddress(address: string): boolean {
  return (
    /^192\.168\./.test(address) ||
    /^10\./.test(address) ||
    /^172\.(1[6-9]|2\d|3[01])\./.test(address)
  );
}

function detectAddresses(): { lan: string | null; tailscale: string | null } {
  const candidates = Object.entries(networkInterfaces())
    .filter(([name]) => !EXCLUDED_INTERFACE_PATTERN.test(name))
    .flatMap(([, infos]) => infos ?? [])
    .filter((info) => info.family === "IPv4" && !info.internal)
    .map((info) => info.address);

  const port = process.env.PORT ?? "3000";
  const lan = candidates.find(isPrivateLanAddress);
  const tailscale = candidates.find(isTailscaleAddress);
  return {
    lan: lan ? `http://${lan}:${port}` : null,
    tailscale: tailscale ? `http://${tailscale}:${port}` : null,
  };
}

/**
 * Called from the web Settings page (trusted local traffic, no device token
 * involved) to mint a pairing code + QR payload for a phone to scan.
 * `network: "tailscale"` asks for a Tailscale-reachable address instead of
 * a plain LAN one, for pairing a phone that's away from home Wi-Fi — the
 * phone must already be signed into the same tailnet as this machine.
 */
export async function POST(request: Request) {
  const body = await request.json().catch(() => ({}));
  const network = body && typeof body === "object" && "network" in body ? body.network : undefined;

  const addresses = detectAddresses();
  let host: string | null;
  if (network === "tailscale") {
    if (!addresses.tailscale) {
      return NextResponse.json(
        { error: "Tailscale isn't running on this machine — install and start it, then try again." },
        { status: 400 },
      );
    }
    host = addresses.tailscale;
  } else {
    host = addresses.lan ?? addresses.tailscale;
  }

  try {
    const result = await startPairing();
    return NextResponse.json({ ...result, host });
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
