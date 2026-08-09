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
    );
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
