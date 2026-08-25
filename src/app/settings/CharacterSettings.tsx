"use client";

import {
  Archive,
  ArchiveRestore,
  BookOpen,
  Bot,
  Brain,
  Camera,
  Pencil,
  Plus,
  Save,
  Star,
  Trash2,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Cropper, { type Area } from "react-easy-crop";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import { LoraStackPicker } from "@/components/LoraStackPicker";
import { Badge } from "@/components/ui/badge";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { loadChatContext } from "@/lib/chat-storage";
import { characterAvatarUrl } from "@/lib/character-avatar";
import { cropImageToBlob } from "@/lib/crop-image";
import type { CharacterInfo, CharacterNote, ImageLoraInfo, LoraSelection, McpServerConfig, ModelInfo } from "@/lib/api";
import { cn } from "@/lib/utils";

interface CharacterDraft {
  name: string;
  role: string;
  goal: string;
  backstory: string;
  style_instructions: string;
  model_override: string | null;
  allow_web_search: boolean;
  allow_web_fetch: boolean;
  allowed_mcp_urls: string[];
  lora_defaults: Record<string, LoraSelection[]>;
}

interface NoteDraft {
  id: string | null;
  type: "memory" | "lore";
  title: string;
  keywords: string;
  content: string;
}

const EMPTY_CHARACTER: CharacterDraft = {
  name: "",
  role: "",
  goal: "",
  backstory: "",
  style_instructions: "",
  model_override: null,
  allow_web_search: false,
  allow_web_fetch: false,
  allowed_mcp_urls: [],
  lora_defaults: {},
};

const EMPTY_NOTE: NoteDraft = {
  id: null,
  type: "memory",
  title: "",
  keywords: "",
  content: "",
};

const MAX_AVATAR_BYTES = 5 * 1024 * 1024;
const AVATAR_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);

function characterDraft(character: CharacterInfo | null): CharacterDraft {
  if (!character) return { ...EMPTY_CHARACTER, allowed_mcp_urls: [], lora_defaults: {} };
  return {
    name: character.name,
    role: character.role,
    goal: character.goal,
    backstory: character.backstory,
    style_instructions: character.style_instructions,
    model_override: character.model_override,
    allow_web_search: character.allow_web_search,
    allow_web_fetch: character.allow_web_fetch,
    allowed_mcp_urls: [...character.allowed_mcp_urls],
    lora_defaults: Object.fromEntries(
      Object.entries(character.lora_defaults ?? {}).map(([family, stack]) => [
        family,
        stack.map((item) => ({ ...item })),
      ]),
    ),
  };
}

function canonicalMcpUrl(value: string) {
  try {
    const parsed = new URL(value);
    const path = parsed.pathname.replace(/\/+$/, "") || "/";
    return `${parsed.protocol.toLowerCase()}//${parsed.host.toLowerCase()}${path}${parsed.search}`;
  } catch {
    return value.trim();
  }
}

async function readResponse(response: Response) {
  const data = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (!response.ok) {
    const message = typeof data.error === "string" ? data.error : "character request failed";
    throw new Error(message);
  }
  return data;
}

