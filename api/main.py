"""jinx-web's FastAPI backend — fully local, no cloud calls anywhere.

Chat only ever calls local Ollama (api/llm.py); image/video generation
renders through local ComfyUI (api/image_models.py, api/video_models.py),
after every prompt is unconditionally rewritten by the same local Ollama
server (api/prompt_enhancer.py) — no toggle to skip it. Standalone package,
no dependency on any sibling repo.

Run from the jinx-web repo root:
    uvicorn api.main:app --host 0.0.0.0 --port 8000
"""
import asyncio
import base64
import binascii
import hashlib
import json
import os
import queue
import secrets
import threading
import uuid
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from api import (
    chat_store,
    db,
    image_models,
    job_states,
    models_download,
    operations,
    settings_store,
    system_health,
    video_models,
    workflows,
)
from api.chat_visuals import add_image_tool_instructions, extract_image_prompt
from api.image_intent import route_image_intent
from api.image_models import MODEL_CHOICES
from api.llm import _call_local, generate_title, stream_local
from api.providers import comfyui

PAIRING_CODE_TTL_SECONDS = 300

INTERNAL_SECRET = os.getenv("API_SHARED_SECRET", "")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("WEB_ORIGIN", "http://localhost:3000").split(",") if o.strip()]

app = FastAPI(title="jinx-web API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["*"],
)


def _require_internal_secret(secret: str | None):
    """The browser never calls this API directly — only the jinx-web Next.js
    server does, after checking a local session. This shared secret is what
    proves a request actually came from that server and not directly from
    the internet."""
    if not INTERNAL_SECRET or secret != INTERNAL_SECRET:
        raise HTTPException(status_code=401, detail="missing or invalid internal secret")


class ChatImageInput(BaseModel):
    data_base64: str
    name: str = "image"
    mime_type: str = "image/png"
    source_generation_id: str | None = None


class ChatRequest(BaseModel):
    user_id: str
    session_id: str
    message: str
    context: str | None = None
    allow_image_generation: bool = False
    image_model: str | None = None
    image_mode: Literal["auto", "chat", "image_generate", "image_edit"] = "auto"
    attachments: list[ChatImageInput] = Field(default_factory=list)


class ChatAttachment(BaseModel):
    kind: str
    generation_id: str
    prompt: str
    model: str
    mode: str = "text-to-image"


class ChatInputImage(BaseModel):
    name: str
    mime_type: str
    source_generation_id: str | None = None


class ChatInputAttachments(BaseModel):
    kind: Literal["input_images"] = "input_images"
    images: list[ChatInputImage]


class ChatImageResponse(BaseModel):
    generation_id: str
    prompt: str
    model: str
    image_base64: str
    mode: Literal["text-to-image", "image-to-image"] = "text-to-image"


class ChatResponse(BaseModel):
    reply: str
    backend: str
    model: str
    image: ChatImageResponse | None = None
    image_error: str | None = None
    title: str | None = None
    mode: Literal["chat", "image_generate", "image_edit"] = "chat"


class ImageRequest(BaseModel):
    prompt: str
    user_id: str
    model: str = "juggernaut"
    width: int | None = None
    height: int | None = None


class ImageJobResponse(BaseModel):
    job_id: str
    warning: str | None = None


class ImageStatusResponse(BaseModel):
    status: str
    error: str | None = None
    status_text: str | None = None
    progress: float | None = None


class ModelInfo(BaseModel):
    key: str
    label: str
    hint: str | None = None
    type: str | None = None
    installed: bool = False
    size_gb: float | None = None
    license: str | None = None
    license_note: str | None = None
    source_url: str | None = None
    downloadable: bool = False
    capabilities: list[str] = []


class ModelListResponse(BaseModel):
    models: list[ModelInfo]


class ChatModelListResponse(BaseModel):
    models: list[ModelInfo]
    default_model: str


class ModelDownloadRequest(BaseModel):
    kind: str
    key: str
    user_id: str = "local"


class ModelDownloadJobResponse(BaseModel):
    job_id: str


class ModelDownloadStatusResponse(BaseModel):
    status: str
    progress: float | None = None
    status_text: str | None = None
    error: str | None = None


class ChatModelStatusResponse(BaseModel):
    installed: bool


class VideoRequest(BaseModel):
    prompt: str
    user_id: str
    model: str = video_models.DEFAULT_MODEL
    source_image_base64: str | None = None


class VideoJobResponse(BaseModel):
    job_id: str
    warning: str | None = None


class VideoStatusResponse(BaseModel):
    status: str
    error: str | None = None
    status_text: str | None = None
    progress: float | None = None


class JobCancelResponse(BaseModel):
    ok: bool


class OperationRequest(BaseModel):
    user_id: str
    input_artifact_id: str | None = None
    prompt: str | None = None
    model: str | None = None


class OperationResponse(BaseModel):
    job_id: str


class VideoChainRequest(BaseModel):
    prompt: str
    user_id: str
    num_clips: int = 4
    source_image_base64: str | None = None
    model: str | None = None


class SessionCreateRequest(BaseModel):
    user_id: str
    model: str | None = None
    workflow: str | None = "general"


class SessionCreateResponse(BaseModel):
    session_id: str
    model: str
    workflow: str = "general"


class SessionInfo(BaseModel):
    id: str
    title: str
    updated_at: str
    model: str
    workflow: str = "general"
    pinned: bool = False
    snippet: str | None = None


