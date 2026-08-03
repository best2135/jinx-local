import "server-only";

import { validateDevice } from "@/lib/api";

/**
 * Mobile clients authenticate with a per-device token minted during pairing
 * (see /api/pairing/*), sent as X-Device-Token. The existing web app never
 * sends this header — requests without it are treated as trusted local web
 * traffic, exactly as before this existed, so nothing changes for the
 * browser UI. Requests that DO send the header must present a token that
 * validates against a live, unrevoked device or they're rejected before
 * reaching any backend call.
 */

const CACHE_TTL_MS = 30_000;
const validationCache = new Map<string, { validUntil: number; deviceId: string | null }>();

export async function requireDeviceOrLocal(request: Request): Promise<Response | null> {
  const token = request.headers.get("x-device-token");
  if (!token) return null;
  return validate(token);
}

/**
 * For routes with no legacy no-token caller to stay compatible with (e.g.
 * /api/system/health) — always demands a valid, unrevoked device token
 * rather than falling back to same-origin trust.
 */
export async function requireDevice(request: Request): Promise<Response | null> {
  const token = request.headers.get("x-device-token");
  if (!token) return unauthorized();
  return validate(token);
}

async function validate(token: string): Promise<Response | null> {
  const cached = validationCache.get(token);
  if (cached && cached.validUntil > Date.now()) {
    return cached.deviceId ? null : unauthorized();
  }

  const result = await validateDevice(token).catch(() => ({ valid: false, device_id: null }));
  validationCache.set(token, {
    validUntil: Date.now() + CACHE_TTL_MS,
    deviceId: result.valid ? result.device_id : null,
  });
  return result.valid ? null : unauthorized();
}

function unauthorized(): Response {
  return Response.json({ error: "invalid or revoked device token" }, { status: 401 });
}
