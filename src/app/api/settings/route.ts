import { NextResponse } from "next/server";

import { BackendError, getAssistantSettings, updateAssistantSettings } from "@/lib/api";

export async function GET() {
  try {
    const result = await getAssistantSettings();
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}

export async function PUT(request: Request) {
  const {
    name,
    tagline,
    system_prompt: systemPrompt,
    hf_token: hfToken,
    chat_model: chatModel,
  } = await request.json();
  if (typeof name !== "string" || !name.trim()) {
    return NextResponse.json({ error: "name can't be empty" }, { status: 400 });
  }
  if (typeof systemPrompt !== "string" || !systemPrompt.trim()) {
    return NextResponse.json({ error: "system prompt can't be empty" }, { status: 400 });
  }

  try {
    const result = await updateAssistantSettings(
      name.trim(),
      typeof tagline === "string" ? tagline.trim() : "",
      systemPrompt.trim(),
      typeof hfToken === "string" ? hfToken.trim() : "",
      typeof chatModel === "string" ? chatModel.trim() : "",
    );
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
