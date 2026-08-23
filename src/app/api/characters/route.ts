import { NextResponse } from "next/server";

import { createCharacter, listCharacters, type CharacterInput } from "@/lib/api";
import { LOCAL_USER_ID } from "@/lib/current-user";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const includeArchived = new URL(request.url).searchParams.get("includeArchived") === "true";
  try {
    return NextResponse.json(await listCharacters(LOCAL_USER_ID, includeArchived));
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const body = (await request.json().catch(() => null)) as CharacterInput | null;
  if (!body || typeof body.name !== "string" || typeof body.role !== "string" || typeof body.goal !== "string") {
    return NextResponse.json({ error: "name, role, and goal are required" }, { status: 400 });
  }
  try {
    return NextResponse.json(await createCharacter(LOCAL_USER_ID, body));
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}
