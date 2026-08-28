import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, MAX_BACKUP_BYTES, jsonBackendError } from "../_utils";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  let incoming: FormData;
  try {
    incoming = await request.formData();
  } catch {
    return NextResponse.json({ error: "choose a Jinx backup file" }, { status: 400 });
  }
  const file = incoming.get("file");
  if (!(file instanceof File)) return NextResponse.json({ error: "choose a Jinx backup file" }, { status: 400 });
  if (file.size > MAX_BACKUP_BYTES) {
    return NextResponse.json({ error: "backup exceeds the size limit" }, { status: 413 });
  }

  const form = new FormData();
  form.append("file", file, file.name || "jinx-backup.zip");
  try {
    const upstream = await fetch(`${FASTAPI_URL}/backup/inspect`, {
      method: "POST",
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      body: form,
      cache: "no-store",
    });
    if (!upstream.ok) return jsonBackendError(upstream, "couldn't inspect that backup");
    return NextResponse.json(await upstream.json());
  } catch {
    return NextResponse.json({ error: "couldn't inspect that backup" }, { status: 502 });
  }
}
