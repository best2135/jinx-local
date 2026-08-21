"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Code2, FileCode2, FilePlus2, Folder, FolderOpen, FolderPlus, PanelRight, Pencil, RefreshCw, Save, TerminalSquare, Trash2, X } from "lucide-react";
import type { FitAddon } from "@xterm/addon-fit";
import type { Terminal } from "@xterm/xterm";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

const Editor = dynamic(() => import("@monaco-editor/react"), {
  ssr: false,
  loading: () => <div className="grid h-full place-items-center text-sm text-muted-foreground">Loading editor…</div>,
});

interface WorkspaceConfig {
  configured: boolean;
  root_name: string;
  error: string | null;
  max_file_bytes: number;
}

interface WorkspaceInfo {
  id: string;
  relative_path: string;
  name: string;
  created_at: string;
  last_opened_at: string;
  active: boolean;
}

interface WorkspaceEntry {
  name: string;
  path: string;
  kind: "file" | "directory" | "other";
  size: number | null;
  modified_at: number;
  language: string | null;
}

interface WorkspaceFile {
  path: string;
  name: string;
  language: string;
  content: string;
  size: number;
  sha256: string;
  modified_at: number;
}

interface WorkspaceSearchResult {
  path: string;
  line: number | null;
  preview: string;
}

type OpenFile = WorkspaceFile & { dirty: boolean };

function WorkspaceTerminal({ workspaceId, onError, onOutput }: { workspaceId: string; onError: (message: string) => void; onOutput: (data: string) => void }) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let disposed = false;
    let terminal: Terminal | null = null;
    let socket: WebSocket | null = null;
    let fitAddon: FitAddon | null = null;
    let resizeObserver: ResizeObserver | null = null;

    async function connect() {
      const start = await jsonRequest<{ websocket_url: string }>(`/api/workspaces/${encodeURIComponent(workspaceId)}/terminal`, { method: "POST" });
      if (disposed || !containerRef.current) return;
      const [{ Terminal: TerminalCtor }, { FitAddon: FitAddonCtor }] = await Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit")]);
      if (disposed || !containerRef.current) return;
      terminal = new TerminalCtor({
        cursorBlink: true,
        fontFamily: "var(--font-geist-mono), ui-monospace, monospace",
        fontSize: 12,
        convertEol: true,
        scrollback: 1200,
        theme: { background: "transparent", foreground: "#b8b8b8", cursor: "#ffffff" },
      });
      fitAddon = new FitAddonCtor();
      terminal.loadAddon(fitAddon);
      terminal.open(containerRef.current);
      fitAddon.fit();
      socket = new WebSocket(start.websocket_url);

      const sendResize = () => {
        if (!socket || socket.readyState !== WebSocket.OPEN || !fitAddon?.proposeDimensions) return;
        const dimensions = fitAddon.proposeDimensions();
        if (dimensions) socket.send(JSON.stringify({ type: "resize", ...dimensions }));
      };

      socket.onopen = sendResize;
      socket.onmessage = (event) => {
        try {
          const payload = JSON.parse(String(event.data)) as { type?: string; data?: string; error?: string };
          if (payload.type === "output" && payload.data) {
            terminal?.write(payload.data);
            onOutput(payload.data);
          }
          if (payload.type === "error" && payload.error) onError(payload.error);
          if (payload.type === "exit") onError("terminal process exited");
        } catch {
          onError("terminal returned an invalid message");
        }
      };
      socket.onerror = () => onError("terminal connection failed");
      const dataDisposable = terminal.onData((data) => {
        if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "input", data }));
      });
      resizeObserver = new ResizeObserver(() => {
        fitAddon?.fit();
        sendResize();
      });
      resizeObserver.observe(containerRef.current);

      return () => dataDisposable.dispose();
    }

    let dataCleanup: (() => void) | undefined;
    void connect()
      .then((cleanup) => { dataCleanup = cleanup; })
      .catch((reason) => onError(reason instanceof Error ? reason.message : "couldn't start terminal"));
    return () => {
      disposed = true;
      dataCleanup?.();
      resizeObserver?.disconnect();
      socket?.close();
      terminal?.dispose();
    };
  }, [onError, onOutput, workspaceId]);

  return <div ref={containerRef} className="h-[calc(100%-2.5rem)] min-h-0 overflow-hidden px-3 py-1" aria-label="Workspace terminal" />;
}