class SessionUpdateRequest(BaseModel):
    user_id: str
    model: str | None = None
    title: str | None = None
    pinned: bool | None = None
    workflow: str | None = None


class SessionBranchRequest(BaseModel):
    user_id: str
    message_index: int | None = None


class SessionListResponse(BaseModel):
    sessions: list[SessionInfo]


class MessageInfo(BaseModel):
    role: str
    message: str
    created_at: str
    attachment: ChatAttachment | ChatInputAttachments | None = None


class MessagesResponse(BaseModel):
    messages: list[MessageInfo]
    model: str
    workflow: str = "general"


class GenerationInfo(BaseModel):
    id: str
    kind: str
    model: str
    prompt: str
    created_at: str
    job_id: str | None = None
    parent_id: str | None = None
    operation: str | None = None
    params_json: str | None = None
    session_id: str | None = None


class ArchiveListResponse(BaseModel):
    generations: list[GenerationInfo]


class SettingsResponse(BaseModel):
    name: str
    tagline: str
    system_prompt: str
    hf_token: str
    chat_model: str
    image_model: str
    video_model: str


class SettingsUpdateRequest(BaseModel):
    name: str
    tagline: str = ""
    system_prompt: str
    hf_token: str = ""
    chat_model: str = ""
    image_model: str = ""
    video_model: str = ""


class PairingStartResponse(BaseModel):
    code: str
    expires_at: str


class PairingCompleteRequest(BaseModel):
    code: str
    device_name: str


class PairingCompleteResponse(BaseModel):
    device_id: str
    token: str


class DeviceValidateRequest(BaseModel):
    token: str


class DeviceValidateResponse(BaseModel):
    valid: bool
    device_id: str | None = None


class DeviceInfo(BaseModel):
    id: str
    name: str
    created_at: str
    last_seen_at: str
    revoked: bool


class DeviceListResponse(BaseModel):
    devices: list[DeviceInfo]


class GpuInfo(BaseModel):
    index: int
    name: str
    utilization_pct: int
    vram_used_mb: int
    vram_total_mb: int
    temp_c: int


class ContainerInfo(BaseModel):
    name: str
    status: str


class SystemHealthResponse(BaseModel):
    gpu: list[GpuInfo]
    containers: list[ContainerInfo]


@app.on_event("startup")
async def _startup():
    await asyncio.to_thread(db.init_db)
    await settings_store.ensure_defaults()


def _ollama_registry_error(exc: Exception) -> HTTPException:
    print(f"[api/models] Ollama registry unavailable: {exc}")
    return HTTPException(
        status_code=502,
        detail="Ollama is unavailable, so installed chat models can't be checked",
    )


async def _resolve_installed_chat_model(tag: str) -> str:
    candidate = tag.strip()
    if not candidate:
        raise HTTPException(status_code=400, detail="chat model can't be empty")
    try:
        canonical = await asyncio.to_thread(models_download.resolve_installed_chat_model, candidate)
    except models_download.OllamaUnavailableError as exc:
        raise _ollama_registry_error(exc) from exc
    if canonical is None:
        raise HTTPException(status_code=400, detail=f"chat model '{candidate}' is not installed")
    return canonical


async def _route_workflow_model(workflow: str, fallback_model: str) -> str | None:
    """Choose a mode-specific installed tag when Ollama is reachable.

    A workflow should never make a new chat impossible just because the model
    registry is temporarily unavailable. Returning ``None`` preserves the
    existing settings fallback and lets the normal chat error explain the
    service problem if the model itself is not available.
    """

    if workflow == "general":
        return None
    if not workflows.enabled():
        return None
    try:
        installed = await asyncio.to_thread(models_download.list_chat_models)
    except Exception as exc:
        print(f"[api/chat] workflow model routing skipped: {exc}")
        return None
    return workflows.choose_model(workflow, installed, fallback_model)


async def _prepare_workflow_prompt(
    session: dict,
    settings: dict,
    message: str,
    history: list[dict] | None = None,
    context: str = "",
) -> tuple[str, str]:
    workflow = workflows.normalize_workflow(session.get("workflow"))
    installed: list[dict] = []
    if not session.get("model") and workflow != "general":
        try:
            installed = await asyncio.to_thread(models_download.list_chat_models)
        except Exception as exc:
            print(f"[api/chat] workflow model lookup skipped: {exc}")

    # Keep context structured inside the workflow graph. Previously this was
    # flattened into the base prompt before LangGraph saw it, which made
    # relevance selection impossible.
    base_prompt = settings_store.render_system_prompt(settings["name"], settings["system_prompt"])
    if not workflows.enabled():
        # The experimental workflow layer is opt-in. In the default mode,
        # context, workflow instructions, LangChain prompt composition, and
        # LangFlow guidance must not alter an ordinary Ollama conversation.
        return base_prompt, str(session.get("model") or settings["chat_model"])
    prepared = await asyncio.to_thread(
        workflows.prepare,
        workflow,
        base_system_prompt=base_prompt,
        fallback_model=settings["chat_model"],
        installed_models=installed,
        user_message=message,
        history=history or [],
        context=context,
    )
    return str(prepared.get("system_prompt") or base_prompt), str(
        session.get("model") or prepared.get("model") or settings["chat_model"]
    )


