import { requireDeviceOrLocal } from "@/lib/device-auth";
import { LOCAL_USER_ID } from "@/lib/current-user";

import { proxyJobRequest } from "../_utils";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  return proxyJobRequest(
    `/jobs/queue?user_id=${encodeURIComponent(LOCAL_USER_ID)}`,
    undefined,
    "couldn't load downloads",
  );
}
