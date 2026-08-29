"""jinx-local's FastAPI backend — fully local, no cloud calls anywhere.

Chat only ever calls local Ollama (api/llm.py); image/video generation
renders through local ComfyUI (api/image_models.py, api/video_models.py),
after every prompt is unconditionally rewritten by the same local Ollama
server (api/prompt_enhancer.py) — no toggle to skip it. Standalone package,
no dependency on any sibling repo.

Run from the jinx-local repo root:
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
from typing import Annotated, Literal

from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from api import (
    artifacts,
    backup,
    character_avatars,
    character_memory,
    character_runtime,
    character_store,
    chat_store,
    code_assistant,
    db,
    desktop_handshake,
    diagnostics,
    git_service,
    image_loras,
    image_models,
    job_runner,
    job_states,
    language_services,
    model_assets,
    model_catalog,
    models_download,
    operations,
    project_tasks,
    settings_store,
    storage,
    system_health,
    terminal_sessions,
    video_models,
    visual_reference,
    workflows,
    workspace_fs,
    workspace_index,
    workspaces,
)
from api.chat_visuals import (
    IMAGE_TOOL_INSTRUCTIONS,
    add_image_tool_instructions,
    extract_image_prompt,
    scene_generation_prompt,
)
from api.config import CHARACTER_HISTORY_SENT_TO_MODEL
from api.image_intent import route_image_intent
from api.image_models import MODEL_CHOICES
from api.llm import (
    ToolRouterUnavailableError,
    _call_local,
    call_local_with_internet_tools,
    collect_internet_evidence,
    generate_title,
    needs_external_tools,
    stream_local,
)
from api.providers import comfyui
from api.video_intent import route_video_intent

PAIRING_CODE_TTL_SECONDS = 300

INTERNAL_SECRET = os.getenv("API_SHARED_SECRET", "")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("WEB_ORIGIN", "http://localhost:3000").split(",") if o.strip()]

app = FastAPI(title="jinx-local API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["*"],
)


def _require_internal_secret(secret: str | None):
    """The browser never calls this API directly — only the jinx-local Next.js
    server does, after checking a local session. This shared secret is what
    proves a request actually came from that server and not directly from
    the internet."""
    if not INTERNAL_SECRET or secret != INTERNAL_SECRET:
        raise HTTPException(status_code=401, detail="missing or invalid internal secret")


def _history_limit_for(session: dict) -> int | None:
    """Character roleplay needs more raw continuity than plain chat — see
    api.config.CHARACTER_HISTORY_SENT_TO_MODEL. None keeps chat_store's
    default (HISTORY_SENT_TO_MODEL) for non-character sessions."""
    return CHARACTER_HISTORY_SENT_TO_MODEL if session.get("character_id") else None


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
    video_model: str | None = None
    image_mode: Literal["auto", "chat", "image_generate", "image_edit", "video_generate"] = "auto"
    attachments: list[ChatImageInput] = Field(default_factory=list)


class ChatSceneRequest(BaseModel):
    user_id: str
    session_id: str
    image_model: str | None = None


class ChatAttachment(BaseModel):
    kind: str
    generation_id: str
    prompt: str
    model: str
    mode: str = "text-to-image"
    # Generation method — becomes the reference's "method" provenance field
    # if this image later becomes the chat's latest visual reference, and is
    # how a branch (see db.branch_session) reconstructs that provenance from
    # copied messages alone. One of "chat_scene" (Generate scene button),
    # "chat_visual" (roleplay/chat visuals auto-directive), or
    # "chat_direct_generate"/"chat_direct_edit" (explicit in-chat request).
    source: str = "chat_visual"
    reference_status: str | None = None
    reference_message: str | None = None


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
    reference_status: str | None = None
    reference_message: str | None = None


class ChatVideoResponse(BaseModel):
    generation_id: str
    prompt: str
    model: str


class ChatResponse(BaseModel):
    reply: str
    backend: str
    model: str
    image: ChatImageResponse | None = None
    video: ChatVideoResponse | None = None
    image_error: str | None = None
    video_error: str | None = None
    title: str | None = None
    mode: Literal["chat", "image_generate", "image_edit", "video_generate"] = "chat"
    character_id: str | None = None
    character_name: str | None = None
    memory_changed: bool = False


class LoraSelectionInput(BaseModel):
    id: str
    strength: float | None = None
    region: str = "global"


class ImageRequest(BaseModel):
    prompt: str
    user_id: str
    model: str = "juggernaut"
    width: int | None = None
    height: int | None = None
    enhance: bool = True
    negative_prompt: str | None = None
    loras: list[LoraSelectionInput] = Field(default_factory=list, max_length=4)



class ImageLoraInfo(BaseModel):
    id: str
    label: str
    family: str
    trigger_words: list[str] = Field(default_factory=list)
    default_strength: float = 1.0
    installed: bool = False
    compatible_model_keys: list[str] = Field(default_factory=list)
    created_at: str
    updated_at: str


class ImageLoraListResponse(BaseModel):
    loras: list[ImageLoraInfo]
    max_stack_size: int = image_loras.MAX_STACK_SIZE


class ImageLoraUpdateRequest(BaseModel):
    label: str
    family: str
    trigger_words: list[str] = Field(default_factory=list)
    default_strength: float = 1.0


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
    lora_family: str | None = None
    installed: bool = False
    size_gb: float | None = None
    license: str | None = None
    license_note: str | None = None
    source_url: str | None = None
    downloadable: bool = False
    capabilities: list[str] = []
    negative_prompt_supported: bool = False
    default_negative_prompt: str | None = None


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


class ModelCatalogDownloadRequest(BaseModel):
    key: str


class ModelCatalogAcceptanceRequest(BaseModel):
    accepted: bool


class ModelDownloadStatusResponse(BaseModel):
    status: str
    progress: float | None = None
    bytes_done: int = 0
    bytes_total: int | None = None
    speed_bps: float | None = None
    eta_seconds: float | None = None
    status_text: str | None = None
    error: str | None = None


class ModelAssetFileResponse(BaseModel):
    relative_path: str
    sha256: str
    size_bytes: int


class ModelAssetInfo(BaseModel):
    id: str
    kind: Literal["chat", "image", "video", "lora"]
    key: str
    label: str
    version: str | None = None
    source_url: str | None = None
    source_revision: str | None = None
    license_identifier: str | None = None
    license_url: str | None = None
    attribution: str | None = None
    ownership: Literal["managed", "connected"]
    root_path: str
    files: list[ModelAssetFileResponse] = Field(default_factory=list)
    content_identity: dict[str, object] = Field(default_factory=dict)
    capabilities: list[str] = Field(default_factory=list)
    hardware: dict[str, object] = Field(default_factory=dict)
    metadata_status: Literal["supported", "imported", "unavailable", "missing"] = "imported"
    lora_family: str | None = None
    base_model_key: str | None = None
    trigger_words: list[str] = Field(default_factory=list)
    default_strength: float | None = None
    verified: bool = False
    missing_files: list[str] = Field(default_factory=list)
    mismatched_files: list[str] = Field(default_factory=list)
    size_bytes: int = 0
    verified_bytes: int = 0


class ModelAssetListResponse(BaseModel):
    assets: list[ModelAssetInfo]


class ModelAssetImportRequest(BaseModel):
    path: str
    kind: Literal["image", "video", "lora"]
    user_id: str = "local"


class ModelAssetImportResponse(BaseModel):
    root_path: str
    kind: Literal["image", "video", "lora"]
    files_scanned: int
    skipped_paths: list[str] = Field(default_factory=list)
    assets: list[ModelAssetInfo] = Field(default_factory=list)
    duplicates: list[dict[str, object]] = Field(default_factory=list)


class ModelAssetRemovalRequest(BaseModel):
    confirm: bool = False
    delete_files: bool = False


class ModelAssetRemovalPreviewResponse(BaseModel):
    asset: ModelAssetInfo
    references: list[dict[str, str]] = Field(default_factory=list)
    can_remove: bool
    can_delete_files: bool
    file_removal_note: str


class ModelAssetMoveRequest(BaseModel):
    target_root: str


class ModelAssetMoveJobResponse(BaseModel):
    job_id: str


class ModelAssetMoveState(BaseModel):
    status: str
    move_id: str | None = None
    job_id: str | None = None
    asset_id: str | None = None
    source_root: str | None = None
    target_root: str | None = None
    phase: str | None = None
    files_done: int = 0
    files_total: int = 0


class ModelAssetMoveStatusResponse(BaseModel):
    status: str
    progress: float | None = None
    bytes_done: int = 0
    bytes_total: int | None = None
    status_text: str | None = None
    error: str | None = None
    move: ModelAssetMoveState


class DownloadQueueJobResponse(BaseModel):
    id: str
    kind: str
    model: str | None = None
    display_name: str
    source: str | None = None
    license: str | None = None
    status: Literal["queued", "running", "paused", "done", "error", "cancelled", "interrupted"]
    progress: float | None = None
    bytes_done: int = 0
    bytes_total: int | None = None
    speed_bps: float | None = None
    eta_seconds: float | None = None
    status_text: str | None = None
    error: str | None = None
    resumable: bool = False
    can_pause: bool = False
    can_resume: bool = False
    can_cancel: bool = False
    can_retry: bool = False
    can_remove: bool = False
    created_at: str
    updated_at: str


class DownloadQueueResponse(BaseModel):
    jobs: list[DownloadQueueJobResponse]
    active_job_count: int = 0
    active_transfer_count: int = 0


class JobActionResponse(BaseModel):
    ok: bool
    status: str


class ChatModelStatusResponse(BaseModel):
    installed: bool


class VideoRequest(BaseModel):
    prompt: str
    user_id: str
    model: str = video_models.DEFAULT_MODEL
    source_image_base64: str | None = None
    enhance: bool = True
    negative_prompt: str | None = None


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
    enhance: bool = True
    negative_prompt: str | None = None



class SessionCreateRequest(BaseModel):
    user_id: str
    model: str | None = None
    workflow: str | None = "general"
    internet_enabled: bool | None = None
    character_id: str | None = None


class SessionCreateResponse(BaseModel):
    session_id: str
    model: str
    workflow: str = "general"
    internet_enabled: bool | None = None
    character_id: str | None = None
    character_name: str | None = None
    character_locked: bool = False
    temperature: float = 0.9
    max_output_tokens: int = -1


class SessionInfo(BaseModel):
    id: str
    title: str
    updated_at: str
    model: str
    workflow: str = "general"
    pinned: bool = False
    snippet: str | None = None
    internet_enabled: bool | None = None
    character_id: str | None = None
    character_name: str | None = None
    character_locked: bool = False
    temperature: float = 0.9
    max_output_tokens: int = -1


class SessionUpdateRequest(BaseModel):
    user_id: str
    model: str | None = None
    title: str | None = None
    pinned: bool | None = None
    workflow: str | None = None
    internet_enabled: bool | None = None
    update_internet: bool = False
    character_id: str | None = None
    update_character: bool = False
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = None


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
    internet_enabled: bool | None = None
    character_id: str | None = None
    character_name: str | None = None
    character_locked: bool = False
    temperature: float = 0.9
    max_output_tokens: int = -1


class McpServerConfig(BaseModel):
    name: str
    url: str
    enabled: bool = True
    credential_ref: str | None = None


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


class LibraryPathRequest(BaseModel):
    path: str = Field(min_length=1, max_length=storage.MAX_PATH_LENGTH)


class LibraryMoveRequest(BaseModel):
    target_root: str = Field(min_length=1, max_length=storage.MAX_PATH_LENGTH)


class LibraryMoveJobResponse(BaseModel):
    job_id: str


class LibraryMoveStatusResponse(BaseModel):
    status: str
    progress: float | None = None
    status_text: str | None = None
    error: str | None = None
    move: dict = Field(default_factory=dict)


class SettingsResponse(BaseModel):
    name: str
    tagline: str
    system_prompt: str
    hf_token: str
    chat_model: str
    image_model: str
    video_model: str
    internet_enabled: bool = False
    mcp_servers: list[McpServerConfig] = Field(default_factory=list)
    tool_router_model: str = settings_store.DEFAULT_TOOL_ROUTER_MODEL
    default_character_id: str | None = None


class SettingsUpdateRequest(BaseModel):
    name: str
    tagline: str = ""
    system_prompt: str
    # Optional so the desktop loopback client can omit the secret entirely.
    # Self-hosted requests keep the legacy empty-string behavior below.
    hf_token: str | None = None
    chat_model: str = ""
    image_model: str = ""
    video_model: str = ""
    internet_enabled: bool = False
    mcp_servers: list[McpServerConfig] = Field(default_factory=list)
    tool_router_model: str = settings_store.DEFAULT_TOOL_ROUTER_MODEL


class CharacterCreateRequest(BaseModel):
    user_id: str
    name: str
    role: str
    goal: str
    backstory: str = ""
    style_instructions: str = ""
    model_override: str | None = None
    allow_web_search: bool = False
    allow_web_fetch: bool = False
    allowed_mcp_urls: list[str] = Field(default_factory=list)
    lora_defaults: dict[str, list[LoraSelectionInput]] = Field(default_factory=dict)


class CharacterUpdateRequest(BaseModel):
    user_id: str
    name: str | None = None
    role: str | None = None
    goal: str | None = None
    backstory: str | None = None
    style_instructions: str | None = None
    model_override: str | None = None
    update_model_override: bool = False
    allow_web_search: bool | None = None
    allow_web_fetch: bool | None = None
    allowed_mcp_urls: list[str] | None = None
    lora_defaults: dict[str, list[LoraSelectionInput]] | None = None


class CharacterInfo(BaseModel):
    id: str
    user_id: str
    name: str
    role: str
    goal: str
    backstory: str
    style_instructions: str
    model_override: str | None = None
    allow_web_search: bool = False
    allow_web_fetch: bool = False
    allowed_mcp_urls: list[str] = Field(default_factory=list)
    lora_defaults: dict[str, list[LoraSelectionInput]] = Field(default_factory=dict)
    import_source: str | None = None
    avatar_updated_at: str | None = None
    archived_at: str | None = None
    created_at: str
    updated_at: str


class CharacterListResponse(BaseModel):
    characters: list[CharacterInfo]
    default_character_id: str | None = None


class CharacterArchiveRequest(BaseModel):
    user_id: str


class CharacterDefaultRequest(BaseModel):
    user_id: str
    character_id: str | None = None


class CharacterDefaultResponse(BaseModel):
    character_id: str | None = None


class CharacterNoteRequest(BaseModel):
    user_id: str
    type: Literal["memory", "lore"]
    title: str = ""
    keywords: str = ""
    content: str


class CharacterNoteUpdateRequest(BaseModel):
    user_id: str
    title: str = ""
    keywords: str = ""
    content: str


class CharacterNoteInfo(BaseModel):
    id: str
    character_id: str
    type: Literal["memory", "lore"]
    title: str
    keywords: str
    content: str
    normalized_hash: str
    source_session_id: str | None = None
    auto_generated: bool = False
    created_at: str
    updated_at: str


class CharacterNotesResponse(BaseModel):
    notes: list[CharacterNoteInfo]


class BrowserContextLore(BaseModel):
    id: str = ""
    title: str = ""
    keywords: str = ""
    content: str = ""


class CharacterImportRequest(BaseModel):
    user_id: str
    assistant_name: str = "Jinx"
    persona: str = ""
    memories: list[str] = Field(default_factory=list)
    lore: list[BrowserContextLore] = Field(default_factory=list)
    active_session_id: str | None = None


class CharacterImportResponse(BaseModel):
    character: CharacterInfo
    created: bool
    attached: bool


class WorkspaceConfigResponse(BaseModel):
    configured: bool
    root_name: str
    error: str | None = None
    max_file_bytes: int


class WorkspaceInfo(BaseModel):
    id: str
    relative_path: str
    name: str
    created_at: str
    last_opened_at: str
    active: bool = False


class WorkspaceListResponse(BaseModel):
    workspaces: list[WorkspaceInfo]


class WorkspaceOpenRequest(BaseModel):
    user_id: str = "local"
    relative_path: str = ""


class WorkspaceEntry(BaseModel):
    name: str
    path: str
    kind: Literal["file", "directory", "other"]
    size: int | None = None
    modified_at: float
    language: str | None = None


class WorkspaceTreeResponse(BaseModel):
    path: str
    entries: list[WorkspaceEntry]
    truncated: bool = False


class WorkspaceFileResponse(BaseModel):
    path: str
    name: str
    language: str
    content: str
    size: int
    sha256: str
    modified_at: float


class WorkspaceFileWriteRequest(BaseModel):
    user_id: str = "local"
    path: str
    content: str
    expected_sha256: str | None = None


class WorkspaceEntryCreateRequest(BaseModel):
    user_id: str = "local"
    parent_path: str = ""
    name: str
    kind: Literal["file", "directory"]


class WorkspaceEntryRenameRequest(BaseModel):
    user_id: str = "local"
    path: str
    name: str


class WorkspaceEntryMutationRequest(BaseModel):
    user_id: str = "local"
    operation: Literal["create", "rename", "delete"]
    path: str = ""
    parent_path: str = ""
    name: str = ""
    kind: Literal["file", "directory"] | None = None


class WorkspaceSearchResponse(BaseModel):
    results: list[dict]


class WorkspaceIndexMeta(BaseModel):
    workspace_id: str
    status: Literal["idle", "queued", "running", "ready", "error"]
    scanned_files: int
    indexed_files: int
    symbol_count: int
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None


class WorkspaceIndexSearchResponse(BaseModel):
    status: WorkspaceIndexMeta
    results: list[dict]


class WorkspaceGitResponse(BaseModel):
    available: bool
    branch: str | None = None
    tracking: str | None = None
    ahead: int = 0
    behind: int = 0
    clean: bool = True
    changes: list[dict] = Field(default_factory=list)
    diff: str = ""
    commits: list[dict] = Field(default_factory=list)


class WorkspaceTasksResponse(BaseModel):
    tasks: list[dict]


class WorkspaceLanguageRequest(BaseModel):
    user_id: str = "local"
    operation: Literal["diagnostics", "completion"] = "diagnostics"
    path: str = Field(min_length=1, max_length=400)
    language: str = Field(min_length=1, max_length=80)
    line: int = 1
    column: int = 1


class WorkspaceLanguageResponse(BaseModel):
    available: bool
    language: str
    diagnostics: list[dict] = Field(default_factory=list)
    items: list[dict] = Field(default_factory=list)


class CodeAssistRequest(BaseModel):
    user_id: str = "local"
    action: Literal["ask", "explain", "fix", "refactor", "tests", "document", "plan"] = "ask"
    prompt: str
    active_file: str | None = None
    selected_text: str | None = None
    referenced_files: list[str] = Field(default_factory=list)
    terminal_context: str | None = None
    context_query: str | None = None
    include_project_context: bool = False


class CodeAssistEdit(BaseModel):
    path: str
    original_sha256: str
    proposed_content: str
    diff: str
    rationale: str


class CodeAssistResponse(BaseModel):
    answer: str
    action: str
    model: str
    files_considered: list[str]
    retrieved_files: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    commands: list[dict] = Field(default_factory=list)
    edits: list[CodeAssistEdit]


class CodeApplyEditRequest(BaseModel):
    user_id: str = "local"
    path: str
    content: str
    expected_sha256: str


class CodeInlineFile(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    content: str = Field(max_length=512 * 1024)


class CodeInlineAssistRequest(BaseModel):
    user_id: str = "local"
    action: Literal["ask", "explain", "fix", "refactor", "tests", "document", "plan"] = "ask"
    prompt: str = Field(min_length=1, max_length=4_000)
    files: list[CodeInlineFile] = Field(default_factory=list, max_length=9)
    active_file: str | None = None
    selected_text: str | None = None
    terminal_context: str | None = None


class TerminalStartResponse(BaseModel):
    terminal_id: str
    token: str
    expires_in: int
    websocket_path: str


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
    # Only model transfers carry an explicit resumable contract. Generation
    # and filesystem jobs remain interrupted for an explicit user-directed
    # retry/repair path after a backend restart.
    await asyncio.to_thread(job_runner.recover_resumable_jobs)
    if storage.desktop_mode():
        try:
            validation = await asyncio.to_thread(storage.initialize)
            if validation is not None and not validation.valid:
                print(f"[api/storage] Jinx Library is not ready: {validation.detail}")
        except storage.StorageError as exc:
            # Keep the shell available for onboarding/repair. Generation
            # entry points fail closed until the user selects a valid Library.
            print(f"[api/storage] Jinx Library is not ready: {exc}")
    await settings_store.ensure_defaults()
    try:
        await asyncio.to_thread(workspace_fs.ensure_root)
    except workspace_fs.WorkspaceError as exc:
        # A missing Docker bind mount should make the Code screen actionable,
        # not prevent chat/image/video from starting.
        print(f"[api/workspaces] unavailable: {exc}")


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


def _response_length_instruction(max_output_tokens: int) -> str:
    """Turn a hard generation cap into an earlier, natural writing target."""
    targets = {
        320: "about 120 words or fewer",
        800: "about 450 words or fewer",
        1600: "about 900 words or fewer",
    }
    target = targets.get(max_output_tokens)
    if target is None:
        return ""
    return (
        "Response-length requirement: Write a complete, polished answer of "
        f"{target}. Conclude naturally before the output limit. Never end mid-sentence, "
        "mid-list, or inside a code block. If everything cannot fit, give the most useful "
        "complete portion and briefly state what remains instead of beginning material that "
        "would be cut off."
    )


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
    length_instruction = _response_length_instruction(
        int(session.get("max_output_tokens", -1))
    )
    if length_instruction:
        base_prompt = f"{base_prompt}\n\n{length_instruction}"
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


def _internet_enabled_for_session(session: dict, settings: dict) -> bool:
    override = session.get("internet_enabled")
    return bool(settings.get("internet_enabled", False)) if override is None else bool(override)


async def _character_turn_inputs(
    *,
    session: dict,
    user_id: str,
    settings: dict,
    history: list[dict],
    message: str,
    on_status=None,
) -> dict:
    character_id = session.get("character_id")
    if not character_id:
        raise HTTPException(status_code=400, detail="this chat has no character")
    character = await character_store.get_character(str(character_id), user_id)
    if character is None:
        raise HTTPException(status_code=409, detail="the assigned character is no longer available")

    model = str(session.get("model") or settings["chat_model"])
    model_warning = None
    if character.get("model_override"):
        try:
            resolved = await asyncio.to_thread(
                models_download.resolve_installed_chat_model,
                str(character["model_override"]),
            )
        except models_download.OllamaUnavailableError:
            resolved = None
        if resolved:
            model = resolved
        else:
            model_warning = (
                f"Character model {character['model_override']} is unavailable; using {model}."
            )

    character_context = await character_store.compile_character_context(character, message)
    internet_enabled = _internet_enabled_for_session(session, settings)
    external_required = needs_external_tools(message, settings.get("mcp_servers", []))
    evidence = None
    evidence_used = False
    tool_warnings: list[str] = []
    if internet_enabled:
        packet = await collect_internet_evidence(
            history,
            message,
            model,
            settings.get("mcp_servers", []),
            settings.get("tool_router_model", settings_store.DEFAULT_TOOL_ROUTER_MODEL),
            allow_web_search=character["allow_web_search"],
            allow_web_fetch=character["allow_web_fetch"],
            allowed_mcp_urls=set(character["allowed_mcp_urls"]),
            on_status=on_status,
        )
        evidence = packet.text
        evidence_used = packet.tool_used
        tool_warnings = packet.warnings

    workflow = workflows.normalize_workflow(session.get("workflow"))
    return {
        "character": character,
        "model": model,
        "model_warning": model_warning,
        "character_context": character_context,
        "scene_summary": session.get("scene_summary"),
        "application_guidance": settings_store.render_system_prompt(
            settings["name"], settings["system_prompt"]
        ),
        "workflow_instruction": workflows.WORKFLOWS[workflow].instruction,
        "evidence": evidence,
        "evidence_used": evidence_used,
        "external_facts_unverified": external_required and not evidence_used,
        "tool_warnings": tool_warnings,
    }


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


async def _select_installed_video_model(candidate: str | None) -> str | None:
    """Return an installed text-to-video model for a direct chat request."""

    requested = (candidate or "").strip()
    try:
        models = await asyncio.to_thread(models_download.list_models, "video")
    except Exception as exc:
        print(f"[api/chat] video model registry unavailable: {exc}")
        return None
    installed = [model["key"] for model in models if model.get("installed")]

    def supports_text_to_video(key: str) -> bool:
        return "text_to_video" in video_models.MODEL_CHOICES.get(key, {}).get("capabilities", [])

    if requested:
        return requested if requested in installed and supports_text_to_video(requested) else None
    return next((key for key in installed if supports_text_to_video(key)), None)


async def _await_video_job(job_id: str, user_id: str) -> dict:
    """Wait for a direct chat video and return its archived generation row."""

    for _ in range(3600):
        job = await asyncio.to_thread(video_models.get_job_status, job_id, user_id)
        if job is None:
            raise RuntimeError("video job disappeared")
        if job["status"] == "done":
            generation = await asyncio.to_thread(db.get_generation_by_job, job_id, user_id)
            if generation is None:
                raise RuntimeError("video finished without an archive entry")
            return generation
        if job["status"] in job_states.TERMINAL_STATUSES:
            raise RuntimeError(job.get("error") or f"video generation {job['status']}")
        await asyncio.sleep(0.5)
    raise TimeoutError("video generation timed out")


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
    ARCHITECTURE.md, "Generation and operations")."""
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
    prompt_kind: str = "image",
    operation: str = "chat_visual",
    use_visual_reference: bool = False,
    character: dict | None = None,
    character_id: str | None = None,
) -> tuple[ChatImageResponse, ChatAttachment]:
    """`prompt_kind="image_scene"` marks `prompt` as an already-authored,
    context-accurate roleplay scene description (the model's own
    <image_prompt> directive, or the deterministic quick-scene brief) rather
    than a short idea to elaborate — see prompt_enhancer.py's "image_scene"
    system prompt for why that distinction matters. Only relevant to the
    text-to-image path; a direct user edit request always elaborates.

    `use_visual_reference=True` (the scene-authoring call sites — the
    roleplay/chat visuals directive and the quick-scene button) resolves the
    chat's saved visual reference — the character portrait, or its own latest
    generated image, whichever is more recent, see api/visual_reference.py —
    and generates through the local image-to-image workflow when a usable
    one exists, falling back to plain text-to-image otherwise. `character`
    (the full record, needed to read its portrait) is required for this mode
    to actually use a portrait, but resolution still degrades safely without
    it. Every mode updates the chat's stored reference to this image on
    success, regardless of `use_visual_reference` — a direct request or edit
    still becomes the new reference — but never on failure, which leaves
    whatever reference already existed untouched. `character_id` overrides
    the character recorded in that provenance update when the caller has an
    id but not (or doesn't need) the full character record."""
    generation_id = uuid.uuid4().hex
    reference_status: str | None = None
    reference_message: str | None = None
    if character is None and character_id:
        character = await character_store.get_character(character_id, user_id)
    resolved_defaults = await asyncio.to_thread(
        image_loras.character_stack, character, model, MODEL_CHOICES
    )
    lora_defaults = [
        {"id": item.id, "strength": item.strength_model} for item in resolved_defaults
    ]

    if use_visual_reference:
        stored_reference = await chat_store.get_visual_reference(session_id, user_id) if session_id else None
        resolved = visual_reference.resolve_reference(user_id, character, stored_reference)
        model_supports_reference = image_models.supports_reference(model)
        if resolved.image_bytes and not model_supports_reference:
            # A reference exists (portrait or prior scene) but the selected
            # model has no image_to_image capability in api/models/image.json
            # — don't report resolved.status/message here, it would claim a
            # portrait/prior-image reference is being used when start_scene_job
            # is about to silently fall back to plain text-to-image.
            reference_status = "model_unsupported"
            reference_message = visual_reference.STATUS_MESSAGES["model_unsupported"]
        else:
            reference_status, reference_message = resolved.status, resolved.message
        # Mirrors start_scene_job's own routing decision so the reported mode
        # (attachment/response/archive params) matches which workflow it
        # actually used, rather than the text-to-image default no scene
        # caller overrides.
        mode = "image-to-image" if (resolved.image_bytes and model_supports_reference) else "text-to-image"
        job_id = await asyncio.to_thread(
            image_models.start_scene_job,
            prompt,
            user_id,
            model,
            resolved.image_bytes,
            gen_id=generation_id,
            session_id=session_id,
            operation=operation,
            params_extra={"mode": mode, "reference_status": resolved.status},
            loras=lora_defaults,
        )
    elif mode == "image-to-image":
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
            operation=operation,
            loras=lora_defaults,
        )
    else:
        job_id = await asyncio.to_thread(
            image_models.start_job,
            prompt,
            user_id,
            model,
            gen_id=generation_id,
            session_id=session_id,
            operation=operation,
            params_extra={"mode": "text-to-image"},
            enhancer_kind=prompt_kind,
            loras=lora_defaults,
        )
    data = await _await_image_job(job_id, user_id)

    if session_id:
        await chat_store.set_visual_reference(
            session_id,
            user_id,
            visual_reference.reference_after_success(
                session_id=session_id,
                character_id=character_id or (character["id"] if character else None),
                generation_id=generation_id,
                model=model,
                method=operation,
            ),
        )

    attachment = ChatAttachment(
        kind="image",
        generation_id=generation_id,
        prompt=prompt,
        model=model,
        mode=mode,
        source=operation,
        reference_status=reference_status,
        reference_message=reference_message,
    )
    response = ChatImageResponse(
        generation_id=generation_id,
        prompt=prompt,
        model=model,
        image_base64=base64.b64encode(data).decode("ascii"),
        mode=mode,
        reference_status=reference_status,
        reference_message=reference_message,
    )
    return response, attachment


