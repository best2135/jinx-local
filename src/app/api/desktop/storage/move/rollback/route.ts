import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson, unavailable } from "../../_utils";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/storage/move/rollback`, {
      method: "POST",
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    return proxyJson(response, "couldn't roll back the Jinx Library move");
  } catch {
    return unavailable("couldn't roll back the Jinx Library move");
  }
}