function apiError(payload: unknown, fallback: string) {
  if (payload && typeof payload === "object") {
    const candidate = payload as { error?: unknown; detail?: unknown };
    if (typeof candidate.error === "string" && candidate.error) return candidate.error;
    if (typeof candidate.detail === "string" && candidate.detail) return candidate.detail;
  }
  return fallback;
}

async function jsonRequest<T>(input: RequestInfo, init?: RequestInit): Promise<T> {
  const response = await fetch(input, init);
  const payload = await response.json().catch(() => null);
  if (!response.ok) throw new Error(apiError(payload, "workspace request failed"));
  return payload as T;
}

function fileIcon(entry: WorkspaceEntry) {
  return entry.kind === "directory" ? <Folder className="size-4 text-muted-foreground" /> : <FileCode2 className="size-4 text-muted-foreground" />;
}

type MonacoEditorInstance = {
  getSelection: () => { startLineNumber: number; startColumn: number; endLineNumber: number; endColumn: number } | null;
  getModel: () => { getValueInRange: (range: { startLineNumber: number; startColumn: number; endLineNumber: number; endColumn: number }) => string } | null;
};

type AssistantAction = "ask" | "explain" | "fix" | "refactor" | "tests" | "document";

interface AssistantEdit {
  path: string;
  original_sha256: string;
  proposed_content: string;
  diff: string;
  rationale: string;
}

interface AssistantResponse {
  answer: string;
  action: AssistantAction;
  model: string;
  files_considered: string[];
  edits: AssistantEdit[];
}

