import { NextResponse } from "next/server";

import {
  createCharacterNote,
  deleteCharacterNote,
  importBrowserCharacterContext,
  listCharacterNotes,
  setCharacterArchived,
  setDefaultCharacter,
  updateCharacter,
  updateCharacterNote,
  type CharacterInput,
  type CharacterNote,
} from "@/lib/api";
import { LOCAL_USER_ID } from "@/lib/current-user";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

type RouteContext = { params: Promise<{ path: string[] }> };

function badRoute() {
  return NextResponse.json({ error: "unknown character operation" }, { status: 404 });
}

export async function GET(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const path = (await context.params).path;
  if (path.length !== 2 || path[1] !== "notes") return badRoute();
  try {
    return NextResponse.json(await listCharacterNotes(path[0], LOCAL_USER_ID));
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}

export async function POST(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const path = (await context.params).path;
  const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
  try {
    if (path.length === 1 && path[0] === "import-context") {
      const input = body as {
        assistant_name?: unknown;
        persona?: unknown;
        memories?: unknown;
        lore?: unknown;
        active_session_id?: unknown;
      };
      return NextResponse.json(
        await importBrowserCharacterContext(LOCAL_USER_ID, {
          assistant_name: typeof input.assistant_name === "string" ? input.assistant_name : "Jinx",
          persona: typeof input.persona === "string" ? input.persona.slice(0, 1600) : "",
          memories: Array.isArray(input.memories)
            ? input.memories.filter((value): value is string => typeof value === "string").slice(0, 24)
            : [],
          lore: Array.isArray(input.lore)
            ? input.lore.filter(
                (value): value is { id: string; title: string; keywords: string; content: string } =>
                  Boolean(value) &&
                  typeof value === "object" &&
                  typeof (value as { id?: unknown }).id === "string" &&
                  typeof (value as { title?: unknown }).title === "string" &&
                  typeof (value as { keywords?: unknown }).keywords === "string" &&
                  typeof (value as { content?: unknown }).content === "string",
              ).slice(0, 24)
            : [],
          ...(typeof input.active_session_id === "string"
            ? { active_session_id: input.active_session_id }
            : {}),
        }),
      );
    }
    if (path.length === 2 && (path[1] === "archive" || path[1] === "restore")) {
      return NextResponse.json(
        await setCharacterArchived(path[0], LOCAL_USER_ID, path[1] === "archive"),
      );
    }
    if (path.length === 2 && path[1] === "notes") {
      const input = body as Pick<CharacterNote, "type" | "title" | "keywords" | "content">;
      return NextResponse.json(await createCharacterNote(path[0], LOCAL_USER_ID, input));
    }
    return badRoute();
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}

export async function PUT(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const path = (await context.params).path;
  if (path.length !== 1 || path[0] !== "default") return badRoute();
  const body = (await request.json().catch(() => ({}))) as { characterId?: unknown };
  if (body.characterId !== null && body.characterId !== undefined && typeof body.characterId !== "string") {
    return NextResponse.json({ error: "characterId must be a string or null" }, { status: 400 });
  }
  try {
    return NextResponse.json(
      await setDefaultCharacter(
        LOCAL_USER_ID,
        typeof body.characterId === "string" ? body.characterId : null,
      ),
    );
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}

export async function PATCH(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const path = (await context.params).path;
  const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
  try {
    if (path.length === 1) {
      return NextResponse.json(await updateCharacter(path[0], LOCAL_USER_ID, body as Partial<CharacterInput>));
    }
    if (path.length === 3 && path[1] === "notes") {
      return NextResponse.json(
        await updateCharacterNote(
          path[0],
          path[2],
          LOCAL_USER_ID,
          body as Pick<CharacterNote, "title" | "keywords" | "content">,
        ),
      );
    }
    return badRoute();
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}

export async function DELETE(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const path = (await context.params).path;
  if (path.length !== 3 || path[1] !== "notes") return badRoute();
  try {
    return NextResponse.json(await deleteCharacterNote(path[0], path[2], LOCAL_USER_ID));
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}
