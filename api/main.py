"""jinx-web's FastAPI backend — fully local, no cloud calls anywhere.

Chat only ever calls local Ollama (api/llm.py); image/video only ever call
local ComfyUI (api/image_models.py, api/video_models.py). Standalone package,
no dependency on any sibling repo.

Run from the jinx-web repo root:
    uvicorn api.main:app --host 0.0.0.0 --port 8000
"""
import asyncio
import base64
import os
import time
import uuid

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from api.config import LOCAL_LLM_MODEL
from api.llm import _call_local

from api import chat_store, db, image_models, settings_store, video_models
from api.image_models import MODEL_CHOICES, generate_image

INTERNAL_SECRET = os.getenv("API_SHARED_SECRET", "")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("WEB_ORIGIN", "http://localhost:3000").split(",") if o.strip()]

app = FastAPI(title="jinx-web API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def _require_internal_secret(secret: str | None):
    """The browser never calls this API directly — only the jinx-web Next.js
    server does, after checking a local session. This shared secret is what
    proves a request actually came from that server and not directly from
    the internet."""
    if not INTERNAL_SECRET or secret != INTERNAL_SECRET:
        raise HTTPException(status_code=401, detail="missing or invalid internal secret")


class ChatRequest(BaseModel):
    user_id: str
    session_id: str
    message: str


class ChatResponse(BaseModel):
    reply: str
    backend: str


class ImageRequest(BaseModel):
    prompt: str
    user_id: str
    model: str = "juggernaut"


class ImageResponse(BaseModel):
    image_base64: str
    backend: str
    model: str


class ModelInfo(BaseModel):
    key: str
    label: str
    hint: str | None = None


class ModelListResponse(BaseModel):
    models: list[ModelInfo]


class VideoRequest(BaseModel):
    prompt: str
    user_id: str
    model: str = video_models.DEFAULT_MODEL


class VideoJobResponse(BaseModel):
    job_id: str


class VideoStatusResponse(BaseModel):
    status: str
    error: str | None = None


class SessionCreateRequest(BaseModel):
    user_id: str


class SessionCreateResponse(BaseModel):
    session_id: str


class SessionInfo(BaseModel):
    id: str
    title: str
    updated_at: str


class SessionListResponse(BaseModel):
    sessions: list[SessionInfo]


class MessageInfo(BaseModel):
    role: str
    message: str
    created_at: str


class MessagesResponse(BaseModel):
    messages: list[MessageInfo]


class GenerationInfo(BaseModel):
    id: str
    kind: str
    model: str
    prompt: str
    created_at: str


class ArchiveListResponse(BaseModel):
    generations: list[GenerationInfo]


class SettingsResponse(BaseModel):
    name: str
    system_prompt: str


class SettingsUpdateRequest(BaseModel):
    name: str
    system_prompt: str


@app.on_event("startup")
async def _startup():
    await asyncio.to_thread(db.init_db)
    await settings_store.ensure_defaults()


@app.get("/health")
async def health():
    return {"ok": True, "models": list(MODEL_CHOICES)}


@app.get("/image", response_model=ModelListResponse)
async def image_models_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return ModelListResponse(
        models=[ModelInfo(key=k, label=v["label"], hint=v.get("hint")) for k, v in MODEL_CHOICES.items()]
    )


@app.get("/video", response_model=ModelListResponse)
async def video_models_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return ModelListResponse(
        models=[ModelInfo(key=k, label=v["label"], hint=v.get("hint")) for k, v in video_models.MODEL_CHOICES.items()]
    )


@app.post("/chat/sessions", response_model=SessionCreateResponse)
async def create_chat_session(req: SessionCreateRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    session_id = await chat_store.create_session(req.user_id)
    return SessionCreateResponse(session_id=session_id)


@app.get("/chat/sessions", response_model=SessionListResponse)
async def list_chat_sessions(user_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    sessions = await chat_store.list_sessions(user_id)
    return SessionListResponse(sessions=[SessionInfo(**s) for s in sessions])


@app.get("/chat/sessions/{session_id}/messages", response_model=MessagesResponse)
async def get_chat_session_messages(
    session_id: str, user_id: str, x_internal_secret: str | None = Header(default=None)
):
    _require_internal_secret(x_internal_secret)
    messages = await chat_store.get_messages(session_id, user_id)
    if messages is None:
        raise HTTPException(status_code=404, detail="unknown session")
    return MessagesResponse(messages=[MessageInfo(**m) for m in messages])


@app.delete("/chat/sessions/{session_id}")
async def delete_chat_session(session_id: str, user_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    ok = await chat_store.delete_session(session_id, user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="unknown session")
    return {"ok": True}


@app.get("/settings", response_model=SettingsResponse)
async def get_settings(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    settings = await settings_store.get_assistant_settings()
    return SettingsResponse(**settings)


@app.put("/settings", response_model=SettingsResponse)
async def update_settings(req: SettingsUpdateRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    name = req.name.strip()
    system_prompt = req.system_prompt.strip()
    if not name:
        raise HTTPException(status_code=400, detail="name can't be empty")
    if not system_prompt:
        raise HTTPException(status_code=400, detail="system prompt can't be empty")

    await settings_store.set_assistant_settings(name, system_prompt)
    return SettingsResponse(name=name, system_prompt=system_prompt)


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="empty message")

    owner = await asyncio.to_thread(db.session_owner, req.session_id)
    if owner is None or owner != req.user_id:
        raise HTTPException(status_code=404, detail="unknown session")

    history = await chat_store.recent_turns(req.session_id)
    settings = await settings_store.get_assistant_settings()
    system_prompt = settings_store.render_system_prompt(settings["name"], settings["system_prompt"])

    try:
        reply = (await asyncio.to_thread(_call_local, history, message, system_prompt)).strip()
    except Exception as e:
        print(f"[api/chat] local llm failed: {e}")
        raise HTTPException(status_code=502, detail="chat backend is down, try again in a sec")

    if not reply:
        raise HTTPException(status_code=502, detail="chat backend is down, try again in a sec")

    backend = f"local:{LOCAL_LLM_MODEL}"
    await chat_store.append_turn(req.session_id, "USER", message)
    await chat_store.append_turn(req.session_id, "CHATBOT", reply)
    return ChatResponse(reply=reply, backend=backend)


@app.post("/image", response_model=ImageResponse)
async def image(req: ImageRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    prompt = req.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="empty prompt")
    if req.model not in MODEL_CHOICES:
        raise HTTPException(status_code=400, detail=f"unknown model, choose one of {list(MODEL_CHOICES)}")

    try:
        data, backend = await asyncio.to_thread(generate_image, prompt, req.model)
    except TimeoutError:
        raise HTTPException(status_code=504, detail="image gen timed out, try again in a sec")
    except Exception as e:
        print(f"[api/image] generation failed: {e}")
        raise HTTPException(status_code=502, detail="image gen is down, try again in a sec")

    file_name = f"{uuid.uuid4().hex}.png"
    image_models.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    (image_models.IMAGE_DIR / file_name).write_bytes(data)
    await asyncio.to_thread(db.record_generation, req.user_id, "image", req.model, prompt, file_name)

    return ImageResponse(image_base64=base64.b64encode(data).decode("ascii"), backend=backend, model=req.model)


@app.post("/video", response_model=VideoJobResponse)
async def video(req: VideoRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    prompt = req.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="empty prompt")
    if req.model not in video_models.MODEL_CHOICES:
        raise HTTPException(
            status_code=400, detail=f"unknown model, choose one of {list(video_models.MODEL_CHOICES)}"
        )

    job_id = await asyncio.to_thread(video_models.start_job, prompt, req.user_id, req.model)
    return VideoJobResponse(job_id=job_id)


@app.get("/video/status/{job_id}", response_model=VideoStatusResponse)
async def video_status(job_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    job = video_models.get_job_status(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    return VideoStatusResponse(status=job["status"], error=job.get("error"))


@app.get("/video/result/{job_id}")
async def video_result(job_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    job = video_models.get_job_status(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail=f"job is {job['status']}, not ready yet")

    path = video_models.get_job_result_path(job_id)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="result file missing")
    return FileResponse(path, media_type="video/mp4", filename=f"jinx-video-{job_id}.mp4")


@app.get("/archive", response_model=ArchiveListResponse)
async def archive_list(user_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    generations = await asyncio.to_thread(db.list_generations, user_id)
    return ArchiveListResponse(generations=[GenerationInfo(**g) for g in generations])


@app.get("/archive/{gen_id}/file")
async def archive_file(gen_id: str, user_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    generation = await asyncio.to_thread(db.get_generation, gen_id, user_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="unknown generation")

    directory = image_models.IMAGE_DIR if generation["kind"] == "image" else video_models.VIDEO_DIR
    media_type = "image/png" if generation["kind"] == "image" else "video/mp4"
    path = directory / generation["file_name"]
    if not path.exists():
        raise HTTPException(status_code=404, detail="result file missing")
    return FileResponse(path, media_type=media_type, filename=generation["file_name"])


@app.delete("/archive/{gen_id}")
async def archive_delete(gen_id: str, user_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    generation = await asyncio.to_thread(db.delete_generation, gen_id, user_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="unknown generation")

    directory = image_models.IMAGE_DIR if generation["kind"] == "image" else video_models.VIDEO_DIR
    path = directory / generation["file_name"]
    path.unlink(missing_ok=True)
    return {"ok": True}