async def _persist_character_reply(
    *,
    req: ChatRequest,
    character: dict,
    history: list[dict],
    message: str,
    raw_reply: str,
    input_attachment: ChatInputAttachments | None,
    chat_model: str,
) -> dict:
    visible_reply, image_prompt = (
        extract_image_prompt(raw_reply)
        if req.allow_image_generation
        else (raw_reply.strip(), None)
    )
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
                    req.user_id,
                    image_prompt,
                    image_model,
                    req.session_id,
                    prompt_kind="image_scene",
                    operation="chat_visual",
                    use_visual_reference=True,
                    character=character,
                )
            except TimeoutError:
                image_error = "The local image render timed out; the character reply was saved without an image."
            except Exception as exc:
                print(f"[api/character] local image render failed: {type(exc).__name__}")
                image_error = "The local image model could not render this scene; the character reply was saved."
    visible_reply = visible_reply or "I rendered the moment."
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
        visible_reply,
        image_attachment.model_dump() if image_attachment else None,
    )
    return {
        "reply": visible_reply,
        "image": image_response,
        "image_error": image_error,
        "is_first_turn": is_first_turn,
        "model": chat_model,
    }


async def _extract_character_metadata(
    *,
    req: ChatRequest,
    character: dict,
    message: str,
    reply: str,
    chat_model: str,
    is_first_turn: bool,
    previous_scene_summary: str | None = None,
) -> tuple[str | None, bool]:
    try:
        title, memory_changed, scene_summary = await character_memory.extract_title_and_memory(
            user_id=req.user_id,
            session_id=req.session_id,
            character=character,
            user_message=message,
            assistant_reply=reply,
            model=chat_model,
            first_turn=is_first_turn,
            previous_scene_summary=previous_scene_summary,
        )
        if title:
            await chat_store.update_session_metadata(req.session_id, req.user_id, title=title)
        if scene_summary:
            await chat_store.update_scene_summary(req.session_id, req.user_id, scene_summary)
        return title, memory_changed
    except Exception as exc:
        print(f"[api/character-memory] metadata persistence skipped: {type(exc).__name__}")
        return None, False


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
                operation="chat_direct_edit" if intent == "image_edit" else "chat_direct_generate",
                character_id=session.get("character_id"),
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


