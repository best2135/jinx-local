import { NextResponse } from "next/server";

import {
  createCharacterNote,
  deleteCharacterAvatar,
  deleteCharacter,
  deleteCharacterNote,
  fetchCharacterAvatar,
  importBrowserCharacterContext,
  listCharacterNotes,
  setCharacterArchived,
  setDefaultCharacter,
  updateCharacterAvatar,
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
  try {
    if (path.length === 2 && path[1] === "avatar") {
      const upstream = await fetchCharacterAvatar(path[0], LOCAL_USER_ID);
      if (!upstream.ok || !upstream.body) {
        const detail = await upstream.json().catch(() => ({ detail: "profile picture not found" }));
        return NextResponse.json(
          { error: detail.detail ?? "profile picture not found" },
          { status: upstream.status || 502 },
        );
      }
      const headers = new Headers({
        "Content-Type": upstream.headers.get("content-type") ?? "image/webp",
        "Content-Disposition": upstream.headers.get("content-disposition") ?? "inline",
        "Cache-Control": upstream.headers.get("cache-control") ?? "private, max-age=3600",
      });
      const contentLength = upstream.headers.get("content-length");
      if (contentLength) headers.set("Content-Length", contentLength);
      return new Response(upstream.body, { status: upstream.status, headers });
    }
    if (path.length !== 2 || path[1] !== "notes") return badRoute();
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
  if (path.length === 2 && path[1] === "avatar") {
    const length = Number(request.headers.get("content-length") ?? "0");
    if (Number.isFinite(length) && length > 5 * 1024 * 1024) {
      return NextResponse.json({ error: "profile picture must be 5 MB or smaller" }, { status: 413 });
    }
    const contentType = request.headers.get("content-type") ?? "";
    const data = await request.arrayBuffer();
    if (data.byteLength > 5 * 1024 * 1024) {
      return NextResponse.json({ error: "profile picture must be 5 MB or smaller" }, { status: 413 });
    }
    try {
      return NextResponse.json(
        await updateCharacterAvatar(path[0], LOCAL_USER_ID, data, contentType),
      );
    } catch (error) {
      return backendErrorResponse(error, "character service is unavailable");
    }
  }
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
  try {
    if (path.length === 2 && path[1] === "avatar") {
      return NextResponse.json(await deleteCharacterAvatar(path[0], LOCAL_USER_ID));
    }
    if (path.length === 1) {
      return NextResponse.json(await deleteCharacter(path[0], LOCAL_USER_ID));
    }
    if (path.length !== 3 || path[1] !== "notes") return badRoute();
    return NextResponse.json(await deleteCharacterNote(path[0], path[2], LOCAL_USER_ID));
  } catch (error) {
    return backendErrorResponse(error, "character service is unavailable");
  }
}