export function CodeClient() {
  const [config, setConfig] = useState<WorkspaceConfig | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceInfo | null>(null);
  const [pathInput, setPathInput] = useState("");
  const [trees, setTrees] = useState<Record<string, WorkspaceEntry[]>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set(["" ]));
  const [openFiles, setOpenFiles] = useState<Record<string, OpenFile>>({});
  const [activePath, setActivePath] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [searchResults, setSearchResults] = useState<WorkspaceSearchResult[]>([]);
  const [assistantOpen, setAssistantOpen] = useState(true);
  const [terminalOpen, setTerminalOpen] = useState(true);
  const [assistantPrompt, setAssistantPrompt] = useState("");
  const [assistantAction, setAssistantAction] = useState<AssistantAction>("ask");
  const [assistantResult, setAssistantResult] = useState<AssistantResponse | null>(null);
  const [applyingEdit, setApplyingEdit] = useState<string | null>(null);
  const [terminalContext, setTerminalContext] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    typeof document !== "undefined" && document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light",
  );
  const editorRef = useRef<MonacoEditorInstance | null>(null);

  const activeFile = activePath ? openFiles[activePath] ?? null : null;
  const workspaceRootLabel = config?.root_name ?? "workspace root";

  const fetchTree = useCallback(async (workspaceId: string, directory = "") => {
    const params = new URLSearchParams({ path: directory });
    return jsonRequest<{ path: string; entries: WorkspaceEntry[]; truncated: boolean }>(
      `/api/workspaces/${encodeURIComponent(workspaceId)}/tree?${params.toString()}`,
    );
  }, []);

  const loadTree = useCallback(async (directory = "") => {
    if (!activeWorkspace) return;
    const payload = await fetchTree(activeWorkspace.id, directory);
    setTrees((current) => ({ ...current, [directory]: payload.entries }));
  }, [activeWorkspace, fetchTree]);

  const loadWorkspace = useCallback(async (workspace: WorkspaceInfo) => {
    setActiveWorkspace(workspace);
    setTrees({});
    setExpanded(new Set([""]));
    setOpenFiles({});
    setActivePath(null);
    setSearch("");
    setSearchResults([]);
    setError(null);
    try {
      const payload = await fetchTree(workspace.id, "");
      setTrees({ "": payload.entries });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't load files");
    }
  }, [fetchTree]);

  useEffect(() => {
    if (!activeWorkspace || search.trim().length < 2) {
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setSearchResults([]);
      void jsonRequest<{ results: WorkspaceSearchResult[] }>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/search?q=${encodeURIComponent(search.trim())}`)
        .then((payload) => { if (!cancelled) setSearchResults(payload.results); })
        .catch((reason) => { if (!cancelled) setError(reason instanceof Error ? reason.message : "couldn't search workspace"); });
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [activeWorkspace, search]);

  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light"));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function initialize() {
      try {
        const [configResult, workspaceResult] = await Promise.all([
          jsonRequest<WorkspaceConfig>("/api/workspaces/config"),
          jsonRequest<{ workspaces: WorkspaceInfo[] }>("/api/workspaces"),
        ]);
        if (cancelled) return;
        setConfig(configResult);
        setWorkspaces(workspaceResult.workspaces);
        const current = workspaceResult.workspaces.find((workspace) => workspace.active);
        if (current) await loadWorkspace(current);
      } catch (reason) {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "couldn't load workspaces");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void initialize();
    return () => { cancelled = true; };
  }, [loadWorkspace]);

  async function openFolder(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const workspace = await jsonRequest<WorkspaceInfo>("/api/workspaces", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ relativePath: pathInput.trim() }),
      });
      setWorkspaces((current) => [workspace, ...current.filter((item) => item.id !== workspace.id)]);
      await loadWorkspace(workspace);
      setPathInput("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't open workspace");
    } finally {
      setBusy(false);
    }
  }

  async function switchWorkspace(workspace: WorkspaceInfo) {
    setBusy(true);
    setError(null);
    try {
      const active = await jsonRequest<WorkspaceInfo>(`/api/workspaces/${encodeURIComponent(workspace.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: true }),
      });
      setWorkspaces((current) => current.map((item) => ({ ...item, active: item.id === active.id })));
      await loadWorkspace(active);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't switch workspace");
    } finally {
      setBusy(false);
    }
  }

  async function closeWorkspace() {
    if (!activeWorkspace) return;
    try {
      await jsonRequest(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: false }),
      });
      setWorkspaces((current) => current.map((item) => ({ ...item, active: false })));
      setActiveWorkspace(null);
      setTrees({});
      setOpenFiles({});
      setActivePath(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't close workspace");
    }
  }

  async function refresh() {
    if (!activeWorkspace) return;
    setBusy(true);
    try {
      await loadTree("");
      setExpanded((current) => new Set(current));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't refresh files");
    } finally {
      setBusy(false);
    }
  }

  async function toggleDirectory(path: string) {
    const next = new Set(expanded);
    if (next.has(path)) next.delete(path);
    else {
      next.add(path);
      if (!trees[path]) {
        try {
          await loadTree(path);
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : "couldn't open folder");
          return;
        }
      }
    }
    setExpanded(next);
  }

  async function openFilePath(path: string) {
    if (openFiles[path]) {
      setActivePath(path);
      return;
    }
    if (!activeWorkspace) return;
    try {
      const file = await jsonRequest<WorkspaceFile>(
        `/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/file?path=${encodeURIComponent(path)}`,
      );
      setOpenFiles((current) => ({ ...current, [file.path]: { ...file, dirty: false } }));
      setActivePath(file.path);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't open file");
    }
  }

  async function openFile(entry: WorkspaceEntry) {
    if (entry.kind === "directory") return toggleDirectory(entry.path);
    return openFilePath(entry.path);
  }

  function updateFile(value: string | undefined) {
    if (!activePath) return;
    setOpenFiles((current) => ({
      ...current,
      [activePath]: { ...current[activePath], content: value ?? "", dirty: true },
    }));
  }

  async function saveFile() {
    if (!activeWorkspace || !activeFile) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await jsonRequest<WorkspaceFile>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/file`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          path: activeFile.path,
          content: activeFile.content,
          expectedSha256: activeFile.sha256,
        }),
      });
      setOpenFiles((current) => ({ ...current, [saved.path]: { ...saved, dirty: false } }));
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't save file");
    } finally {
      setBusy(false);
    }
  }

  const captureTerminalOutput = useCallback((data: string) => {
    setTerminalContext((current) => `${current}${data}`.slice(-8_000));
  }, []);

  function selectedCode() {
    const editor = editorRef.current;
    const selection = editor?.getSelection();
    const model = editor?.getModel();
    if (!selection || !model || (selection.startLineNumber === selection.endLineNumber && selection.startColumn === selection.endColumn)) return "";
    return model.getValueInRange(selection);
  }

  async function askAssistant() {
    if (!activeWorkspace || !assistantPrompt.trim()) return;
    setBusy(true);
    setError(null);
    setAssistantResult(null);
    try {
      const result = await jsonRequest<AssistantResponse>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/assist`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: assistantAction,
          prompt: assistantPrompt.trim(),
          activeFile: activeFile?.path ?? null,
          selectedText: selectedCode() || null,
          referencedFiles: activeFile ? [activeFile.path] : [],
          terminalContext: terminalContext || null,
        }),
      });
      setAssistantResult(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't ask Jinx");
    } finally {
      setBusy(false);
    }
  }

  async function applyAssistantEdit(edit: AssistantEdit) {
    if (!activeWorkspace) return;
    setApplyingEdit(edit.path);
    setError(null);
    try {
      const saved = await jsonRequest<WorkspaceFile>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/edits/apply`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: edit.path, content: edit.proposed_content, expectedSha256: edit.original_sha256 }),
      });
      setOpenFiles((current) => ({ ...current, [saved.path]: { ...saved, dirty: false } }));
      setActivePath(saved.path);
      setAssistantResult((current) => current ? { ...current, edits: current.edits.filter((item) => item.path !== edit.path) } : current);
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't apply the proposed edit");
    } finally {
      setApplyingEdit(null);
    }
  }

  async function createWorkspaceEntry(kind: "file" | "directory") {
    if (!activeWorkspace) return;
    const name = window.prompt(kind === "file" ? "New file name" : "New folder name", kind === "file" ? "untitled.txt" : "new-folder");
    if (!name?.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await jsonRequest(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/entries`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ operation: "create", parentPath: "", name: name.trim(), kind }),
      });
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't create workspace entry");
    } finally {
      setBusy(false);
    }
  }

  async function renameActiveFile() {
    if (!activeWorkspace || !activeFile) return;
    const name = window.prompt("Rename file", activeFile.name);
    if (!name?.trim() || name.trim() === activeFile.name) return;
    setBusy(true);
    setError(null);
    try {
      const payload = await jsonRequest<{ entry: WorkspaceEntry }>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/entries`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ operation: "rename", path: activeFile.path, name: name.trim() }),
      });
      const nextPath = payload.entry.path;
      setOpenFiles((current) => {
        const next = { ...current };
        delete next[activeFile.path];
        next[nextPath] = { ...activeFile, ...payload.entry, path: nextPath, name: payload.entry.name, language: payload.entry.language ?? activeFile.language, size: payload.entry.size ?? activeFile.size };
        return next;
      });
      setActivePath(nextPath);
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't rename file");
    } finally {
      setBusy(false);
    }
  }

  async function deleteActiveFile() {
    if (!activeWorkspace || !activeFile || !window.confirm(`Delete ${activeFile.name}?`)) return;
    setBusy(true);
    setError(null);
    try {
      await jsonRequest(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/entries`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ operation: "delete", path: activeFile.path }),
      });
      setOpenFiles((current) => { const next = { ...current }; delete next[activeFile.path]; return next; });
      setActivePath(null);
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't delete file");
    } finally {
      setBusy(false);
    }
  }

  const visibleRootEntries = useMemo(() => {
    const entries = trees[""] ?? [];
    if (!search.trim()) return entries;
    const query = search.trim().toLowerCase();
    return entries.filter((entry) => entry.path.toLowerCase().includes(query));
  }, [search, trees]);

  function renderEntries(entries: WorkspaceEntry[], depth = 0) {
    return entries.map((entry) => {
      const isDirectory = entry.kind === "directory";
      const isOpen = expanded.has(entry.path);
      const nested = isDirectory && isOpen ? trees[entry.path] ?? [] : [];
      return (
        <div key={entry.path}>
          <button
            type="button"
            className={cn(
              "flex min-h-8 w-full items-center gap-1.5 rounded-md px-2 text-left text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground",
              activePath === entry.path && "bg-accent text-accent-foreground",
            )}
            style={{ paddingLeft: `${8 + depth * 14}px` }}
            onClick={() => void openFile(entry)}
          >
            {isDirectory ? (isOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />) : <span className="size-3.5" />}
            {isDirectory ? (isOpen ? <FolderOpen className="size-4 text-muted-foreground" /> : <Folder className="size-4 text-muted-foreground" />) : fileIcon(entry)}
            <span className="truncate">{entry.name}</span>
          </button>
          {isOpen && nested.length > 0 && renderEntries(nested, depth + 1)}
        </div>
      );
    });
  }

  return (
    <section className="flex min-h-[calc(100dvh-3rem)] min-w-0 flex-1 flex-col bg-background">
      <div className="flex min-h-14 shrink-0 items-center gap-3 border-b border-border px-4 sm:px-6">
        <Code2 className="size-4 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium">{activeWorkspace?.name ?? "Code workspace"}</p>
          <p className="truncate text-xs text-muted-foreground">
            {activeWorkspace ? `${workspaceRootLabel}/${activeWorkspace.relative_path || ""}` : `Projects inside ${workspaceRootLabel}`}
          </p>
        </div>
        {activeWorkspace && <Button variant="ghost" size="icon" aria-label="Refresh files" onClick={() => void refresh()} disabled={busy}><RefreshCw className={cn("size-4", busy && "animate-spin")} /></Button>}
        {activeWorkspace && <Button variant="ghost" size="icon" aria-label="Close workspace" onClick={() => void closeWorkspace()}><X className="size-4" /></Button>}
      </div>

      {error && <div role="alert" className="border-b border-destructive/30 bg-destructive/5 px-4 py-2 text-sm text-destructive sm:px-6">{error}</div>}

      {!activeWorkspace ? (
        <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center gap-8 px-6 py-12">
          <div className="space-y-3">
            <p className="text-xs font-medium uppercase tracking-[0.16em] text-muted-foreground">Local code</p>
            <h1 className="text-3xl font-semibold tracking-tight">Open a workspace</h1>
            <p className="max-w-xl text-sm leading-6 text-muted-foreground">
              Work on projects inside the configured <span className="font-medium text-foreground">{workspaceRootLabel}</span> mount. Jinx only receives relative paths, so the rest of your machine stays out of scope.
            </p>
          </div>
          <form onSubmit={openFolder} className="flex flex-col gap-2 sm:flex-row">
            <Input value={pathInput} onChange={(event) => setPathInput(event.target.value)} placeholder="project or path inside the workspace root" aria-label="Workspace relative path" />
            <Button type="submit" disabled={busy}>{busy ? "Opening…" : "Open workspace"}</Button>
          </form>
          {!config?.configured && <p className="text-sm text-destructive">{config?.error ?? "Configure JINX_WORKSPACE_ROOT before opening a project."}</p>}
          <div className="space-y-3">
            <p className="text-sm font-medium">Recent workspaces</p>
            {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : workspaces.length === 0 ? <p className="text-sm text-muted-foreground">No recent workspaces.</p> : (
              <div className="divide-y divide-border border-y border-border">
                {workspaces.map((workspace) => (
                  <button key={workspace.id} type="button" onClick={() => void switchWorkspace(workspace)} className="flex min-h-12 w-full items-center justify-between gap-4 text-left text-sm hover:bg-accent/50">
                    <span className="truncate font-medium">{workspace.name}</span>
                    <span className="truncate text-xs text-muted-foreground">{workspace.relative_path || "."}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : (
      <div className="flex min-h-0 flex-1 flex-col">
          <div className="grid min-h-0 flex-1 grid-cols-[minmax(180px,220px)_minmax(0,1fr)] xl:grid-cols-[minmax(180px,220px)_minmax(0,1fr)_minmax(280px,360px)]">
              <aside className="flex min-h-0 flex-col border-r border-border bg-muted/20">
                <div className="flex min-h-11 items-center gap-2 border-b border-border px-3">
                  <span className="text-xs font-medium text-muted-foreground">Files</span>
                  <div className="ml-auto flex items-center gap-1">
                    <Button variant="ghost" size="icon" className="size-7" aria-label="New file" title="New file" onClick={() => void createWorkspaceEntry("file")}><FilePlus2 className="size-3.5" /></Button>
                    <Button variant="ghost" size="icon" className="size-7" aria-label="New folder" title="New folder" onClick={() => void createWorkspaceEntry("directory")}><FolderPlus className="size-3.5" /></Button>
                    <Button variant="ghost" size="icon" className="size-7" aria-label="Refresh files" onClick={() => void refresh()}><RefreshCw className="size-3.5" /></Button>
                  </div>
                </div>
                <div className="border-b border-border p-2"><Input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Filter files" className="h-8 text-xs" aria-label="Filter files" /></div>
                <div className="min-h-0 flex-1 overflow-y-auto p-2">{search.trim().length >= 2 ? searchResults.map((result) => <button key={`${result.path}:${result.line ?? 0}`} type="button" className="w-full rounded-md px-2 py-2 text-left hover:bg-accent" onClick={() => void openFilePath(result.path)}><span className="block truncate text-xs font-medium">{result.path}{result.line ? `:${result.line}` : ""}</span><span className="mt-1 block line-clamp-2 text-[11px] text-muted-foreground">{result.preview || "match"}</span></button>) : renderEntries(visibleRootEntries)}{search.trim().length >= 2 && searchResults.length === 0 && <p className="px-2 py-4 text-center text-xs text-muted-foreground">No matches.</p>}</div>
              </aside>

              <div className="flex min-w-0 flex-col">
                <div className="flex min-h-11 shrink-0 items-center overflow-x-auto border-b border-border bg-muted/10">
                  {Object.values(openFiles).map((file) => (
                    <div key={file.path} className={cn("flex h-11 shrink-0 items-center border-r border-border text-xs text-muted-foreground", activePath === file.path && "bg-background text-foreground")}>
                      <button type="button" onClick={() => setActivePath(file.path)} className="flex h-full items-center gap-2 px-3 hover:bg-accent/60">
                        <FileCode2 className="size-3.5" />
                        <span>{file.name}</span>
                        {file.dirty && <span className="size-1.5 rounded-full bg-foreground" aria-label="Unsaved changes" />}
                      </button>
                      <Button variant="ghost" size="icon" className="mr-1 size-6" onClick={() => { setOpenFiles((current) => { const next = { ...current }; delete next[file.path]; return next; }); if (activePath === file.path) setActivePath(null); }} aria-label={`Close ${file.name}`}><X className="size-3" /></Button>
                    </div>
                  ))}
                  {activeFile && <div className="ml-auto mr-2 flex items-center gap-1"><Button variant="ghost" size="icon" className="size-7" aria-label="Rename active file" title="Rename active file" onClick={() => void renameActiveFile()} disabled={busy}><Pencil className="size-3.5" /></Button><Button variant="ghost" size="icon" className="size-7 text-destructive hover:text-destructive" aria-label="Delete active file" title="Delete active file" onClick={() => void deleteActiveFile()} disabled={busy}><Trash2 className="size-3.5" /></Button>{activeFile.dirty && <Button variant="ghost" size="sm" className="gap-2" onClick={() => void saveFile()} disabled={busy}><Save className="size-3.5" />Save</Button>}</div>}
                </div>
                <div className="min-h-0 flex-1">
                  {activeFile ? <Editor height="100%" theme={theme === "dark" ? "vs-dark" : "light"} language={activeFile.language} path={activeFile.path} value={activeFile.content} onMount={(editor) => { editorRef.current = editor as unknown as MonacoEditorInstance; }} onChange={updateFile} options={{ automaticLayout: true, minimap: { enabled: false }, fontSize: 13, lineNumbers: "on", padding: { top: 12 }, scrollBeyondLastLine: false }} /> : <div className="grid h-full place-items-center text-sm text-muted-foreground"><div className="text-center"><Code2 className="mx-auto mb-3 size-8 opacity-40" /><p>Choose a file to start editing.</p></div></div>}
                </div>
              </div>
            {assistantOpen ? <aside className="hidden min-h-0 flex-col border-l border-border bg-muted/10 xl:flex">
              <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border px-3 text-xs font-medium"><Code2 className="size-3.5" />Jinx assistant<span className="ml-auto text-muted-foreground">local</span><Button variant="ghost" size="icon" className="size-7" aria-label="Hide Jinx assistant" onClick={() => setAssistantOpen(false)}><PanelRight className="size-3.5" /></Button></div>
              <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
                <div className="flex flex-wrap gap-1.5">{([ ["ask", "Ask Jinx"], ["explain", "Explain"], ["fix", "Fix"], ["refactor", "Refactor"], ["tests", "Add tests"], ["document", "Document"] ] as const).map(([action, label]) => <Button key={action} type="button" variant={assistantAction === action ? "secondary" : "ghost"} size="sm" className="h-7 px-2 text-xs" onClick={() => setAssistantAction(action)}>{label}</Button>)}</div>
                {!assistantResult && <p className="mt-6 text-center text-xs leading-5 text-muted-foreground">Select code or open a file, then ask Jinx for an explanation or a proposed change.</p>}
                {assistantResult && <div className="space-y-3 text-sm"><p className="whitespace-pre-wrap leading-5">{assistantResult.answer}</p><p className="text-[11px] text-muted-foreground">{assistantResult.model} · context: {assistantResult.files_considered.length ? assistantResult.files_considered.join(", ") : "none"}</p>{assistantResult.edits.map((edit) => <div key={edit.path} className="space-y-2 rounded-md border border-border bg-background p-2"><div className="flex items-center gap-2"><FileCode2 className="size-3.5" /><span className="min-w-0 flex-1 truncate text-xs font-medium">{edit.path}</span><Button size="sm" className="h-7 px-2 text-xs" onClick={() => void applyAssistantEdit(edit)} disabled={applyingEdit === edit.path}>{applyingEdit === edit.path ? "Applying…" : "Apply"}</Button></div><p className="text-xs text-muted-foreground">{edit.rationale || "Proposed change"}</p><pre className="max-h-48 overflow-auto rounded bg-muted p-2 text-[10px] leading-4"><code>{edit.diff}</code></pre></div>)}</div>}
              </div>
              <form className="shrink-0 space-y-2 border-t border-border p-3" onSubmit={(event) => { event.preventDefault(); void askAssistant(); }}><Input value={assistantPrompt} onChange={(event) => setAssistantPrompt(event.target.value)} placeholder="Ask about this workspace…" aria-label="Ask Jinx about this workspace" /><Button type="submit" className="w-full" disabled={busy || !assistantPrompt.trim()}>{busy ? "Thinking…" : "Ask Jinx"}</Button></form>
            </aside> : <Button variant="outline" size="sm" className="absolute bottom-14 right-4 z-10 hidden xl:flex" onClick={() => setAssistantOpen(true)}>Show Jinx</Button>}
          </div>

          <div className={cn("shrink-0 border-t border-border bg-muted/10", terminalOpen ? "h-40" : "h-10")}>
            <button type="button" onClick={() => setTerminalOpen((value) => !value)} className="flex h-10 w-full items-center gap-2 px-4 text-left text-xs font-medium text-muted-foreground hover:bg-accent/50"><TerminalSquare className="size-3.5" />Terminal<span className="ml-auto">{terminalOpen ? "Hide" : "Show"}</span></button>
            {terminalOpen && <WorkspaceTerminal workspaceId={activeWorkspace.id} onError={setError} onOutput={captureTerminalOutput} />}
          </div>
        </div>
      )}
    </section>
  );
}