async def _handle_direct_video_chat(
    req: ChatRequest,
    session: dict,
    settings: dict,
    history: list[dict],
) -> ChatResponse:
    """Generate and persist a video for an unambiguous in-chat request."""

    chat_model = str(session.get("model") or settings["chat_model"])
    video_model = await _select_installed_video_model(req.video_model or settings.get("video_model"))
    video_response = None
    video_attachment = None
    video_error = None

    if video_model is None:
        video_error = "No installed text-to-video model is available. Download one in Settings to create videos."
        visible_reply = video_error
    else:
        try:
            job_id = await asyncio.to_thread(
                video_models.start_job,
                req.message.strip(),
                req.user_id,
                video_model,
            )
            generation = await _await_video_job(job_id, req.user_id)
            video_response = ChatVideoResponse(
                generation_id=str(generation["id"]),
                prompt=str(generation["prompt"]),
                model=str(generation["model"]),
            )
            video_attachment = ChatAttachment(
                kind="video",
                generation_id=video_response.generation_id,
                prompt=video_response.prompt,
                model=video_response.model,
                source="chat_direct_generate",
            )
            visible_reply = "I created that video."
        except TimeoutError:
            video_error = "The local video render timed out."
            visible_reply = video_error
        except Exception as exc:
            print(f"[api/chat] direct video render failed: {exc}")
            video_error = "The local video model could not render that request."
            visible_reply = video_error

    await chat_store.append_turn(req.session_id, "USER", req.message.strip())
    await chat_store.append_turn(
        req.session_id,
        "CHATBOT",
        visible_reply,
        video_attachment.model_dump() if video_attachment else None,
    )

    title = None
    if not history:
        title = await asyncio.to_thread(generate_title, req.message.strip(), visible_reply, chat_model)
        if title:
            await chat_store.update_session_metadata(req.session_id, req.user_id, title=title)

    return ChatResponse(
        reply=visible_reply,
        backend=f"local:video:{video_model or 'unavailable'}",
        model=chat_model,
        video=video_response,
        video_error=video_error,
        title=title,
        mode="video_generate",
    )


@app.get("/health")
async def health():
    return {"ok": True, "models": list(MODEL_CHOICES)}


@app.get("/desktop/handshake/v1", response_model=desktop_handshake.DesktopHandshakeResponse)
async def desktop_handshake_route(x_internal_secret: str | None = Header(default=None)):
    """Authenticated, versioned startup contract for desktop-capable clients."""
    _require_internal_secret(x_internal_secret)
    return await asyncio.to_thread(desktop_handshake.get_handshake)


@app.get("/desktop/storage")
async def desktop_storage_status(x_internal_secret: str | None = Header(default=None)):
    """Read the explicit Library selection and its known layout/space state."""

    _require_internal_secret(x_internal_secret)
    return await asyncio.to_thread(storage.status)


@app.post("/desktop/storage/validate")
async def desktop_storage_validate(
    req: LibraryPathRequest,
    x_internal_secret: str | None = Header(default=None),
):
    """Validate a path selected by the native folder picker without moving data."""

    _require_internal_secret(x_internal_secret)
    return await asyncio.to_thread(storage.validate_library_path, req.path)


def _start_library_move(target_root: str) -> str:
    if not storage.desktop_mode():
        raise storage.StorageError("Jinx Library moves require desktop mode")
    validation = storage.validate_library_path(target_root)
    if not validation.valid:
        raise storage.StorageError(validation.detail)
    job_id = db.create_job(
        "local",
        "library_move",
        display_name="Jinx Library move",
        source_label="Jinx Library",
        resumable=False,
    )
    db.update_job(
        job_id,
        operation="move_library",
        provider="filesystem",
        params_json=json.dumps({"target_root": target_root}, separators=(",", ":")),
    )
    def work():
        storage.move_library(target_root, job_id=job_id)
        # ``storage.move_library`` returns move metadata for its direct
        # callers, but those keys are not columns in the generic jobs table.
        # Persist only the queue-safe completion fields so a successful move
        # is not reported as an error by ``run_job``.
        return {"progress": 1.0, "status_text": "Completed"}

    job_runner.run_job(job_id, work, label="Jinx Library move")
    return job_id


@app.post("/desktop/storage/move", response_model=LibraryMoveJobResponse)
async def desktop_storage_move(
    req: LibraryMoveRequest,
    x_internal_secret: str | None = Header(default=None),
):
    """Start an explicit, resumable copy/verify/switch Library move."""

    _require_internal_secret(x_internal_secret)
    try:
        job_id = await asyncio.to_thread(_start_library_move, req.target_root)
    except storage.StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return LibraryMoveJobResponse(job_id=job_id)


@app.post("/desktop/storage/move/resume", response_model=LibraryMoveJobResponse)
async def desktop_storage_move_resume(
    req: LibraryMoveRequest,
    x_internal_secret: str | None = Header(default=None),
):
    """Resume the journal left by an interrupted explicit Library move."""

    _require_internal_secret(x_internal_secret)
    try:
        job_id = await asyncio.to_thread(_start_library_move, req.target_root)
    except storage.StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return LibraryMoveJobResponse(job_id=job_id)