export function CharacterSettings({
  initialCharacters,
  initialDefaultCharacterId,
  charactersAvailable,
  installedChatModels,
  imageModels,
  imageLoras,
  mcpServers,
  assistantName,
}: {
  initialCharacters: CharacterInfo[];
  initialDefaultCharacterId: string | null;
  charactersAvailable: boolean;
  installedChatModels: ModelInfo[];
  imageModels: ModelInfo[];
  imageLoras: ImageLoraInfo[];
  mcpServers: McpServerConfig[];
  assistantName: string;
}) {
  const [characters, setCharacters] = useState(initialCharacters);
  const [defaultCharacterId, setDefaultCharacterId] = useState(initialDefaultCharacterId);
  const [selectedId, setSelectedId] = useState<string | null>(initialCharacters[0]?.id ?? null);
  const selected = characters.find((character) => character.id === selectedId) ?? null;
  const [draft, setDraft] = useState<CharacterDraft>(() => characterDraft(selected));
  const [creating, setCreating] = useState(initialCharacters.length === 0);
  const [notes, setNotes] = useState<CharacterNote[] | null>(selected ? null : []);
  const [noteDraft, setNoteDraft] = useState<NoteDraft | null>(null);
  const [noteToDelete, setNoteToDelete] = useState<CharacterNote | null>(null);
  const [archivePending, setArchivePending] = useState(false);
  const [avatarPending, setAvatarPending] = useState(false);
  const [cropFile, setCropFile] = useState<{ file: File; objectUrl: string } | null>(null);
  const [crop, setCrop] = useState({ x: 0, y: 0 });
  const [zoom, setZoom] = useState(1);
  const [croppedAreaPixels, setCroppedAreaPixels] = useState<Area | null>(null);
  const [cropSaving, setCropSaving] = useState(false);
  const [archiveConfirmOpen, setArchiveConfirmOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [notesPending, setNotesPending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const avatarInputRef = useRef<HTMLInputElement>(null);

  const installedModelKeys = useMemo(
    () => new Set(installedChatModels.filter((model) => model.installed).map((model) => model.key)),
    [installedChatModels],
  );
  const configuredMcpUrls = useMemo(
    () => new Set(mcpServers.map((server) => canonicalMcpUrl(server.url)).filter(Boolean)),
    [mcpServers],
  );
  const revokedMcpUrls = draft.allowed_mcp_urls.filter((url) => !configuredMcpUrls.has(url));
  const missingModel = Boolean(draft.model_override && !installedModelKeys.has(draft.model_override));
  const loraFamilies = useMemo(() => {
    const seen = new Set<string>();
    const families: { family: string; modelKey: string }[] = [];
    for (const model of imageModels) {
      if (!model.installed || !model.lora_family || seen.has(model.lora_family)) continue;
      seen.add(model.lora_family);
      families.push({ family: model.lora_family, modelKey: model.key });
    }
    return families;
  }, [imageModels]);

  useEffect(() => {
    if (!selectedId || creating) return;
    let cancelled = false;
    void fetch(`/api/characters/${encodeURIComponent(selectedId)}/notes`)
      .then(readResponse)
      .then((data) => {
        if (!cancelled) setNotes(Array.isArray(data.notes) ? (data.notes as CharacterNote[]) : []);
      })
      .catch((cause) => {
        if (!cancelled) {
          setNotes([]);
          setError(cause instanceof Error ? cause.message : "couldn’t load character notes");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [creating, selectedId]);

  function chooseCharacter(character: CharacterInfo) {
    setSelectedId(character.id);
    setCreating(false);
    setDraft(characterDraft(character));
    setNotes(null);
    setError(null);
    setMessage(null);
  }

  function beginCreate() {
    setSelectedId(null);
    setCreating(true);
    setDraft(characterDraft(null));
    setNotes([]);
    setError(null);
    setMessage(null);
  }

  function updateCharacterInList(character: CharacterInfo) {
    setCharacters((current) => {
      const exists = current.some((item) => item.id === character.id);
      return exists
        ? current.map((item) => (item.id === character.id ? character : item))
        : [character, ...current];
    });
  }

  async function saveCharacter() {
    if (!draft.name.trim() || !draft.role.trim() || !draft.goal.trim()) {
      setError("Name, role, and goal are required.");
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const payload: Record<string, unknown> = { ...draft };
      if (!creating && selected && draft.model_override === selected.model_override) {
        delete payload.model_override;
      }
      const response = await fetch(
        creating ? "/api/characters" : `/api/characters/${encodeURIComponent(selected?.id ?? "")}`,
        {
          method: creating ? "POST" : "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
      );
      const data = (await readResponse(response)) as unknown as CharacterInfo;
      updateCharacterInList(data);
      setSelectedId(data.id);
      setCreating(false);
      setDraft(characterDraft(data));
      if (creating) setNotes(null);
      setMessage(creating ? "Character created." : "Character changes saved.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t save the character");
    } finally {
      setPending(false);
    }
  }

  async function setAsDefault(characterId: string | null) {
    setPending(true);
    setError(null);
    try {
      const response = await fetch("/api/characters/default", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ characterId }),
      });
      const data = await readResponse(response);
      setDefaultCharacterId(typeof data.character_id === "string" ? data.character_id : null);
      setMessage(characterId ? "New web chats will start with this character." : "New web chats will start without a character.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t update the default character");
    } finally {
      setPending(false);
    }
  }

  async function changeArchived() {
    if (!selected) return;
    setArchivePending(true);
    setError(null);
    try {
      const archived = selected.archived_at === null;
      const response = await fetch(
        `/api/characters/${encodeURIComponent(selected.id)}/${archived ? "archive" : "restore"}`,
        { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" },
      );
      const data = (await readResponse(response)) as unknown as CharacterInfo;
      updateCharacterInList(data);
      setDraft(characterDraft(data));
      if (archived && defaultCharacterId === data.id) setDefaultCharacterId(null);
      setMessage(
        archived
          ? "Character archived. Existing chats can still use it."
          : "Character restored and available for new chats.",
      );
      setArchiveConfirmOpen(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t update the character");
    } finally {
      setArchivePending(false);
    }
  }

  async function importSavedContext() {
    const context = loadChatContext();
    if (!context.persona.trim() && context.memories.length === 0 && context.lore.length === 0) {
      setError("No saved browser Context was found to import.");
      return;
    }
    setPending(true);
    setError(null);
    setMessage(null);
    try {
      const response = await fetch("/api/characters/import-context", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          assistant_name: assistantName,
          persona: context.persona,
          memories: context.memories,
          lore: context.lore,
        }),
      });
      const result = await readResponse(response);
      const imported = result.character as unknown as CharacterInfo;
      updateCharacterInList(imported);
      setDefaultCharacterId(imported.id);
      setSelectedId(imported.id);
      setCreating(false);
      setDraft(characterDraft(imported));
      setNotes(null);
      try {
        const notesResponse = await fetch(`/api/characters/${encodeURIComponent(imported.id)}/notes`);
        const notesData = await readResponse(notesResponse);
        setNotes(Array.isArray(notesData.notes) ? (notesData.notes as CharacterNote[]) : []);
      } catch {
        setNotes([]);
      }
      setMessage(
        result.created === true
          ? "Saved Context imported. The original browser data was kept."
          : "This Context was already imported; the existing character was refreshed.",
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t import saved Context");
    } finally {
      setPending(false);
    }
  }

  async function uploadAvatar(data: Blob, contentType: string) {
    if (!selected || creating) return;
    setAvatarPending(true);
    setError(null);
    setMessage(null);
    try {
      const response = await fetch(`/api/characters/${encodeURIComponent(selected.id)}/avatar`, {
        method: "PUT",
        headers: { "Content-Type": contentType },
        body: data,
      });
      const character = (await readResponse(response)) as unknown as CharacterInfo;
      updateCharacterInList(character);
      setMessage("Profile picture updated.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t update the profile picture");
    } finally {
      setAvatarPending(false);
    }
  }

  function pickAvatarFile(file: File) {
    if (!AVATAR_TYPES.has(file.type)) {
      setError("Choose a JPEG, PNG, or WebP profile picture.");
      return;
    }
    if (file.size > MAX_AVATAR_BYTES) {
      setError("Profile pictures must be 5 MB or smaller.");
      return;
    }
    setError(null);
    setCrop({ x: 0, y: 0 });
    setZoom(1);
    setCroppedAreaPixels(null);
    setCropFile({ file, objectUrl: URL.createObjectURL(file) });
  }

  function closeCropDialog() {
    if (cropFile) URL.revokeObjectURL(cropFile.objectUrl);
    setCropFile(null);
    setCroppedAreaPixels(null);
  }

  const onCropComplete = useCallback((_croppedArea: Area, pixels: Area) => {
    setCroppedAreaPixels(pixels);
  }, []);

  async function saveCroppedAvatar() {
    if (!cropFile || !croppedAreaPixels) return;
    setCropSaving(true);
    setError(null);
    try {
      const blob = await cropImageToBlob(cropFile.objectUrl, croppedAreaPixels);
      await uploadAvatar(blob, "image/webp");
      closeCropDialog();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t crop the profile picture");
    } finally {
      setCropSaving(false);
    }
  }

  async function removeAvatar() {
    if (!selected || creating) return;
    setAvatarPending(true);
    setError(null);
    setMessage(null);
    try {
      const response = await fetch(`/api/characters/${encodeURIComponent(selected.id)}/avatar`, {
        method: "DELETE",
      });
      const data = (await readResponse(response)) as unknown as CharacterInfo;
      updateCharacterInList(data);
      setMessage("Profile picture removed.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t remove the profile picture");
    } finally {
      setAvatarPending(false);
    }
  }

  async function saveNote() {
    if (!selected || !noteDraft || !noteDraft.content.trim()) return;
    setNotesPending(true);
    setError(null);
    try {
      const editing = Boolean(noteDraft.id);
      const response = await fetch(
        editing
          ? `/api/characters/${encodeURIComponent(selected.id)}/notes/${encodeURIComponent(noteDraft.id ?? "")}`
          : `/api/characters/${encodeURIComponent(selected.id)}/notes`,
        {
          method: editing ? "PATCH" : "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ...(!editing ? { type: noteDraft.type } : {}),
            title: noteDraft.title,
            keywords: noteDraft.keywords,
            content: noteDraft.content,
          }),
        },
      );
      const savedNote = (await readResponse(response)) as unknown as CharacterNote;
      setNotes((current) => {
        const values = current ?? [];
        return editing
          ? values.map((note) => (note.id === savedNote.id ? savedNote : note))
          : [...values, savedNote];
      });
      setNoteDraft(null);
      setMessage(editing ? "Note updated." : "Note added.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t save the note");
    } finally {
      setNotesPending(false);
    }
  }

  async function deleteNote() {
    if (!selected || !noteToDelete) return;
    setNotesPending(true);
    setError(null);
    try {
      const response = await fetch(
        `/api/characters/${encodeURIComponent(selected.id)}/notes/${encodeURIComponent(noteToDelete.id)}`,
        { method: "DELETE" },
      );
      await readResponse(response);
      setNotes((current) => (current ?? []).filter((note) => note.id !== noteToDelete.id));
      setNoteToDelete(null);
      setMessage("Note removed.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "couldn’t remove the note");
    } finally {
      setNotesPending(false);
    }
  }

  if (!charactersAvailable) {
    return (
      <p role="alert" className="rounded-xl border border-destructive/30 bg-destructive/5 px-5 py-4 text-sm text-destructive">
        Characters are unavailable. Check that the local API is running, then refresh Settings.
      </p>
    );
  }

  return (
    <div className="space-y-6">
      <input
        ref={avatarInputRef}
        type="file"
        accept="image/jpeg,image/png,image/webp"
        className="sr-only"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.currentTarget.value = "";
          if (file) pickAvatarFile(file);
        }}
      />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-lg font-semibold tracking-[-0.02em]">Character agents</h3>
          <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
            Give a local chat a stable role, voice, approved tools, and reviewable long-term memory.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" size="sm" disabled={pending} onClick={() => void importSavedContext()}>
            <Upload /> Import saved Context
          </Button>
          <Button type="button" size="sm" disabled={pending} onClick={beginCreate}>
            <Plus /> New character
          </Button>
        </div>
      </div>

      {(error || message) && (
        <p role={error ? "alert" : "status"} className={cn("rounded-lg border px-4 py-3 text-sm", error ? "border-destructive/30 text-destructive" : "text-muted-foreground")}>
          {error ?? message}
        </p>
      )}

      <div className="grid min-h-[30rem] overflow-hidden rounded-xl border lg:grid-cols-[15rem_minmax(0,1fr)]">
        <aside className="border-b bg-muted/20 p-3 lg:border-b-0 lg:border-r" aria-label="Characters">
          <div className="space-y-1">
            {creating && (
              <button
                type="button"
                aria-current="true"
                className="flex w-full items-center gap-2 rounded-lg bg-background px-3 py-2.5 text-left text-sm text-foreground shadow-sm"
              >
                <Plus className="size-4 shrink-0" />
                <span>New character</span>
              </button>
            )}
            {characters.map((character) => (
              <button
                key={character.id}
                type="button"
                onClick={() => chooseCharacter(character)}
                aria-current={!creating && selectedId === character.id ? "true" : undefined}
                className={cn(
                  "flex w-full items-center gap-2 rounded-lg px-3 py-2.5 text-left text-sm transition-colors",
                  !creating && selectedId === character.id ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:bg-background/70",
                )}
              >
                <Avatar size="sm">
                  {character.avatar_updated_at && (
                    <AvatarImage
                      src={characterAvatarUrl(character.id, character.avatar_updated_at)}
                      alt=""
                    />
                  )}
                  <AvatarFallback><Bot className="size-3" /></AvatarFallback>
                </Avatar>
                <span className="min-w-0 flex-1 truncate">{character.name}</span>
                {defaultCharacterId === character.id && <Star aria-label="Default character" className="size-3.5 shrink-0 fill-current" />}
                {character.archived_at && <Archive aria-label="Archived" className="size-3.5 shrink-0" />}
              </button>
            ))}
          </div>
        </aside>

        <div className="min-w-0 space-y-8 p-5 sm:p-7">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h4 className="text-base font-semibold">{creating ? "Create a character" : selected?.name ?? "Character"}</h4>
              <p className="mt-1 text-sm text-muted-foreground">
                {selected?.archived_at ? "Archived; existing chats still work." : "Profile edits apply from the next turn."}
              </p>
            </div>
            {!creating && selected && (
              <div className="flex flex-wrap gap-2">
                {!selected.archived_at && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={pending || defaultCharacterId === selected.id}
                    onClick={() => void setAsDefault(selected.id)}
                  >
                    <Star /> {defaultCharacterId === selected.id ? "Default" : "Make default"}
                  </Button>
                )}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={archivePending}
                  onClick={() => selected.archived_at ? void changeArchived() : setArchiveConfirmOpen(true)}
                >
                  {selected.archived_at ? <ArchiveRestore /> : <Archive />}
                  {selected.archived_at ? "Restore" : "Archive"}
                </Button>
              </div>
            )}
          </div>

          <fieldset disabled={pending || avatarPending || Boolean(selected?.archived_at)} className="space-y-6 disabled:opacity-60">
            <div className="flex flex-wrap items-center gap-4 rounded-xl border p-4">
              <Avatar className="size-20">
                {selected?.avatar_updated_at && (
                  <AvatarImage
                    src={characterAvatarUrl(selected.id, selected.avatar_updated_at)}
                    alt={`${selected.name} profile picture`}
                  />
                )}
                <AvatarFallback className="text-lg">
                  {draft.name.trim().slice(0, 1).toUpperCase() || <Bot className="size-6" />}
                </AvatarFallback>
              </Avatar>
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">Profile picture</p>
                <p className="mt-1 text-sm text-muted-foreground">
                  JPEG, PNG, or WebP. Jinx stores a private local copy up to 5 MB.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={creating || !selected || avatarPending}
                    onClick={() => avatarInputRef.current?.click()}
                  >
                    <Camera /> {avatarPending ? "Updating…" : selected?.avatar_updated_at ? "Change picture" : "Choose picture"}
                  </Button>
                  {selected?.avatar_updated_at && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={avatarPending}
                      onClick={() => void removeAvatar()}
                    >
                      <Trash2 /> Remove
                    </Button>
                  )}
                </div>
                {creating && <p className="mt-2 text-xs text-muted-foreground">Create the character before adding a picture.</p>}
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <Label htmlFor="character-name">Name</Label>
                <Input id="character-name" value={draft.name} maxLength={80} onChange={(event) => setDraft((current) => ({ ...current, name: event.target.value }))} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="character-role">Role</Label>
                <Input id="character-role" value={draft.role} maxLength={160} placeholder="A thoughtful companion" onChange={(event) => setDraft((current) => ({ ...current, role: event.target.value }))} />
              </div>
            </div>
            <div className="space-y-2">
              <Label htmlFor="character-goal">Goal</Label>
              <Textarea id="character-goal" value={draft.goal} maxLength={1000} rows={3} onChange={(event) => setDraft((current) => ({ ...current, goal: event.target.value }))} />
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <Label htmlFor="character-backstory">Backstory</Label>
                <Textarea id="character-backstory" value={draft.backstory} maxLength={3000} rows={7} onChange={(event) => setDraft((current) => ({ ...current, backstory: event.target.value }))} />
              </div>
              <div className="space-y-2">
                <Label htmlFor="character-style">Style instructions</Label>
                <Textarea id="character-style" value={draft.style_instructions} maxLength={2000} rows={7} placeholder="Voice, tone, formatting, boundaries…" onChange={(event) => setDraft((current) => ({ ...current, style_instructions: event.target.value }))} />
              </div>
            </div>

            <div className="space-y-3 rounded-xl border p-4">
              <div>
                <Label htmlFor="character-model">Preferred local model</Label>
                <p className="mt-1 text-sm text-muted-foreground">Falls back to the chat model if this model is unavailable.</p>
              </div>
              <Select value={draft.model_override ?? "__chat__"} onValueChange={(value) => setDraft((current) => ({ ...current, model_override: value === "__chat__" ? null : value }))}>
                <SelectTrigger id="character-model" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="__chat__">Use this chat’s model</SelectItem>
                  {installedChatModels.filter((model) => model.installed).map((model) => (
                    <SelectItem key={model.key} value={model.key}>{model.label}</SelectItem>
                  ))}
                  {missingModel && draft.model_override && (
                    <SelectItem value={draft.model_override}>Missing: {draft.model_override}</SelectItem>
                  )}
                </SelectContent>
              </Select>
              {missingModel && <p role="status" className="text-sm text-amber-700 dark:text-amber-400">This override is not installed. Chats visibly fall back to their saved model.</p>}
            </div>

            <div className="space-y-4 rounded-xl border p-4">
              <div>
                <h5 className="text-sm font-semibold">Default image LoRAs</h5>
                <p className="mt-1 text-sm text-muted-foreground">
                  Applied automatically to this character’s scene images. Each model family keeps its own compatible stack.
                </p>
              </div>
              {loraFamilies.map(({ family, modelKey }) => (
                <div key={family} className="space-y-2 border-t pt-4 first:border-t-0 first:pt-0">
                  <p className="font-mono text-xs uppercase tracking-wide text-muted-foreground">{family}</p>
                  <LoraStackPicker
                    catalog={imageLoras}
                    modelKey={modelKey}
                    value={draft.lora_defaults[family] ?? []}
                    onChange={(next) => setDraft((current) => ({
                      ...current,
                      lora_defaults: { ...current.lora_defaults, [family]: next },
                    }))}
                    compact
                  />
                </div>
              ))}
              {loraFamilies.length === 0 && (
                <p className="text-sm text-muted-foreground">Install an image model to configure character LoRAs.</p>
              )}
            </div>

            <div className="space-y-4 rounded-xl border p-4">
              <div>
                <h5 className="text-sm font-semibold">Approved internet tools</h5>
                <p className="mt-1 text-sm text-muted-foreground">These permissions are still limited by the global server switches and each chat’s Internet toggle.</p>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="flex items-center justify-between gap-4 rounded-lg border px-3 py-3 text-sm">
                  <span>Web search</span>
                  <Switch checked={draft.allow_web_search} onCheckedChange={(checked) => setDraft((current) => ({ ...current, allow_web_search: checked }))} aria-label="Allow web search for this character" />
                </label>
                <label className="flex items-center justify-between gap-4 rounded-lg border px-3 py-3 text-sm">
                  <span>Read web pages</span>
                  <Switch checked={draft.allow_web_fetch} onCheckedChange={(checked) => setDraft((current) => ({ ...current, allow_web_fetch: checked }))} aria-label="Allow web page reading for this character" />
                </label>
              </div>
              <div className="space-y-2">
                {mcpServers.map((server) => {
                  const endpoint = canonicalMcpUrl(server.url);
                  const checked = draft.allowed_mcp_urls.includes(endpoint);
                  return (
                    <label key={`${server.name}-${server.url}`} className="flex items-start gap-3 rounded-lg border px-3 py-3 text-sm">
                      <Checkbox
                        checked={checked}
                        onCheckedChange={(next) => setDraft((current) => ({
                          ...current,
                          allowed_mcp_urls: next === true
                            ? [...new Set([...current.allowed_mcp_urls, endpoint])]
                            : current.allowed_mcp_urls.filter((url) => url !== endpoint),
                        }))}
                        aria-label={`Allow ${server.name || "MCP server"} for this character`}
                      />
                      <span className="min-w-0">
                        <span className="block font-medium text-foreground">{server.name || "Unnamed MCP server"}</span>
                        <span className="block truncate font-mono text-xs text-muted-foreground">{endpoint}</span>
                        {!server.enabled && <span className="mt-1 block text-xs text-muted-foreground">Disabled globally</span>}
                      </span>
                    </label>
                  );
                })}
                {mcpServers.length === 0 && <p className="text-sm text-muted-foreground">No MCP servers are configured in Internet settings.</p>}
                {revokedMcpUrls.map((url) => (
                  <div key={url} className="flex items-center justify-between gap-3 rounded-lg border border-dashed px-3 py-3 text-sm">
                    <span className="min-w-0"><span className="block font-medium">Revoked endpoint</span><span className="block truncate font-mono text-xs text-muted-foreground">{url}</span></span>
                    <Button type="button" variant="ghost" size="sm" onClick={() => setDraft((current) => ({ ...current, allowed_mcp_urls: current.allowed_mcp_urls.filter((item) => item !== url) }))}>Remove</Button>
                  </div>
                ))}
              </div>
            </div>

            <div className="flex justify-end">
              <Button type="button" disabled={pending} onClick={() => void saveCharacter()}>
                <Save /> {pending ? "Saving…" : creating ? "Create character" : "Save character"}
              </Button>
            </div>
          </fieldset>

          {!creating && selected && (
            <section aria-labelledby="character-notes-heading" className="space-y-4 border-t pt-7">
              <div className="flex flex-wrap items-end justify-between gap-3">
                <div>
                  <h4 id="character-notes-heading" className="text-base font-semibold">Memory and lore</h4>
                  <p className="mt-1 text-sm text-muted-foreground">Automatic notes are reviewable. Editing one protects it from automatic eviction.</p>
                </div>
                <div className="flex gap-2">
                  <Button type="button" variant="outline" size="sm" disabled={Boolean(selected.archived_at)} onClick={() => setNoteDraft({ ...EMPTY_NOTE, type: "memory" })}><Brain /> Add memory</Button>
                  <Button type="button" variant="outline" size="sm" disabled={Boolean(selected.archived_at)} onClick={() => setNoteDraft({ ...EMPTY_NOTE, type: "lore" })}><BookOpen /> Add lore</Button>
                </div>
              </div>
              {notes === null ? (
                <p role="status" className="text-sm text-muted-foreground">Loading notes…</p>
              ) : notes.length === 0 ? (
                <p className="rounded-lg border border-dashed px-4 py-6 text-sm text-muted-foreground">No saved memory or lore yet.</p>
              ) : (
                <div className="divide-y rounded-xl border">
                  {notes.map((note) => (
                    <article key={note.id} className="flex items-start gap-3 px-4 py-4">
                      {note.type === "memory" ? <Brain className="mt-0.5 size-4 shrink-0" /> : <BookOpen className="mt-0.5 size-4 shrink-0" />}
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h5 className="text-sm font-medium">{note.title}</h5>
                          <Badge variant="secondary" className="font-mono text-[10px]">{note.type}</Badge>
                          {note.auto_generated && <Badge variant="outline" className="font-mono text-[10px]">automatic</Badge>}
                        </div>
                        <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{note.content}</p>
                        {note.keywords && <p className="mt-1 font-mono text-xs text-muted-foreground">{note.keywords}</p>}
                      </div>
                      <div className="flex shrink-0 gap-1">
                        <Button type="button" variant="ghost" size="icon-sm" disabled={Boolean(selected.archived_at)} aria-label={`Edit ${note.title}`} onClick={() => setNoteDraft({ id: note.id, type: note.type, title: note.title, keywords: note.keywords, content: note.content })}><Pencil /></Button>
                        <Button type="button" variant="ghost" size="icon-sm" disabled={Boolean(selected.archived_at)} aria-label={`Delete ${note.title}`} onClick={() => setNoteToDelete(note)}><Trash2 /></Button>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          )}
        </div>
      </div>

      {!creating && selected && defaultCharacterId === selected.id && !selected.archived_at && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-4">
          <p className="text-sm text-muted-foreground">The web app explicitly assigns this character when it creates a new chat.</p>
          <Button type="button" variant="outline" size="sm" disabled={pending} onClick={() => void setAsDefault(null)}>Clear default</Button>
        </div>
      )}

      <Dialog open={noteDraft !== null} onOpenChange={(open) => !open && !notesPending && setNoteDraft(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{noteDraft?.id ? "Edit note" : `Add ${noteDraft?.type ?? "note"}`}</DialogTitle>
            <DialogDescription>Manual and edited notes are protected from automatic memory eviction.</DialogDescription>
          </DialogHeader>
          {noteDraft && (
            <div className="space-y-4">
              <div className="space-y-2"><Label htmlFor="note-title">Title</Label><Input id="note-title" value={noteDraft.title} maxLength={80} onChange={(event) => setNoteDraft((current) => current ? { ...current, title: event.target.value } : current)} /></div>
              <div className="space-y-2"><Label htmlFor="note-keywords">Keywords</Label><Input id="note-keywords" value={noteDraft.keywords} maxLength={120} placeholder="Optional; helps match lore" onChange={(event) => setNoteDraft((current) => current ? { ...current, keywords: event.target.value } : current)} /></div>
              <div className="space-y-2"><Label htmlFor="note-content">Content</Label><Textarea id="note-content" value={noteDraft.content} maxLength={noteDraft.type === "memory" ? 280 : 800} rows={6} onChange={(event) => setNoteDraft((current) => current ? { ...current, content: event.target.value } : current)} /></div>
            </div>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={notesPending} onClick={() => setNoteDraft(null)}>Cancel</Button>
            <Button type="button" disabled={notesPending || !noteDraft?.content.trim()} onClick={() => void saveNote()}>{notesPending ? "Saving…" : "Save note"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={cropFile !== null} onOpenChange={(open) => !open && !cropSaving && closeCropDialog()}>
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>Crop profile picture</DialogTitle>
            <DialogDescription>Drag to reposition, and use the slider to zoom.</DialogDescription>
          </DialogHeader>
          {cropFile && (
            <div className="relative h-72 w-full overflow-hidden rounded-lg bg-muted">
              <Cropper
                image={cropFile.objectUrl}
                crop={crop}
                zoom={zoom}
                aspect={1}
                cropShape="round"
                showGrid={false}
                onCropChange={setCrop}
                onZoomChange={setZoom}
                onCropComplete={onCropComplete}
              />
            </div>
          )}
          <div className="flex items-center gap-3">
            <span className="text-xs text-muted-foreground">Zoom</span>
            <input
              type="range"
              min={1}
              max={3}
              step={0.01}
              value={zoom}
              disabled={cropSaving}
              onChange={(event) => setZoom(Number(event.target.value))}
              className="w-full accent-primary"
              aria-label="Zoom"
            />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={cropSaving} onClick={closeCropDialog}>
              Cancel
            </Button>
            <Button type="button" disabled={cropSaving || !croppedAreaPixels} onClick={() => void saveCroppedAvatar()}>
              {cropSaving ? "Saving…" : "Save picture"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={archiveConfirmOpen}
        title={`Archive ${selected?.name ?? "this character"}?`}
        description="It will disappear from new-chat selection, but existing chats keep using it. You can restore it later."
        confirmLabel="Archive character"
        pending={archivePending}
        onConfirm={changeArchived}
        onClose={() => setArchiveConfirmOpen(false)}
      />
      <ConfirmDialog
        open={noteToDelete !== null}
        title={`Delete ${noteToDelete?.title ?? "this note"}?`}
        description="This removes the note from the character’s future context. This action cannot be undone."
        confirmLabel="Delete note"
        pending={notesPending}
        onConfirm={deleteNote}
        onClose={() => setNoteToDelete(null)}
      />
    </div>
  );
}