async def _select_installed_image_model(candidate: str | None, *, require_edit: bool = False) -> str | None:
    """Return an installed image model, optionally constrained to img2img."""

    requested = (candidate or "").strip()
    try:
        models = await asyncio.to_thread(models_download.list_models, "image")
    except Exception as exc:
        print(f"[api/chat] image model registry unavailable: {exc}")
        return None
    installed = [model["key"] for model in models if model.get("installed")]
    if requested:
        if requested not in MODEL_CHOICES or requested not in installed:
            return None
        if require_edit and "image_to_image" not in MODEL_CHOICES[requested].get("capabilities", []):
            return None
        return requested
    if require_edit:
        return next(
            (key for key in installed if "image_to_image" in MODEL_CHOICES.get(key, {}).get("capabilities", [])),
            None,
        )
    return installed[0] if installed else None


_MAX_CHAT_IMAGE_BYTES = 12 * 1024 * 1024


def _decode_chat_image(attachment: ChatImageInput) -> bytes:
    """Decode and bound one browser-provided image before it reaches ComfyUI."""
    mime_type = attachment.mime_type.strip().lower()
    if not mime_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="chat attachments must be images")
    encoded = attachment.data_base64.strip()
    if encoded.startswith("data:") and "," in encoded:
        encoded = encoded.split(",", 1)[1]
    if len(encoded) > ((_MAX_CHAT_IMAGE_BYTES * 4) // 3) + 4096:
        raise HTTPException(status_code=413, detail="image attachment is too large")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="invalid image attachment") from None
    if not data:
        raise HTTPException(status_code=400, detail="image attachment is empty")
    if len(data) > _MAX_CHAT_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="image attachment is too large")
    return data


async def _prepare_chat_attachments(
    attachments: list[ChatImageInput], user_id: str,
) -> tuple[list[tuple[bytes, dict]], ChatInputAttachments | None]:
    if len(attachments) > 4:
        raise HTTPException(status_code=400, detail="attach up to four images per message")
    sources: list[tuple[bytes, dict]] = []
    metadata: list[ChatInputImage] = []
    for attachment in attachments:
        source_id = attachment.source_generation_id.strip() if attachment.source_generation_id else None
        if source_id:
            generation = await asyncio.to_thread(db.get_generation, source_id, user_id)
            if generation is None or generation.get("kind") != "image":
                raise HTTPException(status_code=400, detail="one attached library image is unavailable")
        data = _decode_chat_image(attachment)
        name = attachment.name.strip()[:120] or "image"
        mime_type = attachment.mime_type.strip().lower() or "image/png"
        source = {
            "name": name,
            "mime_type": mime_type,
            "source_generation_id": source_id,
        }
        sources.append((data, source))
        metadata.append(ChatInputImage(**source))
    input_attachment = ChatInputAttachments(images=metadata) if metadata else None
    return sources, input_attachment


_IMAGE_JOB_POLL_INTERVAL = 0.5  # seconds — a tight in-process loop, not a client-facing poll


async def _await_image_job(job_id: str, user_id: str) -> bytes:
    """Blocks until an image_models job reaches a terminal status, returning
    its PNG bytes on success. This is chat visuals' own polling, internal to
    the request handler — the reply still waits for the image exactly like
    it did when generate_image() was one blocking call; only the mechanism
    changed, not the timing, now that image generation is a real job (see
    ORCHESTRATION_PLAN.md Phase 3)."""
    while True:
        job = await asyncio.to_thread(image_models.get_job_status, job_id, user_id)
        if job is None:
            raise RuntimeError("image job disappeared")
        if job["status"] == job_states.DONE:
            path = image_models.get_job_result_path(job_id, user_id)
            if path is None or not path.exists():
                raise RuntimeError("image job finished but its result file is missing")
            return await asyncio.to_thread(path.read_bytes)
        if job["status"] in job_states.TERMINAL_STATUSES:
            error = job.get("error") or f"image generation {job['status']}"
            # Preserve the TimeoutError/Exception distinction the chat
            # routes' except blocks use for a friendlier message — the job
            # boundary only leaves us a string, so match it against the
            # provider's own well-known message instead of the exception
            # type itself, which doesn't survive the job_runner boundary.
            if comfyui.TIMEOUT_MESSAGE in error:
                raise TimeoutError(error)
            raise RuntimeError(error)
        await asyncio.sleep(_IMAGE_JOB_POLL_INTERVAL)


async def _render_chat_image(
    user_id: str,
    prompt: str,
    model: str,
    session_id: str | None = None,
    *,
    mode: Literal["text-to-image", "image-to-image"] = "text-to-image",
    source_bytes: bytes | None = None,
    parent_id: str | None = None,
    source_metadata: list[dict] | None = None,
) -> tuple[ChatImageResponse, ChatAttachment]:
    generation_id = uuid.uuid4().hex
    if mode == "image-to-image":
        if source_bytes is None:
            raise ValueError("an image is required for editing")
        job_id = await asyncio.to_thread(
            image_models.start_edit_job,
            source_bytes,
            user_id,
            model,
            prompt,
            parent_id,
            session_id,
            source_metadata,
            generation_id,
        )
    else:
        job_id = await asyncio.to_thread(
            image_models.start_job,
            prompt,
            user_id,
            model,
            gen_id=generation_id,
            session_id=session_id,
            operation="chat_image",
            params_extra={"mode": "text-to-image"},
        )
    data = await _await_image_job(job_id, user_id)
    attachment = ChatAttachment(kind="image", generation_id=generation_id, prompt=prompt, model=model, mode=mode)
    response = ChatImageResponse(
        generation_id=generation_id,
        prompt=prompt,
        model=model,
        image_base64=base64.b64encode(data).decode("ascii"),
        mode=mode,
    )
    return response, attachment