@app.get("/desktop/storage/move/status/{job_id}", response_model=LibraryMoveStatusResponse)
async def desktop_storage_move_status(
    job_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(db.get_job, job_id, "local")
    if job is None or job.get("kind") != "library_move":
        raise HTTPException(status_code=404, detail="unknown Library move job")
    return LibraryMoveStatusResponse(
        status=job["status"],
        progress=job.get("progress"),
        status_text=job.get("status_text"),
        error=job.get("error"),
        move=await asyncio.to_thread(storage.move_status),
    )


@app.post("/desktop/storage/move/{job_id}/cancel", response_model=JobCancelResponse)
async def desktop_storage_move_cancel(
    job_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(db.get_job, job_id, "local")
    if job is None or job.get("kind") != "library_move":
        raise HTTPException(status_code=404, detail="unknown Library move job")
    status = await asyncio.to_thread(db.request_job_cancel, job_id, "local")
    return JobCancelResponse(ok=status in job_states.ACTIVE_STATUSES if status else False)


@app.post("/desktop/storage/move/rollback")
async def desktop_storage_move_rollback(x_internal_secret: str | None = Header(default=None)):
    """Discard a staged, not-yet-switched move after an interruption."""

    _require_internal_secret(x_internal_secret)
    try:
        return await asyncio.to_thread(storage.rollback_library_move)
    except storage.StorageError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/desktop/model-catalog")
async def desktop_model_catalog_route(x_internal_secret: str | None = Header(default=None)):
    """Read the explicitly configured, signature-verified model catalog."""
    _require_internal_secret(x_internal_secret)
    return await asyncio.to_thread(model_catalog.get_catalog_snapshot)


@app.post("/desktop/model-catalog/refresh")
async def desktop_model_catalog_refresh_route(x_internal_secret: str | None = Header(default=None)):
    """Re-read the local catalog cache; this endpoint never fetches a URL."""
    _require_internal_secret(x_internal_secret)
    return await asyncio.to_thread(model_catalog.refresh_catalog)


@app.post("/desktop/model-catalog/entries/{key}/accept")
async def desktop_model_catalog_accept(
    key: str,
    req: ModelCatalogAcceptanceRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if not req.accepted:
        raise HTTPException(status_code=400, detail="explicit acceptance is required")
    try:
        return await asyncio.to_thread(model_catalog.accept_entry, key)
    except model_catalog.ModelCatalogUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except model_catalog.ModelCatalogAuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except model_catalog.ModelCatalogError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/desktop/model-catalog/download", response_model=ModelDownloadJobResponse)
async def desktop_model_catalog_download(
    req: ModelCatalogDownloadRequest,
    x_internal_secret: str | None = Header(default=None),
):
    """Start a download using only a verified catalog key.

    URLs, hashes, licenses, and credentials are deliberately not accepted
    from the request body; the catalog adapter resolves them server-side.
    """
    _require_internal_secret(x_internal_secret)
    key = req.key.strip()
    if not key:
        raise HTTPException(status_code=400, detail="empty catalog entry key")
    try:
        job_id = await asyncio.to_thread(model_catalog.start_catalog_download, key, "local")
    except model_catalog.ModelCatalogUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except model_catalog.ModelCatalogAuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except model_catalog.ModelCatalogError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ModelDownloadJobResponse(job_id=job_id)


@app.get("/desktop/model-catalog/download/status/{job_id}", response_model=ModelDownloadStatusResponse)
async def desktop_model_catalog_download_status(
    job_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(model_catalog.get_download_status, job_id, "local")
    if job is None or job.get("kind") != "model_catalog_download":
        raise HTTPException(status_code=404, detail="unknown catalog download job")
    return ModelDownloadStatusResponse(
        status=job["status"],
        progress=job.get("progress"),
        bytes_done=job.get("bytes_done") or 0,
        bytes_total=job.get("bytes_total"),
        speed_bps=job.get("speed_bps"),
        eta_seconds=job.get("eta_seconds"),
        status_text=job.get("status_text"),
        error=job.get("error"),
    )


@app.post("/desktop/model-catalog/download/{job_id}/cancel")
async def desktop_model_catalog_download_cancel(
    job_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(model_catalog.get_download_status, job_id, "local")
    if job is None or job.get("kind") != "model_catalog_download":
        raise HTTPException(status_code=404, detail="unknown catalog download job")
    ok = await asyncio.to_thread(model_catalog.cancel_download, job_id, "local")
    return {"ok": bool(ok)}


def _model_asset_error(exc: model_assets.ModelAssetError) -> HTTPException:
    if isinstance(exc, model_assets.ModelAssetConflict):
        detail: object = {"message": str(exc), "references": exc.references}
        return HTTPException(status_code=409, detail=detail)
    return HTTPException(status_code=400, detail=str(exc))


@app.get("/desktop/model-assets", response_model=ModelAssetListResponse)
async def desktop_model_assets_route(
    kind: Literal["chat", "image", "video", "lora"] | None = None,
    x_internal_secret: str | None = Header(default=None),
):
    """List the explicit Model Library inventory and current file health."""

    _require_internal_secret(x_internal_secret)
    try:
        assets = await asyncio.to_thread(model_assets.list_assets, "local", kind)
    except model_assets.ModelAssetError as exc:
        raise _model_asset_error(exc) from exc
    return ModelAssetListResponse(assets=[ModelAssetInfo(**asset) for asset in assets])


@app.post("/desktop/model-assets/import", response_model=ModelAssetImportResponse)
async def desktop_model_assets_import(
    req: ModelAssetImportRequest,
    x_internal_secret: str | None = Header(default=None),
):
    """Scan one user-selected folder without copying or deleting files."""

    _require_internal_secret(x_internal_secret)
    try:
        result = await asyncio.to_thread(model_assets.import_folder, req.path, req.kind, req.user_id)
    except model_assets.ModelAssetError as exc:
        raise _model_asset_error(exc) from exc
    return ModelAssetImportResponse(
        root_path=result["root_path"],
        kind=result["kind"],
        files_scanned=result["files_scanned"],
        skipped_paths=result["skipped_paths"],
        assets=[ModelAssetInfo(**asset) for asset in result["assets"]],
        duplicates=result["duplicates"],
    )


@app.get("/desktop/model-assets/{asset_id}/removal-preview", response_model=ModelAssetRemovalPreviewResponse)
async def desktop_model_asset_removal_preview(
    asset_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        preview = await asyncio.to_thread(model_assets.removal_preview, asset_id, "local")
    except model_assets.ModelAssetError as exc:
        raise _model_asset_error(exc) from exc
    return ModelAssetRemovalPreviewResponse(
        asset=ModelAssetInfo(**preview["asset"]),
        references=preview["references"],
        can_remove=preview["can_remove"],
        can_delete_files=preview["can_delete_files"],
        file_removal_note=preview["file_removal_note"],
    )


@app.post("/desktop/model-assets/{asset_id}/remove")
async def desktop_model_asset_remove(
    asset_id: str,
    req: ModelAssetRemovalRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        return await asyncio.to_thread(
            model_assets.remove_asset,
            asset_id,
            "local",
            confirm=req.confirm,
            delete_files=req.delete_files,
        )
    except model_assets.ModelAssetError as exc:
        raise _model_asset_error(exc) from exc


@app.post("/desktop/model-assets/{asset_id}/move", response_model=ModelAssetMoveJobResponse)
async def desktop_model_asset_move(
    asset_id: str,
    req: ModelAssetMoveRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        job_id = await asyncio.to_thread(model_assets.start_move, asset_id, req.target_root, "local")
    except model_assets.ModelAssetError as exc:
        raise _model_asset_error(exc) from exc
    return ModelAssetMoveJobResponse(job_id=job_id)


@app.post("/desktop/model-assets/move/{job_id}/resume", response_model=ModelAssetMoveJobResponse)
async def desktop_model_asset_move_resume(
    job_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(db.get_job, job_id, "local")
    if job is None or job.get("kind") != "model_asset_move":
        raise HTTPException(status_code=404, detail="unknown model asset move job")
    if job.get("status") not in {job_states.PAUSED, job_states.INTERRUPTED, job_states.ERROR, job_states.CANCELLED}:
        raise HTTPException(status_code=409, detail="model asset move cannot be resumed in its current state")
    updated = await asyncio.to_thread(db.requeue_job, job_id, "local")
    if updated is None:
        raise HTTPException(status_code=409, detail="model asset move could not be requeued")
    resumed = await asyncio.to_thread(job_runner.resume_transfer, updated)
    if resumed is None:
        raise HTTPException(status_code=409, detail="model asset move journal is unavailable")
    return ModelAssetMoveJobResponse(job_id=job_id)


@app.get("/desktop/model-assets/move/status/{job_id}", response_model=ModelAssetMoveStatusResponse)
async def desktop_model_asset_move_status(
    job_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(db.get_job, job_id, "local")
    if job is None or job.get("kind") != "model_asset_move":
        raise HTTPException(status_code=404, detail="unknown model asset move job")
    return ModelAssetMoveStatusResponse(
        status=str(job.get("status") or job_states.ERROR),
        progress=job.get("progress"),
        bytes_done=int(job.get("bytes_done") or 0),
        bytes_total=job.get("bytes_total"),
        status_text=job.get("status_text"),
        error=job.get("error"),
        move=ModelAssetMoveState(**(await asyncio.to_thread(model_assets.move_status))),
    )


@app.post("/desktop/model-assets/move/{job_id}/cancel")
async def desktop_model_asset_move_cancel(
    job_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(db.get_job, job_id, "local")
    if job is None or job.get("kind") != "model_asset_move":
        raise HTTPException(status_code=404, detail="unknown model asset move job")
    return {"ok": await asyncio.to_thread(model_assets.cancel_move, job_id, "local")}


@app.post("/desktop/model-assets/move/rollback")
async def desktop_model_asset_move_rollback(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    try:
        return await asyncio.to_thread(model_assets.rollback_move, "local")
    except model_assets.ModelAssetError as exc:
        raise _model_asset_error(exc) from exc


@app.get("/diagnostics", response_model=diagnostics.DiagnosticsResponse)
async def diagnostics_route(x_internal_secret: str | None = Header(default=None)):
    """Authenticated, read-only runtime diagnostics for desktop clients."""
    _require_internal_secret(x_internal_secret)
    return await asyncio.to_thread(diagnostics.get_diagnostics)


@app.post("/diagnostics/support-bundle")
async def diagnostics_support_bundle_route(x_internal_secret: str | None = Header(default=None)):
    """Create a user-triggered, in-memory diagnostics export.

    The bundle contains only the privacy-safe diagnostics contract. It is not
    retained by FastAPI and this endpoint never uploads it anywhere.
    """
    _require_internal_secret(x_internal_secret)
    payload, filename = await asyncio.to_thread(diagnostics.build_support_bundle)
    return StreamingResponse(
        iter((payload,)),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(payload)),
        },
    )


@app.post("/backup/export")
async def backup_export_route(
    req: backup.BackupExportOptions,
    x_internal_secret: str | None = Header(default=None),
):
    """Create a user-triggered Jinx Backup ZIP without retaining it server-side."""
    _require_internal_secret(x_internal_secret)
    try:
        payload, filename = await asyncio.to_thread(backup.export_backup, req.include_media)
    except backup.BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StreamingResponse(
        iter((payload,)),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(payload)),
        },
    )


async def _read_backup_upload(file: UploadFile) -> bytes:
    payload = await file.read(backup.MAX_BACKUP_BYTES + 1)
    if len(payload) > backup.MAX_BACKUP_BYTES:
        raise HTTPException(status_code=413, detail="backup exceeds the size limit")
    return payload


@app.post("/backup/inspect", response_model=backup.BackupReview)
async def backup_inspect_route(
    file: Annotated[UploadFile, File(...)],
    x_internal_secret: str | None = Header(default=None),
):
    """Validate an explicitly selected backup before the user confirms import."""
    _require_internal_secret(x_internal_secret)
    try:
        return await asyncio.to_thread(backup.inspect_backup, await _read_backup_upload(file))
    except backup.BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/backup/import", response_model=backup.BackupImportResult)
async def backup_import_route(
    file: Annotated[UploadFile, File(...)],
    x_internal_secret: str | None = Header(default=None),
):
    """Import an explicitly selected and reviewed backup as an atomic merge."""
    _require_internal_secret(x_internal_secret)
    try:
        return await asyncio.to_thread(backup.import_backup, await _read_backup_upload(file))
    except backup.BackupError as exc:
        status = 409 if "already exists" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


def _workspace_error(exc: workspace_fs.WorkspaceError) -> HTTPException:
    if isinstance(exc, workspace_fs.WorkspaceNotConfigured):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, workspace_fs.WorkspaceConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@app.get("/workspaces/config", response_model=WorkspaceConfigResponse)
async def workspace_config(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return WorkspaceConfigResponse(**await asyncio.to_thread(workspace_fs.root_info))


@app.get("/workspaces", response_model=WorkspaceListResponse)
async def workspace_list(user_id: str = "local", x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return WorkspaceListResponse(
        workspaces=[WorkspaceInfo(**item) for item in await asyncio.to_thread(workspaces.list_for_user, user_id.strip() or "local")]
    )


@app.post("/workspaces", response_model=WorkspaceInfo)
async def workspace_open(req: WorkspaceOpenRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    try:
        item = await asyncio.to_thread(workspaces.open_for_user, req.user_id.strip() or "local", req.relative_path)
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceInfo(**item)


@app.patch("/workspaces/{workspace_id}", response_model=WorkspaceInfo)
async def workspace_touch_or_close(
    workspace_id: str,
    active: bool = True,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    owner = user_id.strip() or "local"
    item = await asyncio.to_thread(
        workspaces.touch_for_user if active else workspaces.close_for_user,
        workspace_id,
        owner,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="unknown workspace")
    return WorkspaceInfo(**item)


@app.delete("/workspaces/{workspace_id}")
async def workspace_delete(
    workspace_id: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    ok = await asyncio.to_thread(workspaces.delete_for_user, workspace_id, user_id.strip() or "local")
    if not ok:
        raise HTTPException(status_code=404, detail="unknown workspace")
    return {"ok": True}


@app.get("/workspaces/{workspace_id}/tree", response_model=WorkspaceTreeResponse)
async def workspace_tree(
    workspace_id: str,
    path: str = "",
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, user_id.strip() or "local")
        result = await asyncio.to_thread(workspace_fs.list_directory, row["relative_path"], path)
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceTreeResponse(**result)


@app.get("/workspaces/{workspace_id}/file", response_model=WorkspaceFileResponse)
async def workspace_file(
    workspace_id: str,
    path: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, user_id.strip() or "local")
        result = await asyncio.to_thread(workspace_fs.read_file, row["relative_path"], path)
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceFileResponse(**result)


@app.put("/workspaces/{workspace_id}/file", response_model=WorkspaceFileResponse)
async def workspace_file_write(
    workspace_id: str,
    req: WorkspaceFileWriteRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, req.user_id.strip() or "local")
        result = await asyncio.to_thread(
            workspace_fs.write_file,
            row["relative_path"],
            req.path,
            req.content,
            req.expected_sha256,
        )
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceFileResponse(**result)


@app.post("/workspaces/{workspace_id}/entries")
async def workspace_entries(
    workspace_id: str,
    req: WorkspaceEntryMutationRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    owner = req.user_id.strip() or "local"
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, owner)
        if req.operation == "create":
            if req.kind is None:
                raise workspace_fs.WorkspaceConflict("kind is required when creating an entry")
            result = await asyncio.to_thread(
                workspace_fs.create_entry,
                row["relative_path"],
                req.parent_path,
                req.name,
                req.kind,
            )
            return {"entry": result}
        if req.operation == "rename":
            result = await asyncio.to_thread(workspace_fs.rename_entry, row["relative_path"], req.path, req.name)
            return {"entry": result}
        await asyncio.to_thread(workspace_fs.delete_entry, row["relative_path"], req.path)
        return {"ok": True}
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc


@app.get("/workspaces/{workspace_id}/search", response_model=WorkspaceSearchResponse)
async def workspace_search(
    workspace_id: str,
    q: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if len(q.strip()) > 120:
        raise HTTPException(status_code=400, detail="search query must be 120 characters or fewer")
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, user_id.strip() or "local")
        result = await asyncio.to_thread(workspace_fs.search_files, row["relative_path"], q)
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceSearchResponse(results=result)


@app.post("/workspaces/{workspace_id}/index", response_model=WorkspaceIndexMeta)
async def workspace_index_start(
    workspace_id: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    owner = user_id.strip() or "local"
    try:
        await asyncio.to_thread(workspaces.row_for_fs, workspace_id, owner)
        result = await asyncio.to_thread(workspace_index.index_manager.start, workspace_id, owner)
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceIndexMeta(**result)


@app.get("/workspaces/{workspace_id}/index", response_model=WorkspaceIndexMeta)
async def workspace_index_status(
    workspace_id: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        result = await asyncio.to_thread(
            workspace_index.index_manager.status,
            workspace_id,
            user_id.strip() or "local",
        )
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceIndexMeta(**result)


@app.get("/workspaces/{workspace_id}/intelligence/search", response_model=WorkspaceIndexSearchResponse)
async def workspace_intelligence_search(
    workspace_id: str,
    q: str,
    mode: Literal["all", "symbols", "references"] = "all",
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if len(q.strip()) > 120:
        raise HTTPException(status_code=400, detail="search query must be 120 characters or fewer")
    try:
        owner = user_id.strip() or "local"
        await asyncio.to_thread(workspaces.row_for_fs, workspace_id, owner)
        result = await asyncio.to_thread(workspace_index.search_workspace, workspace_id, owner, q, mode)
        status = await asyncio.to_thread(workspace_index.index_manager.status, workspace_id, owner)
    except workspace_index.WorkspaceIndexError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceIndexSearchResponse(status=WorkspaceIndexMeta(**status), results=result)


@app.get("/workspaces/{workspace_id}/git", response_model=WorkspaceGitResponse)
async def workspace_git(
    workspace_id: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, user_id.strip() or "local")
        cwd, _ = await asyncio.to_thread(workspace_fs.workspace_directory, row["relative_path"])
        result = await asyncio.to_thread(git_service.snapshot, cwd)
    except (workspace_fs.WorkspaceError, git_service.GitError) as exc:
        if isinstance(exc, workspace_fs.WorkspaceError):
            raise _workspace_error(exc) from exc
        return WorkspaceGitResponse(available=False)
    return WorkspaceGitResponse(**result)


@app.get("/workspaces/{workspace_id}/tasks", response_model=WorkspaceTasksResponse)
async def workspace_tasks(
    workspace_id: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, user_id.strip() or "local")
        result = await asyncio.to_thread(project_tasks.discover, row["relative_path"])
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceTasksResponse(tasks=result)


@app.post("/workspaces/{workspace_id}/language", response_model=WorkspaceLanguageResponse)
async def workspace_language(
    workspace_id: str,
    req: WorkspaceLanguageRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, req.user_id.strip() or "local")
        result = await asyncio.to_thread(
            language_services.request,
            row["relative_path"],
            req.path,
            req.language,
            req.operation,
            req.line,
            req.column,
        )
    except (workspace_fs.WorkspaceError, language_services.LanguageServiceError) as exc:
        if isinstance(exc, workspace_fs.WorkspaceError):
            raise _workspace_error(exc) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return WorkspaceLanguageResponse(**result)


@app.post("/workspaces/assist-inline", response_model=CodeAssistResponse)
async def workspace_assist_inline(
    req: CodeInlineAssistRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if len(req.files) > code_assistant.MAX_REFERENCED_FILES + 1:
        raise HTTPException(status_code=400, detail="too many native context files")
    try:
        settings = await settings_store.get_assistant_settings()
        result = await asyncio.to_thread(
            code_assistant.run_assistant_inline,
            files=[item.model_dump() for item in req.files],
            action=req.action,
            user_prompt=req.prompt,
            active_file=req.active_file,
            selected_text=req.selected_text,
            terminal_context=req.terminal_context,
            model=str(settings["chat_model"]),
        )
    except code_assistant.CodeAssistantError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        print(f"[api/workspaces] inline coding assistant failed: {exc}")
        raise HTTPException(status_code=502, detail="local coding assistant is unavailable") from exc
    return CodeAssistResponse(**result)


@app.post("/workspaces/{workspace_id}/assist", response_model=CodeAssistResponse)
async def workspace_assist(
    workspace_id: str,
    req: CodeAssistRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    owner = req.user_id.strip() or "local"
    if len(req.referenced_files) > code_assistant.MAX_REFERENCED_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"at most {code_assistant.MAX_REFERENCED_FILES} referenced files can be supplied",
        )
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, owner)
        settings = await settings_store.get_assistant_settings()
        result = await asyncio.to_thread(
            code_assistant.run_assistant,
            workspace_path=row["relative_path"],
            action=req.action,
            user_prompt=req.prompt,
            active_file=req.active_file,
            selected_text=req.selected_text,
            referenced_files=req.referenced_files,
            terminal_context=req.terminal_context,
            model=str(settings["chat_model"]),
            workspace_id=workspace_id,
            user_id=owner,
            context_query=req.context_query,
            include_project_context=req.include_project_context,
        )
    except code_assistant.CodeAssistantError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    except Exception as exc:
        print(f"[api/workspaces] coding assistant failed: {exc}")
        raise HTTPException(status_code=502, detail="local coding assistant is unavailable") from exc
    return CodeAssistResponse(**result)


@app.post("/workspaces/{workspace_id}/edits/apply", response_model=WorkspaceFileResponse)
async def workspace_apply_edit(
    workspace_id: str,
    req: CodeApplyEditRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    owner = req.user_id.strip() or "local"
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, owner)
        result = await asyncio.to_thread(
            workspace_fs.write_file,
            row["relative_path"],
            req.path,
            req.content,
            req.expected_sha256,
        )
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return WorkspaceFileResponse(**result)


@app.post("/workspaces/{workspace_id}/terminal", response_model=TerminalStartResponse)
async def workspace_terminal_start(
    workspace_id: str,
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    owner = user_id.strip() or "local"
    try:
        row = await asyncio.to_thread(workspaces.row_for_fs, workspace_id, owner)
        cwd, _ = await asyncio.to_thread(workspace_fs.workspace_directory, row["relative_path"])
        result = await asyncio.to_thread(terminal_sessions.terminal_manager.issue, workspace_id, owner, cwd)
    except workspace_fs.WorkspaceError as exc:
        raise _workspace_error(exc) from exc
    return TerminalStartResponse(**result)


@app.websocket("/workspaces/{workspace_id}/terminal/{terminal_id}")
async def workspace_terminal_socket(websocket: WebSocket, workspace_id: str, terminal_id: str):
    token = websocket.query_params.get("token", "")
    session = terminal_sessions.terminal_manager.accept(workspace_id, terminal_id, token)
    if session is None:
        await websocket.close(code=4401, reason="invalid or expired terminal token")
        return

    await websocket.accept()
    await websocket.send_json({"type": "ready", "terminal_id": terminal_id})

    async def send_output() -> None:
        while not session.closed.is_set():
            chunk = await terminal_sessions.next_output(session)
            if chunk is None:
                await websocket.send_json({"type": "exit"})
                return
            if chunk:
                await websocket.send_json({"type": "output", "data": chunk})

    async def receive_input() -> None:
        while True:
            payload = terminal_sessions.parse_message(await websocket.receive_text())
            kind = payload.get("type")
            if kind == "input":
                data = payload.get("data")
                if not isinstance(data, str) or len(data.encode("utf-8")) > terminal_sessions.MAX_INPUT_BYTES:
                    raise terminal_sessions.TerminalSessionError("terminal input is invalid")
                session.pty.write(data)
            elif kind == "resize":
                terminal_sessions.resize(session, payload)
            elif kind == "close":
                return
            else:
                raise terminal_sessions.TerminalSessionError("unknown terminal message")

    output_task = asyncio.create_task(send_output())
    input_task = asyncio.create_task(receive_input())
    try:
        done, pending = await asyncio.wait(
            {output_task, input_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in done:
            error = task.exception()
            if isinstance(error, terminal_sessions.TerminalSessionError):
                await websocket.send_json({"type": "error", "error": str(error)})
            elif error is not None and not isinstance(error, WebSocketDisconnect):
                print(f"[api/workspaces] terminal socket failed: {error}")
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    finally:
        terminal_sessions.terminal_manager.close(terminal_id)


@app.get("/image", response_model=ModelListResponse)
async def image_models_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    models = await asyncio.to_thread(models_download.list_models, "image")
    return ModelListResponse(models=[ModelInfo(**m) for m in models])


@app.get("/image/loras", response_model=ImageLoraListResponse)
async def image_lora_list(x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    loras = await asyncio.to_thread(image_loras.list_loras, MODEL_CHOICES)
    return ImageLoraListResponse(loras=[ImageLoraInfo(**item) for item in loras])


@app.patch("/image/loras/{lora_id}", response_model=ImageLoraInfo)
async def image_lora_update(
    lora_id: str,
    req: ImageLoraUpdateRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        item = await asyncio.to_thread(
            image_loras.update_lora,
            lora_id,
            label=req.label,
            family=req.family,
            trigger_words=req.trigger_words,
            default_strength=req.default_strength,
            model_choices=MODEL_CHOICES,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="unknown LoRA")
    return ImageLoraInfo(**item)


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
        status=job["status"],
        progress=job.get("progress"),
        bytes_done=job.get("bytes_done") or 0,
        bytes_total=job.get("bytes_total"),
        speed_bps=job.get("speed_bps"),
        eta_seconds=job.get("eta_seconds"),
        status_text=job.get("status_text"),
        error=job.get("error"),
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


async def _canonical_character_model(value: str | None) -> str | None:
    candidate = (value or "").strip()
    return await _resolve_installed_chat_model(candidate) if candidate else None


@app.get("/characters", response_model=CharacterListResponse)
async def list_characters(
    user_id: str,
    include_archived: bool = False,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    characters, default_character_id = await asyncio.gather(
        character_store.list_characters(user_id, include_archived),
        settings_store.get_default_character_id(),
    )
    return CharacterListResponse(
        characters=[CharacterInfo(**character) for character in characters],
        default_character_id=default_character_id,
    )


@app.post("/characters", response_model=CharacterInfo)
async def create_character(
    req: CharacterCreateRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    values = req.model_dump(exclude={"user_id"})
    values["model_override"] = await _canonical_character_model(req.model_override)
    try:
        character = await character_store.create_character(req.user_id, values)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CharacterInfo(**character)


@app.get("/characters/default", response_model=CharacterDefaultResponse)
async def get_default_character(
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    character_id = await settings_store.get_default_character_id()
    if character_id:
        character = await character_store.get_character(character_id, user_id)
        if character is None or character["archived_at"] is not None:
            await settings_store.set_default_character_id(None)
            character_id = None
    return CharacterDefaultResponse(character_id=character_id)


@app.put("/characters/default", response_model=CharacterDefaultResponse)
async def update_default_character(
    req: CharacterDefaultRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if req.character_id is not None:
        character = await character_store.get_character(req.character_id, req.user_id)
        if character is None or character["archived_at"] is not None:
            raise HTTPException(status_code=404, detail="unknown active character")
    await settings_store.set_default_character_id(req.character_id)
    return CharacterDefaultResponse(character_id=req.character_id)


@app.post("/characters/import-context", response_model=CharacterImportResponse)
async def import_character_context(
    req: CharacterImportRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        result = await character_store.import_browser_context(
            req.user_id,
            assistant_name=req.assistant_name,
            persona=req.persona,
            memories=req.memories,
            lore=[item.model_dump() for item in req.lore],
            active_session_id=req.active_session_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CharacterImportResponse(
        character=CharacterInfo(**result["character"]),
        created=result["created"],
        attached=result["attached"],
    )


@app.get("/characters/{character_id}", response_model=CharacterInfo)
async def get_character(
    character_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    character = await character_store.get_character(character_id, user_id)
    if character is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterInfo(**character)


@app.get("/characters/{character_id}/avatar")
async def get_character_avatar(
    character_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    path = await asyncio.to_thread(character_avatars.get_avatar_path, character_id, user_id)
    if path is None:
        raise HTTPException(status_code=404, detail="profile picture not found")
    return FileResponse(
        path,
        media_type="image/webp",
        filename=f"{character_id}.webp",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@app.put("/characters/{character_id}/avatar", response_model=CharacterInfo)
async def put_character_avatar(
    character_id: str,
    user_id: str,
    request: Request,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > character_avatars.MAX_AVATAR_BYTES:
            raise HTTPException(status_code=413, detail="profile picture must be 5 MB or smaller")
        chunks.append(chunk)
    try:
        character = await asyncio.to_thread(
            character_avatars.save_avatar,
            character_id,
            user_id,
            b"".join(chunks),
            request.headers.get("content-type", ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if character is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterInfo(**character)


@app.delete("/characters/{character_id}/avatar", response_model=CharacterInfo)
async def delete_character_avatar(
    character_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        character = await asyncio.to_thread(
            character_avatars.delete_avatar, character_id, user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if character is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterInfo(**character)


@app.patch("/characters/{character_id}", response_model=CharacterInfo)
async def update_character(
    character_id: str,
    req: CharacterUpdateRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    raw = req.model_dump(exclude_unset=True, exclude={"user_id", "update_model_override"})
    values = {key: value for key, value in raw.items() if value is not None}
    if req.update_model_override:
        values["model_override"] = await _canonical_character_model(req.model_override)
    elif "model_override" in values:
        values.pop("model_override")
    if not values:
        raise HTTPException(status_code=400, detail="at least one character field is required")
    try:
        character = await character_store.update_character(character_id, req.user_id, values)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if character is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterInfo(**character)


@app.post("/characters/{character_id}/archive", response_model=CharacterInfo)
async def archive_character(
    character_id: str,
    req: CharacterArchiveRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    character = await character_store.set_archived(character_id, req.user_id, True)
    if character is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterInfo(**character)


@app.post("/characters/{character_id}/restore", response_model=CharacterInfo)
async def restore_character(
    character_id: str,
    req: CharacterArchiveRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    character = await character_store.set_archived(character_id, req.user_id, False)
    if character is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterInfo(**character)


@app.delete("/characters/{character_id}")
async def delete_character(
    character_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if not await character_store.delete_character(character_id, user_id):
        raise HTTPException(status_code=404, detail="unknown character")
    return {"ok": True}


@app.get("/characters/{character_id}/notes", response_model=CharacterNotesResponse)
async def list_character_notes(
    character_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    notes = await character_store.list_notes(character_id, user_id)
    if notes is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterNotesResponse(notes=[CharacterNoteInfo(**note) for note in notes])


@app.post("/characters/{character_id}/notes", response_model=CharacterNoteInfo)
async def create_character_note(
    character_id: str,
    req: CharacterNoteRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        note = await character_store.create_note(
            character_id, req.user_id, req.model_dump(exclude={"user_id"})
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if note is None:
        raise HTTPException(status_code=404, detail="unknown character")
    return CharacterNoteInfo(**note)


@app.patch("/characters/{character_id}/notes/{note_id}", response_model=CharacterNoteInfo)
async def update_character_note(
    character_id: str,
    note_id: str,
    req: CharacterNoteUpdateRequest,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    try:
        note = await character_store.update_note(
            character_id, note_id, req.user_id, req.model_dump(exclude={"user_id"})
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if note is None:
        raise HTTPException(status_code=404, detail="unknown character note")
    return CharacterNoteInfo(**note)


@app.delete("/characters/{character_id}/notes/{note_id}")
async def delete_character_note(
    character_id: str,
    note_id: str,
    user_id: str,
    x_internal_secret: str | None = Header(default=None),
):
    _require_internal_secret(x_internal_secret)
    if not await character_store.delete_note(character_id, note_id, user_id):
        raise HTTPException(status_code=404, detail="unknown character note")
    return {"ok": True}


@app.post("/chat/sessions", response_model=SessionCreateResponse)
async def create_chat_session(req: SessionCreateRequest, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    try:
        workflow = workflows.normalize_workflow(req.workflow)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    default_model = await settings_store.get_chat_model()
    character = None
    if req.character_id is not None:
        character = await character_store.get_character(req.character_id, req.user_id)
        if character is None or character["archived_at"] is not None:
            raise HTTPException(status_code=404, detail="unknown active character")
    model = await _resolve_installed_chat_model(req.model) if req.model is not None else None
    if model is None and req.model is None:
        model = await _route_workflow_model(workflow, default_model)
    session_id = await chat_store.create_session(
        req.user_id, model, workflow, req.internet_enabled, req.character_id
    )
    effective_model = model or default_model
    return SessionCreateResponse(
        session_id=session_id,
        model=effective_model,
        workflow=workflow,
        internet_enabled=req.internet_enabled,
        character_id=req.character_id,
        character_name=character["name"] if character else None,
        character_locked=False,
    )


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
        internet_enabled=session.get("internet_enabled"),
        character_id=session.get("character_id"),
        character_name=session.get("character_name"),
        character_locked=session.get("character_locked", False),
        temperature=session.get("temperature", 0.9),
        max_output_tokens=session.get("max_output_tokens", -1),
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

    if (
        req.model is None
        and req.title is None
        and req.pinned is None
        and req.workflow is None
        and not req.update_internet
        and not req.update_character
        and req.temperature is None
        and req.max_output_tokens is None
    ):
        raise HTTPException(status_code=400, detail="at least one session field is required")

    if req.update_character:
        if any(
            value is not None
            for value in (
                req.model, req.title, req.pinned, req.workflow,
                req.temperature, req.max_output_tokens,
            )
        ) or req.update_internet:
            raise HTTPException(
                status_code=400,
                detail="character assignment must be updated separately",
            )
        status = await chat_store.update_session_character(
            session_id, req.user_id, req.character_id
        )
        if status == "locked":
            raise HTTPException(status_code=409, detail="character is locked after the first message")
        if status in {"unknown", "character_unknown"}:
            raise HTTPException(status_code=404, detail="unknown active character or session")
        updated_session = await chat_store.get_session(session_id, req.user_id, default_model)
        if updated_session is None:
            raise HTTPException(status_code=404, detail="unknown session")
        return SessionInfo(**updated_session)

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

    if req.max_output_tokens is not None and (
        req.max_output_tokens != -1 and not 64 <= req.max_output_tokens <= 4096
    ):
        raise HTTPException(
            status_code=400,
            detail="max output tokens must be -1 or between 64 and 4096",
        )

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

    if (
        title is not None
        or req.pinned is not None
        or workflow is not None
        or req.update_internet
        or req.temperature is not None
        or req.max_output_tokens is not None
    ):
        updated = await chat_store.update_session_metadata(
            session_id,
            req.user_id,
            title=title,
            pinned=req.pinned,
            workflow=workflow,
            internet_enabled=req.internet_enabled,
            update_internet=req.update_internet,
            temperature=req.temperature,
            max_output_tokens=req.max_output_tokens,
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
    if storage.desktop_mode() and req.hf_token not in {None, ""}:
        raise HTTPException(status_code=400, detail="desktop credentials must be saved through the native credential store")

    tagline = req.tagline.strip() or settings_store.DEFAULT_TAGLINE
    image_model = req.image_model.strip()
    if image_model and image_model not in image_models.MODEL_CHOICES:
        raise HTTPException(status_code=400, detail="unknown image model")
    video_model = req.video_model.strip()
    if video_model and video_model not in video_models.MODEL_CHOICES:
        raise HTTPException(status_code=400, detail="unknown video model")
    try:
        mcp_servers = settings_store.normalize_mcp_servers(
            [server.model_dump() for server in req.mcp_servers]
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await settings_store.set_assistant_settings(name, system_prompt, tagline)
    if not storage.desktop_mode():
        await settings_store.set_hf_token((req.hf_token or "").strip())
    chat_model = req.chat_model.strip()
    if chat_model:
        await settings_store.set_chat_model(chat_model)

    await settings_store.set_generation_models(
        image_model=image_model or None,
        video_model=video_model or None,
    )
    tool_router_model = req.tool_router_model.strip()
    try:
        canonical_tool_router = await asyncio.to_thread(
            models_download.resolve_installed_chat_model, tool_router_model
        )
        supports_tools = canonical_tool_router is not None and await asyncio.to_thread(
            models_download.chat_model_supports, canonical_tool_router, "tools"
        )
    except models_download.OllamaUnavailableError as exc:
        raise _ollama_registry_error(exc) from exc
    if not supports_tools:
        raise HTTPException(status_code=400, detail="tool router must be an installed model with tool support")
    await settings_store.set_internet_settings(req.internet_enabled, mcp_servers, canonical_tool_router)

    settings = await settings_store.get_assistant_settings()
    return SettingsResponse(**settings)


@app.post("/chat/scene", response_model=ChatResponse)
async def generate_chat_scene(
    req: ChatSceneRequest,
    x_internal_secret: str | None = Header(default=None),
):
    """Render the saved conversation state without inventing a user turn."""

    _require_internal_secret(x_internal_secret)
    session = await chat_store.get_session(req.session_id, req.user_id)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown session")
    history = await chat_store.recent_turns(req.session_id, limit=_history_limit_for(session))
    if not any(str(turn.get("message") or "").strip() for turn in history):
        raise HTTPException(
            status_code=409,
            detail="Start the roleplay before generating its current scene.",
        )
    image_model = await _select_installed_image_model(req.image_model)
    if image_model is None:
        raise HTTPException(
            status_code=409,
            detail="No installed image model is available. Download one in Settings to render scenes.",
        )

    character = None
    character_context = None
    if session.get("character_id"):
        character = await character_store.get_character(
            str(session["character_id"]), req.user_id
        )
        if character is None:
            raise HTTPException(
                status_code=409,
                detail="the assigned character is no longer available",
            )
        latest_message = next(
            (str(turn.get("message") or "") for turn in reversed(history) if str(turn.get("message") or "").strip()),
            "",
        )
        character_context = await character_store.compile_character_context(character, latest_message)
    prompt = scene_generation_prompt(
        history, character, character_context=character_context, scene_summary=session.get("scene_summary")
    )
    try:
        image_response, image_attachment = await _render_chat_image(
            req.user_id,
            prompt,
            image_model,
            req.session_id,
            prompt_kind="image_scene",
            operation="chat_scene",
            use_visual_reference=True,
            character=character,
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="The local image render timed out.") from exc
    except Exception as exc:
        print(f"[api/chat/scene] local image render failed: {type(exc).__name__}")
        raise HTTPException(
            status_code=502,
            detail="The local image model could not render the current scene.",
        ) from exc

    # An empty assistant caption intentionally produces an image-only bubble.
    # Crucially, there is no synthetic USER row in chat history.
    await chat_store.append_turn(
        req.session_id,
        "CHATBOT",
        "",
        image_attachment.model_dump(),
    )
    return ChatResponse(
        reply="",
        backend=f"local:image:{image_model}",
        model=str(session.get("model") or image_model),
        image=image_response,
        mode="image_generate",
        character_id=str(character["id"]) if character else None,
        character_name=str(character["name"]) if character else None,
    )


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
        chat_store.recent_turns(req.session_id, limit=_history_limit_for(session)),
        settings_store.get_assistant_settings(),
    )
    sources, input_attachment = await _prepare_chat_attachments(req.attachments, req.user_id)
    video_intent = route_video_intent(message, explicit=req.image_mode == "video_generate")
    if video_intent.generate and not sources:
        return await _handle_direct_video_chat(req, session, settings, history)
    intent = route_image_intent(
        message,
        has_attachments=bool(sources),
        explicit_mode=req.image_mode if req.image_mode != "video_generate" else "chat",
    )
    if intent.route in ("image_generate", "image_edit"):
        return await _handle_direct_image_chat(
            req, session, settings, history, intent.route, sources, input_attachment
        )

    if session.get("character_id"):
        try:
            turn = await _character_turn_inputs(
                session=session,
                user_id=req.user_id,
                settings=settings,
                history=history,
                message=message,
            )
            raw_reply = await asyncio.to_thread(
                character_runtime.run_character_crew,
                character=turn["character"],
                history=history,
                latest_message=message,
                model=turn["model"],
                character_context=turn["character_context"],
                application_guidance=turn["application_guidance"],
                workflow_instruction=turn["workflow_instruction"],
                evidence=turn["evidence"],
                external_facts_unverified=turn["external_facts_unverified"],
                image_instruction=IMAGE_TOOL_INSTRUCTIONS if req.allow_image_generation else "",
                scene_summary=turn["scene_summary"],
                temperature=session.get("temperature", 0.9),
                max_output_tokens=session.get("max_output_tokens", -1),
                response_length_instruction=_response_length_instruction(
                    int(session.get("max_output_tokens", -1))
                ),
            )
        except ToolRouterUnavailableError as exc:
            print(f"[api/character] tool router unavailable: {exc}")
            raise HTTPException(
                status_code=503,
                detail="This character needs an installed tool-calling router for that request.",
            ) from exc
        except character_runtime.CrewAIUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[api/character] local crew failed: {type(exc).__name__}")
            raise HTTPException(
                status_code=502, detail="the local character runtime is unavailable"
            ) from exc
        if turn["model_warning"]:
            print(f"[api/character] {turn['model_warning']}")
        for warning in turn["tool_warnings"]:
            print(f"[api/character] tool warning: {warning}")
        persisted = await _persist_character_reply(
            req=req,
            character=turn["character"],
            history=history,
            message=message,
            raw_reply=raw_reply,
            input_attachment=input_attachment,
            chat_model=turn["model"],
        )
        title, memory_changed = await _extract_character_metadata(
            req=req,
            character=turn["character"],
            message=message,
            reply=persisted["reply"],
            chat_model=turn["model"],
            is_first_turn=persisted["is_first_turn"],
            previous_scene_summary=turn["scene_summary"],
        )
        return ChatResponse(
            reply=persisted["reply"],
            backend=f"local:{turn['model']}:crewai",
            model=turn["model"],
            image=persisted["image"],
            image_error=persisted["image_error"],
            title=title,
            character_id=turn["character"]["id"],
            character_name=turn["character"]["name"],
            memory_changed=memory_changed,
        )

    system_prompt, workflow_model = await _prepare_workflow_prompt(
        session, settings, message, history, req.context or ""
    )
    if req.allow_image_generation:
        system_prompt = add_image_tool_instructions(system_prompt)
    chat_model = workflow_model
    internet_enabled = _internet_enabled_for_session(session, settings)

    try:
        if internet_enabled:
            reply, tool_warnings = await call_local_with_internet_tools(
                history,
                message,
                system_prompt,
                chat_model,
                settings.get("mcp_servers", []),
                settings.get("tool_router_model", settings_store.DEFAULT_TOOL_ROUTER_MODEL),
                temperature=session.get("temperature", 0.9),
                max_output_tokens=session.get("max_output_tokens", -1),
            )
            for warning in tool_warnings:
                print(f"[api/chat] {warning}")
            reply = reply.strip()
        else:
            reply = (
                await asyncio.to_thread(
                    _call_local,
                    history,
                    message,
                    system_prompt,
                    chat_model,
                    temperature=session.get("temperature", 0.9),
                    max_output_tokens=session.get("max_output_tokens", -1),
                )
            ).strip()
    except ToolRouterUnavailableError as e:
        print(f"[api/chat] tool router unavailable: {e}")
        raise HTTPException(
            status_code=503,
            detail="This model cannot call tools and the configured tool router is unavailable.",
        ) from e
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
                    req.user_id,
                    image_prompt,
                    image_model,
                    req.session_id,
                    prompt_kind="image_scene",
                    operation="chat_visual",
                    use_visual_reference=True,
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
        chat_store.recent_turns(req.session_id, limit=_history_limit_for(session)),
        settings_store.get_assistant_settings(),
    )
    sources, input_attachment = await _prepare_chat_attachments(req.attachments, req.user_id)
    video_intent = route_video_intent(message, explicit=req.image_mode == "video_generate")
    if video_intent.generate and not sources:
        async def direct_video_stream():
            yield f"data: {json.dumps({'status': 'Generating video…'})}\n\n"
            try:
                result = await _handle_direct_video_chat(req, session, settings, history)
                yield f"data: {json.dumps({'done': True, **result.model_dump()})}\n\n"
            except HTTPException as exc:
                yield f"data: {json.dumps({'error': str(exc.detail)})}\n\n"

        return StreamingResponse(direct_video_stream(), media_type="text/event-stream")
    intent = route_image_intent(
        message,
        has_attachments=bool(sources),
        explicit_mode=req.image_mode if req.image_mode != "video_generate" else "chat",
    )
    if intent.route in ("image_generate", "image_edit"):
        async def direct_stream():
            yield f"data: {json.dumps({'status': 'Generating image…' if intent.route == 'image_generate' else 'Editing image…'})}\n\n"
            try:
                result = await _handle_direct_image_chat(
                    req, session, settings, history, intent.route, sources, input_attachment
                )
                yield f"data: {json.dumps({'done': True, **result.model_dump()})}\n\n"
            except HTTPException as exc:
                yield f"data: {json.dumps({'error': str(exc.detail)})}\n\n"

        return StreamingResponse(direct_stream(), media_type="text/event-stream")

    if session.get("character_id"):
        async def character_event_stream():
            status_updates: asyncio.Queue[str] = asyncio.Queue()

            async def report_status(status: str) -> None:
                await status_updates.put(status)

            try:
                turn_task = asyncio.create_task(
                    _character_turn_inputs(
                        session=session,
                        user_id=req.user_id,
                        settings=settings,
                        history=history,
                        message=message,
                        on_status=report_status,
                    )
                )
                while not turn_task.done():
                    try:
                        status = await asyncio.wait_for(status_updates.get(), timeout=0.2)
                    except TimeoutError:
                        continue
                    yield f"data: {json.dumps({'status': status})}\n\n"
                while not status_updates.empty():
                    yield f"data: {json.dumps({'status': status_updates.get_nowait()})}\n\n"
                turn = await turn_task
            except ToolRouterUnavailableError as exc:
                print(f"[api/character/stream] tool router unavailable: {exc}")
                yield f"data: {json.dumps({'error': 'This character needs an installed tool-calling router for that request.'})}\n\n"
                return
            except HTTPException as exc:
                yield f"data: {json.dumps({'error': str(exc.detail)})}\n\n"
                return
            except Exception as exc:
                print(f"[api/character/stream] turn setup failed: {type(exc).__name__}")
                yield f"data: {json.dumps({'error': 'character turn setup failed'})}\n\n"
                return

            if turn["model_warning"]:
                yield f"data: {json.dumps({'status': turn['model_warning']})}\n\n"
            for warning in turn["tool_warnings"]:
                print(f"[api/character/stream] tool warning: {warning}")
            character_status = f"Responding as {turn['character']['name']}…"
            yield f"data: {json.dumps({'status': character_status})}\n\n"

            token_updates: asyncio.Queue[str] = asyncio.Queue()
            loop = asyncio.get_running_loop()
            streamed_tokens: list[str] = []

            def receive_token(piece: str) -> None:
                if req.allow_image_generation:
                    return
                loop.call_soon_threadsafe(token_updates.put_nowait, piece)

            crew_task = asyncio.create_task(
                asyncio.to_thread(
                    character_runtime.run_character_crew,
                    character=turn["character"],
                    history=history,
                    latest_message=message,
                    model=turn["model"],
                    character_context=turn["character_context"],
                    application_guidance=turn["application_guidance"],
                    workflow_instruction=turn["workflow_instruction"],
                    evidence=turn["evidence"],
                    external_facts_unverified=turn["external_facts_unverified"],
                    image_instruction=IMAGE_TOOL_INSTRUCTIONS if req.allow_image_generation else "",
                    scene_summary=turn["scene_summary"],
                    temperature=session.get("temperature", 0.9),
                    max_output_tokens=session.get("max_output_tokens", -1),
                    response_length_instruction=_response_length_instruction(
                        int(session.get("max_output_tokens", -1))
                    ),
                    on_token=receive_token,
                )
            )
            try:
                while not crew_task.done():
                    try:
                        piece = await asyncio.wait_for(token_updates.get(), timeout=0.1)
                    except TimeoutError:
                        continue
                    streamed_tokens.append(piece)
                    yield f"data: {json.dumps({'token': piece})}\n\n"
                while not token_updates.empty():
                    piece = token_updates.get_nowait()
                    streamed_tokens.append(piece)
                    yield f"data: {json.dumps({'token': piece})}\n\n"
                raw_reply = await crew_task
            except character_runtime.CrewAIUnavailableError as exc:
                yield f"data: {json.dumps({'error': str(exc)})}\n\n"
                return
            except Exception as exc:
                print(f"[api/character/stream] local crew failed: {type(exc).__name__}")
                yield f"data: {json.dumps({'error': 'the local character runtime is unavailable'})}\n\n"
                return

            if req.allow_image_generation:
                yield f"data: {json.dumps({'status': 'Finishing the character reply…'})}\n\n"
            persisted = await _persist_character_reply(
                req=req,
                character=turn["character"],
                history=history,
                message=message,
                raw_reply=raw_reply,
                input_attachment=input_attachment,
                chat_model=turn["model"],
            )
            if req.allow_image_generation or not streamed_tokens:
                yield f"data: {json.dumps({'token': persisted['reply']})}\n\n"

            response_payload = {
                "response_done": True,
                "reply": persisted["reply"],
                "model": turn["model"],
                "backend": f"local:{turn['model']}:crewai",
                "title": None,
                "mode": "chat",
                "character_id": turn["character"]["id"],
                "character_name": turn["character"]["name"],
            }
            if persisted["image"] is not None:
                response_payload["image"] = persisted["image"].model_dump()
            if persisted["image_error"]:
                response_payload["image_error"] = persisted["image_error"]
            yield f"data: {json.dumps(response_payload)}\n\n"
            yield f"data: {json.dumps({'status': 'Saving character memory…'})}\n\n"

            title, memory_changed = await _extract_character_metadata(
                req=req,
                character=turn["character"],
                message=message,
                reply=persisted["reply"],
                chat_model=turn["model"],
                is_first_turn=persisted["is_first_turn"],
                previous_scene_summary=turn["scene_summary"],
            )
            done_payload = {
                **response_payload,
                "done": True,
                "response_done": True,
                "title": title,
                "memory_changed": memory_changed,
            }
            yield f"data: {json.dumps(done_payload)}\n\n"

        return StreamingResponse(character_event_stream(), media_type="text/event-stream")

    system_prompt, workflow_model = await _prepare_workflow_prompt(
        session, settings, message, history, req.context or ""
    )
    if req.allow_image_generation:
        system_prompt = add_image_tool_instructions(system_prompt)
    chat_model = workflow_model
    internet_enabled = _internet_enabled_for_session(session, settings)

    async def event_stream():
        if internet_enabled:
            status_updates: asyncio.Queue[str] = asyncio.Queue()

            async def report_status(status: str) -> None:
                await status_updates.put(status)

            tool_task = asyncio.create_task(
                call_local_with_internet_tools(
                    history,
                    message,
                    system_prompt,
                    chat_model,
                    settings.get("mcp_servers", []),
                    settings.get("tool_router_model", settings_store.DEFAULT_TOOL_ROUTER_MODEL),
                    report_status,
                    temperature=session.get("temperature", 0.9),
                    max_output_tokens=session.get("max_output_tokens", -1),
                )
            )
            try:
                while not tool_task.done():
                    try:
                        status = await asyncio.wait_for(status_updates.get(), timeout=0.2)
                    except TimeoutError:
                        continue
                    yield f"data: {json.dumps({'status': status})}\n\n"
                while not status_updates.empty():
                    yield f"data: {json.dumps({'status': status_updates.get_nowait()})}\n\n"
                reply, tool_warnings = await tool_task
                for warning in tool_warnings:
                    print(f"[api/chat/stream] {warning}")
                reply = reply.strip()
            except ToolRouterUnavailableError as exc:
                print(f"[api/chat/stream] tool router unavailable: {exc}")
                yield f"data: {json.dumps({'error': 'This model cannot call tools and the configured tool router is unavailable.'})}\n\n"
                return
            except Exception as exc:
                print(f"[api/chat/stream] local tool loop failed: {exc}")
                yield f"data: {json.dumps({'error': 'internet-enabled chat failed, try again in a sec'})}\n\n"
                return
            if not reply:
                yield f"data: {json.dumps({'error': 'chat backend returned an empty reply'})}\n\n"
                return
            yield f"data: {json.dumps({'token': reply})}\n\n"
            is_first_turn = not history
            await chat_store.append_turn(
                req.session_id,
                "USER",
                message,
                input_attachment.model_dump() if input_attachment else None,
            )
            await chat_store.append_turn(req.session_id, "CHATBOT", reply)
            title = None
            if is_first_turn:
                title = await asyncio.to_thread(generate_title, message, reply, chat_model)
                if title:
                    await chat_store.update_session_metadata(req.session_id, req.user_id, title=title)
            yield f"data: {json.dumps({'done': True, 'reply': reply, 'model': chat_model, 'backend': f'local:{chat_model}', 'title': title, 'mode': 'chat', 'image': None, 'image_error': None})}\n\n"
            return

        # stream_local blocks on network reads, so it runs in its own thread
        # and hands chunks back across a plain queue.Queue.
        chunks: queue.Queue = queue.Queue()
        DONE = object()

        def produce():
            try:
                for piece in stream_local(
                    history,
                    message,
                    system_prompt,
                    chat_model,
                    temperature=session.get("temperature", 0.9),
                    max_output_tokens=session.get("max_output_tokens", -1),
                ):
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
                        req.user_id,
                        image_prompt,
                        image_model,
                        req.session_id,
                        prompt_kind="image_scene",
                        operation="chat_visual",
                        use_visual_reference=True,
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

    try:
        job_id, warning = await asyncio.gather(
            asyncio.to_thread(
                image_models.start_job,
                prompt,
                req.user_id,
                req.model,
                req.width,
                req.height,
                enhance=req.enhance,
                loras=[item.model_dump() for item in req.loras],
                negative_prompt=req.negative_prompt,
            ),
            _vram_warning("image", req.model),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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


def _queue_job_response(job: dict) -> DownloadQueueJobResponse:
    """Project an internal job row into the stable user-facing queue shape."""
    kind = str(job.get("kind") or "job")
    model = job.get("model")
    display_name = str(job.get("display_name") or model or kind.replace("_", " ").title())
    source = job.get("source_label")
    if not isinstance(source, str) or not source.strip():
        if kind == "library_move":
            source = "Jinx Library"
        elif kind == "model_asset_move":
            source = "Model Library"
        else:
            source = "Local model registry"
    license_label = job.get("license_label")
    if not isinstance(license_label, str) or not license_label.strip():
        license_label = None
    status = str(job.get("status") or job_states.ERROR)
    if status not in {"queued", "running", "paused", "done", "error", "cancelled", "interrupted"}:
        status = job_states.ERROR
    resumable = bool(job.get("resumable"))
    active = status in job_states.ACTIVE_STATUSES
    retryable = resumable and status in {job_states.ERROR, job_states.CANCELLED, job_states.INTERRUPTED}
    return DownloadQueueJobResponse(
        id=str(job["id"]),
        kind=kind,
        model=str(model) if isinstance(model, str) else None,
        display_name=display_name,
        source=source.strip(),
        license=license_label.strip() if license_label else None,
        status=status,
        progress=job.get("progress"),
        bytes_done=int(job.get("bytes_done") or 0),
        bytes_total=int(job["bytes_total"]) if isinstance(job.get("bytes_total"), int) else None,
        speed_bps=float(job["speed_bps"]) if isinstance(job.get("speed_bps"), int | float) else None,
        eta_seconds=float(job["eta_seconds"]) if isinstance(job.get("eta_seconds"), int | float) else None,
        status_text=job.get("status_text"),
        error=job.get("error"),
        resumable=resumable,
        can_pause=resumable and active,
        can_resume=resumable and status in {job_states.PAUSED, job_states.INTERRUPTED},
        can_cancel=active or status == job_states.PAUSED,
        can_retry=retryable,
        can_remove=status in job_states.TERMINAL_STATUSES,
        created_at=str(job["created_at"]),
        updated_at=str(job["updated_at"]),
    )


@app.get("/jobs/queue", response_model=DownloadQueueResponse)
async def download_queue(
    user_id: str = "local",
    x_internal_secret: str | None = Header(default=None),
):
    """Return the durable transfer queue and updater activity counts."""
    _require_internal_secret(x_internal_secret)
    owner = user_id.strip() or "local"
    jobs, counts = await asyncio.gather(
        asyncio.to_thread(db.list_queue_jobs, owner),
        asyncio.to_thread(db.job_activity_counts, owner),
    )
    return DownloadQueueResponse(
        jobs=[_queue_job_response(job) for job in jobs],
        active_job_count=counts["active_jobs"],
        active_transfer_count=counts["active_transfers"],
    )


@app.post("/jobs/{job_id}/pause", response_model=JobActionResponse)
async def pause_job(job_id: str, user_id: str = "local", x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    job = await asyncio.to_thread(db.get_job, job_id, user_id.strip() or "local")
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if not job.get("resumable"):
        raise HTTPException(status_code=409, detail="this job cannot be paused")
    if job.get("status") not in {job_states.QUEUED, job_states.RUNNING, job_states.PAUSED}:
        raise HTTPException(status_code=409, detail="job cannot be paused in its current state")
    status = await asyncio.to_thread(db.request_job_pause, job_id, user_id.strip() or "local")
    return JobActionResponse(ok=status in {job_states.QUEUED, job_states.RUNNING, job_states.PAUSED}, status=status or job_states.ERROR)


async def _requeue_transfer(job_id: str, user_id: str, *, retry: bool) -> JobActionResponse:
    owner = user_id.strip() or "local"
    job = await asyncio.to_thread(db.get_job, job_id, owner)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    allowed = (
        {job_states.PAUSED, job_states.INTERRUPTED}
        if not retry
        else {job_states.ERROR, job_states.CANCELLED, job_states.INTERRUPTED}
    )
    if not job.get("resumable") or job.get("status") not in allowed:
        action = "retried" if retry else "resumed"
        raise HTTPException(status_code=409, detail=f"job cannot be {action}")
    updated = await asyncio.to_thread(db.requeue_job, job_id, owner)
    if updated is None:
        raise HTTPException(status_code=409, detail="job could not be requeued")
    resumed = await asyncio.to_thread(job_runner.resume_transfer, updated)
    if resumed is None:
        await asyncio.to_thread(db.mark_job_finished, job_id, job_states.ERROR, error="job cannot be resumed")
        raise HTTPException(status_code=409, detail="job cannot be resumed")
    return JobActionResponse(ok=True, status=job_states.QUEUED)


@app.post("/jobs/{job_id}/resume", response_model=JobActionResponse)
async def resume_job(job_id: str, user_id: str = "local", x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return await _requeue_transfer(job_id, user_id, retry=False)


@app.post("/jobs/{job_id}/retry", response_model=JobActionResponse)
async def retry_job(job_id: str, user_id: str = "local", x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    return await _requeue_transfer(job_id, user_id, retry=True)


@app.delete("/jobs/{job_id}", response_model=JobActionResponse)
async def remove_job(job_id: str, user_id: str = "local", x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)
    owner = user_id.strip() or "local"
    job = await asyncio.to_thread(db.get_job, job_id, owner)
    if job is None:
        raise HTTPException(status_code=404, detail="unknown job")
    if job.get("status") not in job_states.TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="active jobs cannot be removed")
    deleted = await asyncio.to_thread(db.delete_job, job_id, owner)
    return JobActionResponse(ok=deleted, status="removed" if deleted else str(job.get("status")))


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
    return JobCancelResponse(ok=status in job_states.ACTIVE_STATUSES or status == job_states.PAUSED)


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
        asyncio.to_thread(
            video_models.start_job, prompt, req.user_id, req.model, start_image_bytes, enhance=req.enhance,
            negative_prompt=req.negative_prompt,
        ),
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
            video_models.start_chain_job, prompt, req.user_id, num_clips, start_image_bytes, t2v_key, i2v_key,
            enhance=req.enhance, negative_prompt=req.negative_prompt,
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

    media_type = "image/png" if generation["kind"] == "image" else "video/mp4"
    try:
        path = artifacts.path_for(generation["kind"], generation["file_name"])
    except storage.StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not path.exists():
        raise HTTPException(status_code=404, detail="result file missing")
    return FileResponse(path, media_type=media_type, filename=generation["file_name"])


def _remove_archive_file(generation: dict) -> None:
    try:
        path = artifacts.path_for(generation["kind"], generation["file_name"])
    except storage.StorageError:
        return
    path.unlink(missing_ok=True)
    if storage.desktop_mode():
        try:
            artifacts.metadata_path(str(generation["id"])).unlink(missing_ok=True)
        except storage.StorageError:
            pass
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


@app.delete("/archive")
async def archive_delete_all(user_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    generations = await asyncio.to_thread(db.delete_all_generations, user_id)
    for generation in generations:
        _remove_archive_file(generation)
    return {"ok": True, "deleted_count": len(generations)}


@app.delete("/archive/{gen_id}")
async def archive_delete(gen_id: str, user_id: str, x_internal_secret: str | None = Header(default=None)):
    _require_internal_secret(x_internal_secret)

    generation = await asyncio.to_thread(db.delete_generation, gen_id, user_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="unknown generation")

    _remove_archive_file(generation)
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
    ARCHITECTURE.md, "Resource policy"), not a real admission check."""
    # These two bounded local reads are advisory-only and complete before a
    # generation job is submitted.
    models = models_download.list_models(kind)
    snapshot = system_health.get_health_snapshot()
    profile = next((m for m in models if m["key"] == model_key), None)
    required_gb = profile.get("size_gb") if profile else None
    if not required_gb:
        return None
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
