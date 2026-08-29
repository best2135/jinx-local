import { NextResponse } from "next/server";

import { getAssistantSettings, updateAssistantSettings } from "@/lib/api";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET() {
  try {
    const result = await getAssistantSettings();
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}

export async function PUT(request: Request) {
  const {
    name,
    tagline,
    system_prompt: systemPrompt,
    hf_token: hfToken,
    chat_model: chatModel,
    image_model: imageModel,
    video_model: videoModel,
    internet_enabled: internetEnabled,
    mcp_servers: mcpServers,
    tool_router_model: toolRouterModel,
  } = await request.json();
  if (typeof name !== "string" || !name.trim()) {
    return NextResponse.json({ error: "name can't be empty" }, { status: 400 });
  }
  if (typeof systemPrompt !== "string") {
    return NextResponse.json({ error: "system prompt must be a string" }, { status: 400 });
  }

  try {
    const result = await updateAssistantSettings(
      name.trim(),
      typeof tagline === "string" ? tagline.trim() : "",
      systemPrompt.trim(),
      typeof hfToken === "string" ? hfToken.trim() : "",
      typeof chatModel === "string" ? chatModel.trim() : "",
      typeof imageModel === "string" ? imageModel.trim() : "",
      typeof videoModel === "string" ? videoModel.trim() : "",
      internetEnabled === true,
      Array.isArray(mcpServers)
        ? mcpServers
            .filter((server) => server && typeof server === "object")
            .map((server) => {
              const candidate = server as { name?: unknown; url?: unknown; enabled?: unknown; credential_ref?: unknown };
              return {
                name: typeof candidate.name === "string" ? candidate.name.trim() : "",
                url: typeof candidate.url === "string" ? candidate.url.trim() : "",
                enabled: candidate.enabled === true,
                ...(typeof candidate.credential_ref === "string" && candidate.credential_ref.trim()
                  ? { credential_ref: candidate.credential_ref.trim() }
                  : {}),
              };
            })
        : [],
      typeof toolRouterModel === "string" ? toolRouterModel.trim() : "qwen3.5:9b",
    );
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