async def _handle_direct_image_chat(
    req: ChatRequest,
    session: dict,
    settings: dict,
    history: list[dict],
    intent: Literal["image_generate", "image_edit"],
    sources: list[tuple[bytes, dict]],
    input_attachment: ChatInputAttachments | None,
) -> ChatResponse:
    """Handle an explicit or unambiguous image turn without asking Ollama to
    roleplay a tool call. The normal chat route still owns persistence and
    titles; only the provider selected for this turn changes."""
    chat_model = str(session.get("model") or settings["chat_model"])
    image_model = await _select_installed_image_model(req.image_model, require_edit=intent == "image_edit")
    image_response = None
    image_attachment = None
    image_error = None

    if image_model is None:
        image_error = (
            "No installed image model is available. Download one in Settings to create images."
            if intent == "image_generate"
            else "No installed SDXL image model is available for editing. Download one in Settings."
        )
        visible_reply = image_error
    else:
        try:
            source_bytes = sources[0][0] if sources else None
            if intent == "image_edit" and source_bytes is None:
                raise ValueError("an image is required for editing")
            image_response, image_attachment = await _render_chat_image(
                req.user_id,
                req.message.strip(),
                image_model,
                req.session_id,
                mode="image-to-image" if intent == "image_edit" else "text-to-image",
                source_bytes=source_bytes,
                parent_id=(sources[0][1].get("source_generation_id") if sources else None),
                source_metadata=[metadata for _, metadata in sources] or None,
            )
            visible_reply = "I created that image." if intent == "image_generate" else "I edited the image."
        except TimeoutError:
            image_error = "The local image render timed out."
            visible_reply = image_error
        except Exception as exc:
            print(f"[api/chat] direct image render failed: {exc}")
            image_error = "The local image model could not render that request."
            visible_reply = image_error

    is_first_turn = not history
    await chat_store.append_turn(
        req.session_id,
        "USER",
        req.message.strip(),
        input_attachment.model_dump() if input_attachment else None,
    )
    await chat_store.append_turn(
        req.session_id,
        "CHATBOT",
        visible_reply,
        image_attachment.model_dump() if image_attachment else None,
    )

    title = None
    if is_first_turn:
        title = await asyncio.to_thread(generate_title, req.message.strip(), visible_reply, chat_model)
        if title:
            await chat_store.update_session_metadata(req.session_id, req.user_id, title=title)

    return ChatResponse(
        reply=visible_reply,
        backend=f"local:image:{image_model or 'unavailable'}",
        model=chat_model,
        image=image_response,
        image_error=image_error,
        title=title,
        mode=intent,
    )


@app.get("/health")
async def health():
    return {"ok": True, "models": list(MODEL_CHOICES)}


@app.get("/image", response_model=ModelListResponse)
async def image_models_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    models = await asyncio.to_thread(models_download.list_models, "image")
    return ModelListResponse(models=[ModelInfo(**m) for m in models])


@app.get("/video", response_model=ModelListResponse)
async def video_models_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    models = await asyncio.to_thread(models_download.list_models, "video")
    return ModelListResponse(models=[ModelInfo(**m) for m in models])


@app.get("/models/chat", response_model=ChatModelListResponse)
async def chat_models_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    try:
        models = await asyncio.to_thread(models_download.list_chat_models)
    except models_download.OllamaUnavailableError as exc:
        raise _ollama_registry_error(exc) from exc
    default_model = await settings_store.get_chat_model()
    return ChatModelListResponse(
        models=[ModelInfo(**model) for model in models],
        default_model=default_model,
    )


@app.post("/models/download", response_model=ModelDownloadJobResponse)
async def models_download_start(req: ModelDownloadRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    kind = req.kind.strip()
    key = req.key.strip()
    if kind not in ("image", "video", "chat"):
        raise HTTPException(status_code=400, detail="unknown model kind")
    if not key:
        raise HTTPException(status_code=400, detail="empty model key")
    if kind == "image" and key not in MODEL_CHOICES:
        raise HTTPException(status_code=400, detail="unknown image model")
    if kind == "video" and key not in video_models.MODEL_CHOICES:
        raise HTTPException(status_code=400, detail="unknown video model")

    user_id = req.user_id.strip() or "local"
    job_id = await asyncio.to_thread(models_download.start_download_job, kind, key, user_id)
    return ModelDownloadJobResponse(job_id=job_id)


@app.get("/models/download/status/{job_id}", response_model=ModelDownloadStatusResponse)
async def models_download_status(
    job_id: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)

    job = models_download.get_job_status(job_id, user_id.strip() or "local")
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    return ModelDownloadStatusResponse(
        status=job["status"], progress=job.get("progress"), status_text=job.get("status_text"), error=job.get("error")
    )


@app.get("/models/chat-status", response_model=ChatModelStatusResponse)
async def chat_model_status(tag: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    tag = tag.strip()
    if not tag:
        raise HTTPException(status_code=400, detail="empty tag")
    try:
        installed = await asyncio.to_thread(models_download.is_chat_model_installed, tag)
    except models_download.OllamaUnavailableError as exc:
        raise _ollama_registry_error(exc) from exc
    return ChatModelStatusResponse(installed=installed)


@app.post("/chat/sessions", response_model=SessionCreateResponse)
async def create_chat_session(req: SessionCreateRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    try:
        workflow = workflows.normalize_workflow(req.workflow)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    default_model = await settings_store.get_chat_model()
    model = await _resolve_installed_chat_model(req.model) if req.model is not None else None
    if model is None and req.model is None:
        model = await _route_workflow_model(workflow, default_model)
    session_id = await chat_store.create_session(req.user_id, model, workflow)
    effective_model = model or default_model
    return SessionCreateResponse(session_id=session_id, model=effective_model, workflow=workflow)


@app.get("/chat/sessions", response_model=SessionListResponse)
async def list_chat_sessions(
    user_id: str,
    q: str | None = None,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    query = q.strip() if q else ""
    if len(query) > 120:
        raise HTTPException(status_code=400, detail="search query must be 120 characters or fewer")
    default_model = await settings_store.get_chat_model()
    sessions = await chat_store.list_sessions(user_id, default_model, query or None)
    return SessionListResponse(sessions=[SessionInfo(**s) for s in sessions])


@app.get("/chat/sessions/{session_id}/messages", response_model=MessagesResponse)
async def get_chat_session_messages(
    session_id: str, user_id: str, x_internal_secret: str | None = Header(default=None)
):
    _require_internal_secret(x_internal_secret)
    default_model = await settings_store.get_chat_model()
    session = await chat_store.get_session(session_id, user_id, default_model)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown session")
    messages = await chat_store.get_messages(session_id, user_id)
    if messages is None:
        raise HTTPException(status_code=404, detail="unknown session")
    return MessagesResponse(
        messages=[MessageInfo(**m) for m in messages],
        model=session["model"],
        workflow=session.get("workflow") or "general",
    )


@app.patch("/chat/sessions/{session_id}", response_model=SessionInfo)
async def update_chat_session(
    session_id: str,
    req: SessionUpdateRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    default_model = await settings_store.get_chat_model()
    session = await chat_store.get_session(session_id, req.user_id, default_model)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown session")

    if req.model is None and req.title is None and req.pinned is None and req.workflow is None:
        raise HTTPException(status_code=400, detail="at least one session field is required")

    workflow = None
    if req.workflow is not None:
        try:
            workflow = workflows.normalize_workflow(req.workflow)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    title = None
    if req.title is not None:
        title = req.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="title cannot be empty")
        if len(title) > 120:
            raise HTTPException(status_code=400, detail="title must be 120 characters or fewer")

    if req.model is not None:
        model_tag = req.model.strip()
        if not model_tag:
            raise HTTPException(status_code=400, detail="model cannot be empty")
        model = await _resolve_installed_chat_model(model_tag)
        if not await chat_store.update_session_model(session_id, req.user_id, model):
            raise HTTPException(status_code=404, detail="unknown session")

    # Workflow cards configure an already-created blank session in place. If
    # that session has no user turns and the caller did not explicitly choose
    # a model, apply the same installed-model routing used at session create
    # time. Once a conversation has started, changing its workflow must never
    # silently replace its pinned model.
    if workflow is not None and req.model is None:
        messages = await chat_store.get_messages(session_id, req.user_id)
        if messages == []:
            routed_model = await _route_workflow_model(workflow, default_model)
            if routed_model and routed_model != session.get("model"):
                if not await chat_store.update_session_model(session_id, req.user_id, routed_model):
                    raise HTTPException(status_code=404, detail="unknown session")

    if title is not None or req.pinned is not None or workflow is not None:
        updated = await chat_store.update_session_metadata(
            session_id,
            req.user_id,
            title=title,
            pinned=req.pinned,
            workflow=workflow,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="unknown session")

    updated_session = await chat_store.get_session(session_id, req.user_id, default_model)
    if updated_session is None:
        raise HTTPException(status_code=404, detail="unknown session")
    return SessionInfo(**updated_session)


@app.post("/chat/sessions/{session_id}/branch", response_model=SessionInfo)
async def branch_chat_session(
    session_id: str,
    req: SessionBranchRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    default_model = await settings_store.get_chat_model()
    source = await chat_store.get_session(session_id, req.user_id, default_model)
    if source is None:
        raise HTTPException(status_code=404, detail="unknown session")
    branch = await chat_store.branch_session(
        session_id,
        req.user_id,
        source.get("model"),
        req.message_index,
    )
    if branch is None:
        raise HTTPException(status_code=404, detail="unknown session")
    return SessionInfo(**branch)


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

    tagline = req.tagline.strip() or settings_store.DEFAULT_TAGLINE
    image_model = req.image_model.strip()
    if image_model and image_model not in image_models.MODEL_CHOICES:
        raise HTTPException(status_code=400, detail="unknown image model")
    video_model = req.video_model.strip()
    if video_model and video_model not in video_models.MODEL_CHOICES:
        raise HTTPException(status_code=400, detail="unknown video model")

    await settings_store.set_assistant_settings(name, system_prompt, tagline)
    await settings_store.set_hf_token(req.hf_token.strip())
    chat_model = req.chat_model.strip()
    if chat_model:
        await settings_store.set_chat_model(chat_model)

    await settings_store.set_generation_models(
        image_model=image_model or None,
        video_model=video_model or None,
    )

    settings = await settings_store.get_assistant_settings()
    return SettingsResponse(**settings)


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="empty message")

    session = await chat_store.get_session(req.session_id, req.user_id)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown session")

    history, settings = await asyncio.gather(
        chat_store.recent_turns(req.session_id),
        settings_store.get_assistant_settings(),
    )
    sources, input_attachment = await _prepare_chat_attachments(req.attachments, req.user_id)
    intent = route_image_intent(
        message,
        has_attachments=bool(sources),
        explicit_mode=req.image_mode,
    )
    if intent.route in ("image_generate", "image_edit"):
        return await _handle_direct_image_chat(
            req, session, settings, history, intent.route, sources, input_attachment
        )

    system_prompt, workflow_model = await _prepare_workflow_prompt(
        session, settings, message, history, req.context or ""
    )
    if req.allow_image_generation:
        system_prompt = add_image_tool_instructions(system_prompt)
    chat_model = workflow_model

    try:
        reply = (await asyncio.to_thread(_call_local, history, message, system_prompt, chat_model)).strip()
    except Exception as e:
        print(f"[api/chat] local llm failed: {e}")
        raise HTTPException(status_code=502, detail="chat backend is down, try again in a sec") from e

    if not reply:
        raise HTTPException(status_code=502, detail="chat backend is down, try again in a sec")

    visible_reply, image_prompt = extract_image_prompt(reply) if req.allow_image_generation else (reply, None)
    image_response = None
    image_attachment = None
    image_error = None
    if image_prompt:
        image_model = await _select_installed_image_model(req.image_model)
        if image_model is None:
            image_error = "No installed image model is available. Download one in Settings to render scenes."
        else:
            try:
                image_response, image_attachment = await _render_chat_image(
                    req.user_id, image_prompt, image_model, req.session_id
                )
            except TimeoutError:
                image_error = "The local image render timed out; the roleplay reply was saved without an image."
            except Exception as exc:
                print(f"[api/chat] local image render failed: {exc}")
                image_error = "The local image model could not render this scene; the roleplay reply was saved."

    visible_reply = visible_reply or "I rendered the moment."

    backend = f"local:{chat_model}"
    is_first_turn = not history
    await chat_store.append_turn(
        req.session_id,
        "USER",
        message,
        input_attachment.model_dump() if input_attachment else None,
    )
    await chat_store.append_turn(req.session_id, "CHATBOT", visible_reply, image_attachment.model_dump() if image_attachment else None)

    title = None
    if is_first_turn:
        title = await asyncio.to_thread(generate_title, message, visible_reply, chat_model)
        if title:
            await chat_store.update_session_metadata(req.session_id, req.user_id, title=title)

    return ChatResponse(
        reply=visible_reply,
        backend=backend,
        model=chat_model,
        image=image_response,
        image_error=image_error,
        title=title,
    )


@app.post("/chat/stream")
async def chat_stream(req: ChatRequest, x_internal_secret: str | None = Header(default=None)):
    """SSE variant of /chat — one `data: {"token": "..."}` line per chunk,
    closed by `data: {"done": true, "reply": "<full text>", "model": "<tag>"}` or, on failure,
    `data: {"error": "..."}`. Visual mode is additive: it buffers the model
    reply so the private image directive is never streamed to the client, then
    includes the rendered image on the final `done` event."""
    _require_internal_secret(x_internal_secret)

    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="empty message")

    session = await chat_store.get_session(req.session_id, req.user_id)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown session")

    history, settings = await asyncio.gather(
        chat_store.recent_turns(req.session_id),
        settings_store.get_assistant_settings(),
    )
    sources, input_attachment = await _prepare_chat_attachments(req.attachments, req.user_id)
    intent = route_image_intent(
        message,
        has_attachments=bool(sources),
        explicit_mode=req.image_mode,
    )
    if intent.route in ("image_generate", "image_edit"):
        async def direct_stream():
            try:
                result = await _handle_direct_image_chat(
                    req, session, settings, history, intent.route, sources, input_attachment
                )
                yield f"data: {json.dumps({'done': True, **result.model_dump()})}\n\n"
            except HTTPException as exc:
                yield f"data: {json.dumps({'error': str(exc.detail)})}\n\n"

        return StreamingResponse(direct_stream(), media_type="text/event-stream")

    system_prompt, workflow_model = await _prepare_workflow_prompt(
        session, settings, message, history, req.context or ""
    )
    if req.allow_image_generation:
        system_prompt = add_image_tool_instructions(system_prompt)
    chat_model = workflow_model

    async def event_stream():
        # stream_local blocks on network reads, so it runs in its own thread
        # and hands chunks back across a plain queue.Queue.
        chunks: queue.Queue = queue.Queue()
        DONE = object()

        def produce():
            try:
                for piece in stream_local(history, message, system_prompt, chat_model):
                    chunks.put(piece)
            except Exception as e:
                chunks.put(RuntimeError(str(e)))
            finally:
                chunks.put(DONE)

        threading.Thread(target=produce, daemon=True).start()

        parts = []
        while True:
            item = await asyncio.to_thread(chunks.get)
            if item is DONE:
                break
            if isinstance(item, Exception):
                print(f"[api/chat/stream] local llm failed: {item}")
                yield f"data: {json.dumps({'error': 'chat backend is down, try again in a sec'})}\n\n"
                return
            parts.append(item)
            if not req.allow_image_generation:
                yield f"data: {json.dumps({'token': item})}\n\n"

        reply, image_prompt = extract_image_prompt("".join(parts).strip()) if req.allow_image_generation else ("".join(parts).strip(), None)
        if not reply and not image_prompt:
            yield f"data: {json.dumps({'error': 'chat backend is down, try again in a sec'})}\n\n"
            return

        image_response = None
        image_attachment = None
        image_error = None
        if image_prompt:
            image_model = await _select_installed_image_model(req.image_model)
            if image_model is None:
                image_error = "No installed image model is available. Download one in Settings to render scenes."
            else:
                try:
                    image_response, image_attachment = await _render_chat_image(
                        req.user_id, image_prompt, image_model, req.session_id
                    )
                except TimeoutError:
                    image_error = "The local image render timed out; the roleplay reply was saved without an image."
                except Exception as exc:
                    print(f"[api/chat/stream] local image render failed: {exc}")
                    image_error = "The local image model could not render this scene; the roleplay reply was saved."

        reply = reply or "I rendered the moment."

        is_first_turn = not history
        await chat_store.append_turn(
            req.session_id,
            "USER",
            message,
            input_attachment.model_dump() if input_attachment else None,
        )
        await chat_store.append_turn(
            req.session_id,
            "CHATBOT",
            reply,
            image_attachment.model_dump() if image_attachment else None,
        )

        title = None
        if is_first_turn:
            title = await asyncio.to_thread(generate_title, message, reply, chat_model)
            if title:
                await chat_store.update_session_metadata(req.session_id, req.user_id, title=title)

        done_payload = {"done": True, "reply": reply, "model": chat_model}
        if image_response is not None:
            done_payload["image"] = image_response.model_dump()
        if image_error:
            done_payload["image_error"] = image_error
        if title:
            done_payload["title"] = title
        done_payload["mode"] = "chat"
        yield f"data: {json.dumps(done_payload)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/image", response_model=ImageJobResponse)
async def image(req: ImageRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    prompt = req.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="empty prompt")
    if req.model not in MODEL_CHOICES:
        raise HTTPException(status_code=400, detail=f"unknown model, choose one of {list(MODEL_CHOICES)}")

    job_id, warning = await asyncio.gather(
        asyncio.to_thread(image_models.start_job, prompt, req.user_id, req.model, req.width, req.height),
        _vram_warning("image", req.model),
    )
    return ImageJobResponse(job_id=job_id, warning=warning)


@app.get("/image/status/{job_id}", response_model=ImageStatusResponse)
async def image_status(
    job_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)

    job = image_models.get_job_status(job_id, user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    return ImageStatusResponse(
        status=job["status"], error=job.get("error"), status_text=job.get("status_text"), progress=job.get("progress")
    )


@app.get("/image/result/{job_id}")
async def image_result(
    job_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)

    job = image_models.get_job_status(job_id, user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail=f"job is {job['status']}, not ready yet")

    path = image_models.get_job_result_path(job_id, user_id)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="result file missing")
    return FileResponse(path, media_type="image/png", filename=f"jinx-image-{job_id}.png")


def _decode_source_image(source_image_base64: str | None) -> bytes | None:
    if not source_image_base64:
        return None
    try:
        return base64.b64decode(source_image_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="invalid source_image_base64") from None


@app.post("/jobs/{job_id}/cancel", response_model=JobCancelResponse)
async def cancel_job(job_id: str, user_id: str, x_internal_secret: str | None = Header(default=None)):
    """Kind-agnostic — works for any row in the `jobs` table (video,
    model_download, and any future job kind), since cancellation is
    cooperative at the job_runner/db layer, not per-kind. `ok=False` means
    the job exists but already reached a terminal status before this request
    landed — a no-op, not an error."""
    _require_internal_secret(x_internal_secret)

    status = await asyncio.to_thread(db.request_job_cancel, job_id, user_id)
    if status is None:
        raise HTTPException(status_code=404, detail="unknown job")
    return JobCancelResponse(ok=status in job_states.ACTIVE_STATUSES)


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

    start_image_bytes = _decode_source_image(req.source_image_base64)

    job_id, warning = await asyncio.gather(
        asyncio.to_thread(video_models.start_job, prompt, req.user_id, req.model, start_image_bytes),
        _vram_warning("video", req.model),
    )
    return VideoJobResponse(job_id=job_id, warning=warning)


@app.post("/video/chain", response_model=VideoJobResponse)
async def video_chain(req: VideoChainRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    prompt = req.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="empty prompt")

    num_clips = max(2, min(6, req.num_clips))
    start_image_bytes = _decode_source_image(req.source_image_base64)

    t2v_key, i2v_key = video_models.resolve_chain_models(
        req.model, lambda key: models_download.is_installed("video", key)
    )
    if i2v_key is None or not models_download.is_installed("video", i2v_key):
        raise HTTPException(
            status_code=400,
            detail="joining clips needs the Wan 2.2 image-to-video model installed — download it in Settings first",
        )
    if start_image_bytes is None and (t2v_key is None or not models_download.is_installed("video", t2v_key)):
        raise HTTPException(
            status_code=400,
            detail="the first clip needs the Wan 2.2 text-to-video model installed (or start from an existing image)",
        )

    job_id, warning = await asyncio.gather(
        asyncio.to_thread(
            video_models.start_chain_job, prompt, req.user_id, num_clips, start_image_bytes, t2v_key, i2v_key
        ),
        _vram_warning("video", i2v_key),
    )
    return VideoJobResponse(job_id=job_id, warning=warning)


@app.get("/video/status/{job_id}", response_model=VideoStatusResponse)
async def video_status(
    job_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)

    job = video_models.get_job_status(job_id, user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    return VideoStatusResponse(
        status=job["status"], error=job.get("error"), status_text=job.get("status_text"), progress=job.get("progress")
    )


@app.get("/video/result/{job_id}")
async def video_result(
    job_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)

    job = video_models.get_job_status(job_id, user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail=f"job is {job['status']}, not ready yet")

    path = video_models.get_job_result_path(job_id, user_id)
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
    if generation["kind"] == "image" and generation.get("params_json"):
        try:
            params = json.loads(generation["params_json"])
        except (TypeError, json.JSONDecodeError):
            params = {}
        source_file = params.get("source_file")
        if isinstance(source_file, str) and source_file.startswith("inputs/"):
            source_path = (image_models.IMAGE_DIR / source_file).resolve()
            inputs_root = (image_models.IMAGE_DIR / "inputs").resolve()
            if source_path.parent == inputs_root:
                source_path.unlink(missing_ok=True)
    return {"ok": True}


# --- mobile device pairing ----------------------------------------------------
# All of these still sit behind _require_internal_secret like every other route
# here — the web↔api contract is unchanged. The new trust boundary this adds is
# entirely between the phone and the Next.js server (see src/app/api/pairing/*),
# which is what actually issues/validates the X-Device-Token a phone presents.


@app.post("/pairing/start", response_model=PairingStartResponse)
async def pairing_start(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    code = secrets.token_hex(3).upper()
    expires_at = await asyncio.to_thread(db.create_pairing_code, code, PAIRING_CODE_TTL_SECONDS)
    return PairingStartResponse(code=code, expires_at=expires_at)


@app.post("/pairing/complete", response_model=PairingCompleteResponse)
async def pairing_complete(req: PairingCompleteRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    code = req.code.strip().upper()
    device_name = req.device_name.strip() or "unnamed device"
    if not code:
        raise HTTPException(status_code=400, detail="empty pairing code")

    ok = await asyncio.to_thread(db.consume_pairing_code, code)
    if not ok:
        raise HTTPException(status_code=400, detail="pairing code is invalid, used, or expired")

    token = secrets.token_hex(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    device_id = uuid.uuid4().hex
    await asyncio.to_thread(db.create_device, device_id, device_name, token_hash)

    # The raw token is returned exactly once, right here — only its hash is
    # ever stored, so this response is the one and only place it's recoverable.
    return PairingCompleteResponse(device_id=device_id, token=token)


@app.post("/devices/validate", response_model=DeviceValidateResponse)
async def devices_validate(req: DeviceValidateRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    token = req.token.strip()
    if not token:
        return DeviceValidateResponse(valid=False)

    token_hash = hashlib.sha256(token.encode()).hexdigest()
    device = await asyncio.to_thread(db.get_device_by_token_hash, token_hash)
    if device is None:
        return DeviceValidateResponse(valid=False)

    await asyncio.to_thread(db.touch_device, device["id"])
    return DeviceValidateResponse(valid=True, device_id=device["id"])


@app.get("/devices", response_model=DeviceListResponse)
async def devices_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    devices = await asyncio.to_thread(db.list_devices)
    return DeviceListResponse(devices=[DeviceInfo(**d) for d in devices])


@app.delete("/devices/{device_id}")
async def devices_revoke(device_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    ok = await asyncio.to_thread(db.revoke_device, device_id)
    if not ok:
        raise HTTPException(status_code=404, detail="unknown device")
    return {"ok": True}


# --- system health (read-only) ------------------------------------------------


@app.get("/system/health", response_model=SystemHealthResponse)
async def system_health_route(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    snapshot = await asyncio.to_thread(system_health.get_health_snapshot)
    return SystemHealthResponse(
        gpu=[GpuInfo(**g) for g in snapshot["gpu"]], containers=[ContainerInfo(**c) for c in snapshot["containers"]]
    )


def _free_vram_gb(gpu_stats: list[dict]) -> float | None:
    if not gpu_stats:
        return None
    return min(g["vram_total_mb"] - g["vram_used_mb"] for g in gpu_stats) / 1024


async def _vram_warning(kind: str, model_key: str) -> str | None:
    """Advisory only — never blocks job submission. `size_gb` is disk size,
    not a measured runtime VRAM footprint, and ComfyUI does its own
    paging/offload, so this is a rough first-pass proxy (see
    ORCHESTRATION_PLAN.md §8), not a real admission check."""
    models = await asyncio.to_thread(models_download.list_models, kind)
    profile = next((m for m in models if m["key"] == model_key), None)
    required_gb = profile.get("size_gb") if profile else None
    if not required_gb:
        return None
    snapshot = await asyncio.to_thread(system_health.get_health_snapshot)
    free_gb = _free_vram_gb(snapshot["gpu"])
    if free_gb is None or required_gb <= free_gb:
        return None
    return (
        f"This model's weights are ~{required_gb:.1f}GB but only about {free_gb:.1f}GB VRAM "
        "looks free right now — it may run slowly or fail to load."
    )


# --- cross-modal operations (upscale, image-to-video) ------------------------


@app.post("/operations/{name}", response_model=OperationResponse)
async def start_operation(name: str, req: OperationRequest, x_internal_secret: str | None = Header(default=None)):
    """Kind-agnostic dispatch through api/operations.py's fixed table — see
    that module's docstring for why this isn't a generic graph engine."""
    _require_internal_secret(x_internal_secret)

    params = {}
    if req.prompt:
        params["prompt"] = req.prompt
    if req.model:
        params["model"] = req.model

    try:
        job_id = await asyncio.to_thread(operations.start_operation, name, req.user_id, req.input_artifact_id, params)
    except operations.OperationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return OperationResponse(job_id=job_id)
