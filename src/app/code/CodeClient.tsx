"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Clipboard, Code2, FileCode2, FilePlus2, Folder, FolderOpen, FolderPlus, GitBranch, PanelRight, Pencil, Plus, RefreshCw, Save, SearchCode, TerminalSquare, Trash2, X } from "lucide-react";
import type { FitAddon } from "@xterm/addon-fit";
import type { Terminal } from "@xterm/xterm";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { chooseNativeWorkspace, type NativeWorkspace } from "./native-workspace";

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
  kind?: "match" | "symbol";
  symbols?: Array<{ name: string; line: number; kind: string }>;
}

interface WorkspaceIndexMeta {
  workspace_id: string;
  status: "idle" | "queued" | "running" | "ready" | "error";
  scanned_files: number;
  indexed_files: number;
  symbol_count: number;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
}

interface WorkspaceGitSnapshot {
  available: boolean;
  branch: string | null;
  tracking: string | null;
  ahead: number;
  behind: number;
  clean: boolean;
  changes: Array<{ code: string; path: string }>;
  diff: string;
  commits: Array<{ sha: string; date: string; author: string; subject: string }>;
}

interface WorkspaceTask {
  id: string;
  label: string;
  command: string;
  kind: "script" | "make" | "test" | "check";
  source: string;
}

interface TerminalTab {
  id: string;
  label: string;
}

interface WorkspaceDiagnostic {
  severity?: number;
  message?: string;
  range?: { start?: { line?: number; character?: number }; end?: { line?: number; character?: number } };
}

interface WorkspaceCompletion {
  label: string;
  detail?: string;
  insertText?: string;
  kind?: number;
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
  getPosition: () => { lineNumber: number; column: number } | null;
  executeEdits: (source: string, edits: Array<{ range: { startLineNumber: number; startColumn: number; endLineNumber: number; endColumn: number }; text: string }>) => void;
  addCommand: (keybinding: number, handler: () => void) => void;
};

type AssistantAction = "ask" | "explain" | "fix" | "refactor" | "tests" | "document" | "plan";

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
  retrieved_files: string[];
  steps: string[];
  commands: Array<{ command: string; purpose: string }>;
  edits: AssistantEdit[];
}

export function CodeClient() {
  const [config, setConfig] = useState<WorkspaceConfig | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceInfo | null>(null);
  const [nativeWorkspace, setNativeWorkspace] = useState<NativeWorkspace | null>(null);
  const [pathInput, setPathInput] = useState("");
  const [trees, setTrees] = useState<Record<string, WorkspaceEntry[]>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set(["" ]));
  const [openFiles, setOpenFiles] = useState<Record<string, OpenFile>>({});
  const [activePath, setActivePath] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [searchResults, setSearchResults] = useState<WorkspaceSearchResult[]>([]);
  const [indexStatus, setIndexStatus] = useState<WorkspaceIndexMeta | null>(null);
  const [indexBusy, setIndexBusy] = useState(false);
  const [gitSnapshot, setGitSnapshot] = useState<WorkspaceGitSnapshot | null>(null);
  const [gitOpen, setGitOpen] = useState(false);
  const [tasks, setTasks] = useState<WorkspaceTask[]>([]);
  const [tasksOpen, setTasksOpen] = useState(false);
  const [diagnostics, setDiagnostics] = useState<WorkspaceDiagnostic[]>([]);
  const [completionItems, setCompletionItems] = useState<WorkspaceCompletion[]>([]);
  const [languageAvailable, setLanguageAvailable] = useState<boolean | null>(null);
  const [assistantOpen, setAssistantOpen] = useState(true);
  const [assistantDrawerOpen, setAssistantDrawerOpen] = useState(false);
  const [terminalOpen, setTerminalOpen] = useState(true);
  const [terminalTabs, setTerminalTabs] = useState<TerminalTab[]>([{ id: "terminal-1", label: "Terminal 1" }]);
  const [activeTerminalId, setActiveTerminalId] = useState("terminal-1");
  const [assistantPrompt, setAssistantPrompt] = useState("");
  const [assistantAction, setAssistantAction] = useState<AssistantAction>("ask");
  const [assistantResult, setAssistantResult] = useState<AssistantResponse | null>(null);
  const [applyingEdit, setApplyingEdit] = useState<string | null>(null);
  const [terminalContext, setTerminalContext] = useState("");
  const [includeTerminalContext, setIncludeTerminalContext] = useState(false);
  const [includeProjectContext, setIncludeProjectContext] = useState(true);
  const [selectedDirectory, setSelectedDirectory] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    typeof document !== "undefined" && document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light",
  );
  const editorRef = useRef<MonacoEditorInstance | null>(null);
  const saveFileRef = useRef<() => Promise<void>>(() => Promise.resolve());

  const activeFile = activePath ? openFiles[activePath] ?? null : null;
  const workspaceRootLabel = config?.root_name ?? "workspace root";
  const isNativeWorkspace = Boolean(nativeWorkspace && activeWorkspace?.id === nativeWorkspace.id);

  const fetchTree = useCallback(async (workspaceId: string, directory = "") => {
    if (nativeWorkspace && workspaceId === nativeWorkspace.id) return nativeWorkspace.tree(directory);
    const params = new URLSearchParams({ path: directory });
    return jsonRequest<{ path: string; entries: WorkspaceEntry[]; truncated: boolean }>(
      `/api/workspaces/${encodeURIComponent(workspaceId)}/tree?${params.toString()}`,
    );
  }, [nativeWorkspace]);

  const loadTree = useCallback(async (directory = "") => {
    if (!activeWorkspace) return;
    const payload = await fetchTree(activeWorkspace.id, directory);
    setTrees((current) => ({ ...current, [directory]: payload.entries }));
  }, [activeWorkspace, fetchTree]);

  const loadWorkspace = useCallback(async (workspace: WorkspaceInfo) => {
    setActiveWorkspace(workspace);
    setNativeWorkspace(null);
    setTrees({});
    setExpanded(new Set([""]));
    setOpenFiles({});
    setActivePath(null);
    setSearch("");
    setSearchResults([]);
    setIndexStatus(null);
    setGitSnapshot(null);
    setGitOpen(false);
    setTasks([]);
    setTasksOpen(false);
    setDiagnostics([]);
    setCompletionItems([]);
    setLanguageAvailable(null);
    setSelectedDirectory("");
    setAssistantDrawerOpen(false);
    setTerminalContext("");
    setIncludeTerminalContext(false);
    setTerminalTabs([{ id: "terminal-1", label: "Terminal 1" }]);
    setActiveTerminalId("terminal-1");
    setError(null);
    try {
      const payload = await fetchTree(workspace.id, "");
      setTrees({ "": payload.entries });
      void jsonRequest<WorkspaceIndexMeta>(`/api/workspaces/${encodeURIComponent(workspace.id)}/index`)
        .then(setIndexStatus)
        .catch(() => setIndexStatus(null));
      void jsonRequest<WorkspaceGitSnapshot>(`/api/workspaces/${encodeURIComponent(workspace.id)}/git`)
        .then(setGitSnapshot)
        .catch(() => setGitSnapshot({ available: false, branch: null, tracking: null, ahead: 0, behind: 0, clean: true, changes: [], diff: "", commits: [] }));
      void jsonRequest<{ tasks: WorkspaceTask[] }>(`/api/workspaces/${encodeURIComponent(workspace.id)}/tasks`)
        .then((payload) => setTasks(payload.tasks))
        .catch(() => setTasks([]));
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
      if (nativeWorkspace && activeWorkspace.id === nativeWorkspace.id) {
        void nativeWorkspace.search(search.trim())
          .then((results) => { if (!cancelled) setSearchResults(results); })
          .catch((reason) => { if (!cancelled) setError(reason instanceof Error ? reason.message : "couldn't search native folder"); });
        return;
      }
      const endpoint = indexStatus?.status === "ready"
        ? `/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/intelligence/search?q=${encodeURIComponent(search.trim())}&mode=all`
        : `/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/search?q=${encodeURIComponent(search.trim())}`;
      void jsonRequest<{ results: WorkspaceSearchResult[] }>(endpoint)
        .then((payload) => { if (!cancelled) setSearchResults(payload.results); })
        .catch((reason) => { if (!cancelled) setError(reason instanceof Error ? reason.message : "couldn't search workspace"); });
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [activeWorkspace, indexStatus?.status, nativeWorkspace, search]);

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
    if (!confirmDiscardUnsaved("open another workspace")) return;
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

  async function openNativeFolder() {
    if (!confirmDiscardUnsaved("open a browser folder")) return;
    setBusy(true);
    setError(null);
    try {
      const native = await chooseNativeWorkspace();
      const workspace: WorkspaceInfo = {
        id: native.id,
        relative_path: ".",
        name: native.name,
        created_at: new Date().toISOString(),
        last_opened_at: new Date().toISOString(),
        active: true,
      };
      setNativeWorkspace(native);
      setActiveWorkspace(workspace);
      setTrees({});
      setExpanded(new Set([""]));
      setOpenFiles({});
      setActivePath(null);
      setSearch("");
      setSearchResults([]);
      setIndexStatus(null);
      setGitSnapshot(null);
      setTasks([]);
      setDiagnostics([]);
      setCompletionItems([]);
      setLanguageAvailable(null);
      setSelectedDirectory("");
      setAssistantDrawerOpen(false);
      setTerminalContext("");
      setIncludeTerminalContext(false);
      setError(null);
      const tree = await native.tree("");
      setTrees({ "": tree.entries });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't open a native folder");
    } finally {
      setBusy(false);
    }
  }

  async function switchWorkspace(workspace: WorkspaceInfo) {
    if (!confirmDiscardUnsaved("switch workspaces")) return;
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
    if (!confirmDiscardUnsaved("close this workspace")) return;
    if (isNativeWorkspace) {
      setNativeWorkspace(null);
      setActiveWorkspace(null);
      setTrees({});
      setOpenFiles({});
      setActivePath(null);
      setDiagnostics([]);
      setCompletionItems([]);
      setLanguageAvailable(null);
      setSelectedDirectory("");
      setAssistantDrawerOpen(false);
      setTerminalContext("");
      setIncludeTerminalContext(false);
      setTasks([]);
      setTerminalTabs([{ id: "terminal-1", label: "Terminal 1" }]);
      setActiveTerminalId("terminal-1");
      return;
    }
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
      setTasks([]);
      setSelectedDirectory("");
      setAssistantDrawerOpen(false);
      setTerminalContext("");
      setIncludeTerminalContext(false);
      setTerminalTabs([{ id: "terminal-1", label: "Terminal 1" }]);
      setActiveTerminalId("terminal-1");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't close workspace");
    }
  }

  function confirmDiscardUnsaved(action: string, prefix = "") {
    const dirty = Object.values(openFiles).filter((file) => file.dirty && (!prefix || file.path === prefix || file.path.startsWith(`${prefix}/`)));
    if (dirty.length === 0) return true;
    const first = dirty[0].name;
    return window.confirm(`${first}${dirty.length > 1 ? ` and ${dirty.length - 1} other file${dirty.length === 2 ? "" : "s"}` : ""} has unsaved changes. Discard them and ${action}?`);
  }

  function closeFile(path: string) {
    const file = openFiles[path];
    if (!file || (file.dirty && !window.confirm(`Discard unsaved changes in ${file.name}?`))) return;
    setOpenFiles((current) => {
      const next = { ...current };
      delete next[path];
      return next;
    });
    if (activePath === path) setActivePath(null);
  }

  async function refresh() {
    if (!activeWorkspace) return;
    setBusy(true);
    try {
      await loadTree("");
      if (!isNativeWorkspace) {
        const git = await jsonRequest<WorkspaceGitSnapshot>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/git`);
        setGitSnapshot(git);
      }
      setExpanded((current) => new Set(current));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't refresh files");
    } finally {
      setBusy(false);
    }
  }

  async function buildProjectIndex() {
    if (!activeWorkspace) return;
    setIndexBusy(true);
    setError(null);
    try {
      const status = await jsonRequest<WorkspaceIndexMeta>(
        `/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/index`,
        { method: "POST" },
      );
      setIndexStatus(status);
      const timer = window.setInterval(() => {
        void jsonRequest<WorkspaceIndexMeta>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/index`)
          .then((next) => {
            setIndexStatus(next);
            if (next.status === "ready" || next.status === "error") {
              window.clearInterval(timer);
              setIndexBusy(false);
            }
          })
          .catch(() => {
            window.clearInterval(timer);
            setIndexBusy(false);
          });
      }, 500);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't index workspace");
      setIndexBusy(false);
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
      const file = nativeWorkspace && activeWorkspace.id === nativeWorkspace.id
        ? await nativeWorkspace.read(path)
        : await jsonRequest<WorkspaceFile>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/file?path=${encodeURIComponent(path)}`);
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
      const saved = nativeWorkspace && activeWorkspace.id === nativeWorkspace.id
        ? await nativeWorkspace.write(activeFile.path, activeFile.content, activeFile.sha256)
        : await jsonRequest<WorkspaceFile>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/file`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path: activeFile.path, content: activeFile.content, expectedSha256: activeFile.sha256 }),
          });
      setOpenFiles((current) => ({ ...current, [saved.path]: { ...saved, dirty: false } }));
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't save file");
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    saveFileRef.current = saveFile;
  });

  async function checkDiagnostics() {
    if (!activeWorkspace || !activeFile) return;
    setBusy(true);
    setError(null);
    try {
      const result = await jsonRequest<{ available: boolean; diagnostics: WorkspaceDiagnostic[] }>(
        `/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/language`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ operation: "diagnostics", path: activeFile.path, language: activeFile.language }),
        },
      );
      setLanguageAvailable(result.available);
      setDiagnostics(result.diagnostics ?? []);
      setCompletionItems([]);
      if (!result.available) setError("No local language server is configured for this file.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't check diagnostics");
    } finally {
      setBusy(false);
    }
  }

  async function requestCompletions() {
    if (!activeWorkspace || !activeFile || isNativeWorkspace) return;
    const position = editorRef.current?.getPosition();
    setBusy(true);
    setError(null);
    try {
      const result = await jsonRequest<{ available: boolean; items: WorkspaceCompletion[] }>(
        `/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/language`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            operation: "completion",
            path: activeFile.path,
            language: activeFile.language,
            line: position?.lineNumber ?? 1,
            column: position?.column ?? 1,
          }),
        },
      );
      setLanguageAvailable(result.available);
      setCompletionItems((result.items ?? []).slice(0, 24));
      if (!result.available) setError("No local language server is configured for this file.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't request completions");
    } finally {
      setBusy(false);
    }
  }

  function insertCompletion(item: WorkspaceCompletion) {
    const editor = editorRef.current;
    const selection = editor?.getSelection();
    if (!editor || !selection) return;
    editor.executeEdits("jinx-language-completion", [{ range: selection, text: item.insertText || item.label }]);
    setCompletionItems([]);
    setOpenFiles((current) => activePath && current[activePath] ? { ...current, [activePath]: { ...current[activePath], dirty: true } } : current);
  }

  const captureTerminalOutput = useCallback((data: string) => {
    setTerminalContext((current) => `${current}${data}`.slice(-8_000));
  }, []);

  function addTerminal() {
    const number = terminalTabs.length + 1;
    const tab = { id: `terminal-${Date.now()}`, label: `Terminal ${number}` };
    setTerminalTabs((current) => [...current, tab]);
    setActiveTerminalId(tab.id);
    setTerminalOpen(true);
  }

  function closeTerminal(id: string) {
    if (terminalTabs.length === 1) return;
    const next = terminalTabs.filter((tab) => tab.id !== id);
    setTerminalTabs(next);
    if (activeTerminalId === id) setActiveTerminalId(next[next.length - 1].id);
  }

  function selectedCode() {
    const editor = editorRef.current;
    const selection = editor?.getSelection();
    const model = editor?.getModel();
    if (!selection || !model || (selection.startLineNumber === selection.endLineNumber && selection.startColumn === selection.endColumn)) return "";
    return model.getValueInRange(selection);
  }

  async function askAssistant() {
    if (!activeWorkspace || !assistantPrompt.trim()) return;
    if (isNativeWorkspace && !activeFile) {
      setError("Open a file before asking Jinx about a browser-native folder.");
      return;
    }
    setBusy(true);
    setError(null);
    setAssistantResult(null);
    try {
      const result = await jsonRequest<AssistantResponse>(isNativeWorkspace ? "/api/workspaces/assist-inline" : `/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/assist`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: assistantAction,
          prompt: assistantPrompt.trim(),
          activeFile: activeFile?.path ?? null,
          selectedText: selectedCode() || null,
          referencedFiles: activeFile ? [activeFile.path] : [],
          terminalContext: includeTerminalContext && terminalContext ? terminalContext : null,
          contextQuery: assistantPrompt.trim(),
          includeProjectContext,
          ...(isNativeWorkspace ? { files: activeFile ? [{ path: activeFile.path, content: activeFile.content }] : [] } : {}),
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
      const saved = nativeWorkspace && activeWorkspace.id === nativeWorkspace.id
        ? await (async () => {
            const current = await nativeWorkspace.read(edit.path);
            if (current.sha256 !== edit.original_sha256) throw new Error("the file changed; reopen it before applying this proposal");
            return nativeWorkspace.write(edit.path, edit.proposed_content, edit.original_sha256);
          })()
        : await jsonRequest<WorkspaceFile>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/edits/apply`, {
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

  function discardAssistantEdit(path: string) {
    setAssistantResult((current) => current ? { ...current, edits: current.edits.filter((item) => item.path !== path) } : current);
  }

  async function createWorkspaceEntry(kind: "file" | "directory", parentPath = selectedDirectory) {
    if (!activeWorkspace) return;
    const name = window.prompt(kind === "file" ? "New file name" : "New folder name", kind === "file" ? "untitled.txt" : "new-folder");
    if (!name?.trim()) return;
    setBusy(true);
    setError(null);
    try {
      if (nativeWorkspace && activeWorkspace.id === nativeWorkspace.id) await nativeWorkspace.create(parentPath, name.trim(), kind);
      else await jsonRequest(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/entries`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ operation: "create", parentPath, name: name.trim(), kind }),
        });
      setExpanded((current) => new Set(current).add(parentPath));
      await loadTree(parentPath);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't create workspace entry");
    } finally {
      setBusy(false);
    }
  }

  function remapOpenFiles(oldPath: string, newPath: string) {
    setOpenFiles((current) => {
      const next: Record<string, OpenFile> = {};
      for (const [path, file] of Object.entries(current)) {
        const suffix = path === oldPath ? "" : path.startsWith(`${oldPath}/`) ? path.slice(oldPath.length) : null;
        if (suffix === null) next[path] = file;
        else {
          const nextPath = `${newPath}${suffix}`;
          next[nextPath] = { ...file, path: nextPath, name: nextPath.split("/").at(-1) ?? file.name };
        }
      }
      return next;
    });
    if (activePath === oldPath || activePath?.startsWith(`${oldPath}/`)) {
      setActivePath(`${newPath}${activePath.slice(oldPath.length)}`);
    }
  }

  async function renameWorkspaceEntry(entry: WorkspaceEntry) {
    if (!activeWorkspace || !confirmDiscardUnsaved("rename it", entry.path)) return;
    const name = window.prompt(`Rename ${entry.kind === "directory" ? "folder" : "file"}`, entry.name);
    if (!name?.trim() || name.trim() === entry.name) return;
    setBusy(true);
    setError(null);
    try {
      const payload = nativeWorkspace && activeWorkspace.id === nativeWorkspace.id
        ? { entry: await nativeWorkspace.rename(entry.path, name.trim()) }
        : await jsonRequest<{ entry: WorkspaceEntry }>(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/entries`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ operation: "rename", path: entry.path, name: name.trim() }),
          });
      remapOpenFiles(entry.path, payload.entry.path);
      setSelectedDirectory((current) => current === entry.path ? payload.entry.path : current.startsWith(`${entry.path}/`) ? `${payload.entry.path}${current.slice(entry.path.length)}` : current);
      setTrees({});
      setExpanded(new Set([""]));
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't rename workspace entry");
    } finally {
      setBusy(false);
    }
  }

  async function deleteWorkspaceEntry(entry: WorkspaceEntry) {
    if (!activeWorkspace || !confirmDiscardUnsaved("delete it", entry.path)) return;
    const prompt = entry.kind === "directory" ? `Delete folder ${entry.name} and everything inside it?` : `Delete ${entry.name}?`;
    if (!window.confirm(prompt)) return;
    setBusy(true);
    setError(null);
    try {
      if (nativeWorkspace && activeWorkspace.id === nativeWorkspace.id) await nativeWorkspace.delete(entry.path);
      else await jsonRequest(`/api/workspaces/${encodeURIComponent(activeWorkspace.id)}/entries`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ operation: "delete", path: entry.path }),
        });
      setOpenFiles((current) => Object.fromEntries(Object.entries(current).filter(([path]) => path !== entry.path && !path.startsWith(`${entry.path}/`))));
      if (activePath === entry.path || activePath?.startsWith(`${entry.path}/`)) setActivePath(null);
      if (selectedDirectory === entry.path || selectedDirectory.startsWith(`${entry.path}/`)) setSelectedDirectory("");
      setTrees({});
      setExpanded(new Set([""]));
      await loadTree("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "couldn't delete workspace entry");
    } finally {
      setBusy(false);
    }
  }

  async function renameActiveFile() {
    if (activeFile) await renameWorkspaceEntry({ name: activeFile.name, path: activeFile.path, kind: "file", size: activeFile.size, modified_at: activeFile.modified_at, language: activeFile.language });
  }

  async function deleteActiveFile() {
    if (activeFile) await deleteWorkspaceEntry({ name: activeFile.name, path: activeFile.path, kind: "file", size: activeFile.size, modified_at: activeFile.modified_at, language: activeFile.language });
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
          <div className="group flex min-h-8 items-center rounded-md hover:bg-accent">
          <button
            type="button"
            className={cn(
              "flex min-h-8 min-w-0 flex-1 items-center gap-1.5 rounded-md px-2 text-left text-sm text-muted-foreground transition-colors hover:text-accent-foreground",
              activePath === entry.path && "bg-accent text-accent-foreground",
            )}
            style={{ paddingLeft: `${8 + depth * 14}px` }}
            onClick={() => { if (isDirectory) setSelectedDirectory(entry.path); void openFile(entry); }}
          >
            {isDirectory ? (isOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />) : <span className="size-3.5" />}
            {isDirectory ? (isOpen ? <FolderOpen className="size-4 text-muted-foreground" /> : <Folder className="size-4 text-muted-foreground" />) : fileIcon(entry)}
            <span className="truncate">{entry.name}</span>
          </button>
          <div className="mr-1 hidden items-center gap-0.5 group-hover:flex group-focus-within:flex">
            <Button variant="ghost" size="icon" className="size-6" aria-label={`Rename ${entry.name}`} title={`Rename ${entry.name}`} onClick={() => void renameWorkspaceEntry(entry)}><Pencil className="size-3" /></Button>
            <Button variant="ghost" size="icon" className="size-6 text-destructive hover:text-destructive" aria-label={`Delete ${entry.name}`} title={`Delete ${entry.name}`} onClick={() => void deleteWorkspaceEntry(entry)}><Trash2 className="size-3" /></Button>
          </div>
          </div>
          {isOpen && nested.length > 0 && renderEntries(nested, depth + 1)}
        </div>
      );
    });
  }

  const assistantPanelBody = (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
        <div className="flex flex-wrap gap-1.5">{([ ["ask", "Ask Jinx"], ["explain", "Explain"], ["fix", "Fix"], ["refactor", "Refactor"], ["tests", "Add tests"], ["document", "Document"], ["plan", "Plan"] ] as const).map(([action, label]) => <Button key={action} type="button" variant={assistantAction === action ? "secondary" : "ghost"} size="sm" className="h-7 px-2 text-xs" onClick={() => setAssistantAction(action)}>{label}</Button>)}</div>
        {!assistantResult && <p className="mt-6 text-center text-xs leading-5 text-muted-foreground">Select code or open a file, then ask Jinx for an explanation or a proposed change.</p>}
        {assistantResult && <div className="space-y-3 text-sm"><p className="whitespace-pre-wrap leading-5">{assistantResult.answer}</p><p className="text-[11px] text-muted-foreground">{assistantResult.model} · context: {assistantResult.files_considered.length ? assistantResult.files_considered.join(", ") : "none"}</p>{assistantResult.retrieved_files?.length > 0 && <p className="text-[11px] text-muted-foreground">Project context: {assistantResult.retrieved_files.join(", ")}</p>}{assistantResult.steps?.length > 0 && <div><p className="mb-1 text-xs font-medium">Proposed steps</p><ol className="list-decimal space-y-1 pl-4 text-xs text-muted-foreground">{assistantResult.steps.map((step, index) => <li key={`${step}:${index}`}>{step}</li>)}</ol></div>}{assistantResult.commands?.length > 0 && <div><p className="mb-1 text-xs font-medium">Suggested commands · review before running</p><div className="space-y-1">{assistantResult.commands.map((item) => <div key={item.command} className="flex items-center gap-2"><code className="min-w-0 flex-1 truncate rounded bg-muted px-1.5 py-1 text-[10px]">{item.command}</code><Button variant="ghost" size="icon" className="size-6" aria-label={`Copy ${item.command}`} onClick={() => void navigator.clipboard?.writeText(item.command)}><Clipboard className="size-3" /></Button></div>)}</div></div>}{assistantResult.edits.map((edit) => <div key={edit.path} className="space-y-2 rounded-md border border-border bg-background p-2"><div className="flex items-center gap-2"><FileCode2 className="size-3.5" /><span className="min-w-0 flex-1 truncate text-xs font-medium">{edit.path}</span><Button size="sm" variant="outline" className="h-7 px-2 text-xs" onClick={() => discardAssistantEdit(edit.path)}>Discard</Button><Button size="sm" className="h-7 px-2 text-xs" onClick={() => void applyAssistantEdit(edit)} disabled={applyingEdit === edit.path}>{applyingEdit === edit.path ? "Applying…" : "Apply"}</Button></div><p className="text-xs text-muted-foreground">{edit.rationale || "Proposed change"}</p><pre className="max-h-48 overflow-auto rounded bg-muted p-2 text-[10px] leading-4"><code>{edit.diff}</code></pre></div>)}</div>}
      </div>
      <form className="shrink-0 space-y-2 border-t border-border p-3" onSubmit={(event) => { event.preventDefault(); void askAssistant(); }}>
        <Input value={assistantPrompt} onChange={(event) => setAssistantPrompt(event.target.value)} placeholder={isNativeWorkspace ? "Ask Jinx about the open file…" : "Ask about this workspace…"} aria-label="Ask Jinx about this workspace" />
        <label className="flex items-center gap-2 text-[11px] text-muted-foreground"><input type="checkbox" checked={includeProjectContext} onChange={(event) => setIncludeProjectContext(event.target.checked)} disabled={isNativeWorkspace || indexStatus?.status !== "ready"} />Use indexed project context</label>
        <label className="flex items-center gap-2 text-[11px] text-muted-foreground"><input type="checkbox" checked={includeTerminalContext} onChange={(event) => setIncludeTerminalContext(event.target.checked)} disabled={isNativeWorkspace || !terminalContext} />Include recent terminal output</label>
        {terminalContext && <div className="flex items-center justify-between gap-2 text-[10px] text-muted-foreground"><span>Captured terminal output is opt-in.</span><button type="button" className="underline underline-offset-2 hover:text-foreground" onClick={() => { setTerminalContext(""); setIncludeTerminalContext(false); }}>Clear</button></div>}
        <Button type="submit" className="w-full" disabled={busy || !assistantPrompt.trim()}>{busy ? "Thinking…" : "Ask Jinx"}</Button>
      </form>
    </>
  );

  return (
    <section className="flex min-h-[calc(100dvh-3rem)] min-w-0 flex-1 flex-col bg-background">
      <div className="flex min-h-14 shrink-0 items-center gap-3 border-b border-border px-4 sm:px-6">
        <Code2 className="size-4 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium">{activeWorkspace?.name ?? "Code workspace"}</p>
          <p className="truncate text-xs text-muted-foreground">
            {activeWorkspace ? (isNativeWorkspace ? "Browser-native folder" : `${workspaceRootLabel}/${activeWorkspace.relative_path || ""}`) : `Projects inside ${workspaceRootLabel}`}
          </p>
        </div>
        {activeWorkspace && <div className="ml-auto flex items-center gap-1.5">
          {!isNativeWorkspace && <span className="hidden text-[11px] text-muted-foreground sm:inline">
            {indexStatus?.status === "ready" ? `${indexStatus.indexed_files} files indexed` : indexStatus?.status === "running" || indexStatus?.status === "queued" ? "Indexing…" : "Project index off"}
          </span>}
          {!isNativeWorkspace && <Button variant="ghost" size="sm" className="h-8 gap-1.5 px-2 text-xs" onClick={() => void buildProjectIndex()} disabled={indexBusy} title="Build local project index"><SearchCode className={cn("size-3.5", indexBusy && "animate-pulse")} />{indexBusy ? "Indexing…" : "Index"}</Button>}
          {gitSnapshot?.available && <Button variant="ghost" size="sm" className="h-8 gap-1.5 px-2 text-xs" onClick={() => setGitOpen((value) => !value)} title="Show local Git status"><GitBranch className="size-3.5" />{gitSnapshot.branch ?? "Git"}{gitSnapshot.changes.length > 0 && <span className="rounded-full bg-muted px-1.5 text-[10px]">{gitSnapshot.changes.length}</span>}</Button>}
          {tasks.length > 0 && <Button variant="ghost" size="sm" className="h-8 gap-1.5 px-2 text-xs" onClick={() => setTasksOpen((value) => !value)} title="Show discovered project tasks"><TerminalSquare className="size-3.5" />Tasks</Button>}
          <Button variant="ghost" size="sm" className="h-8 gap-1.5 px-2 text-xs xl:hidden" onClick={() => setAssistantDrawerOpen(true)}><Code2 className="size-3.5" />Jinx</Button>
          <Button variant="ghost" size="icon" aria-label="Refresh files" onClick={() => void refresh()} disabled={busy}><RefreshCw className={cn("size-4", busy && "animate-spin")} /></Button>
        </div>}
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
          <div className="flex flex-wrap items-center gap-3 text-sm"><Button type="button" variant="outline" onClick={() => void openNativeFolder()} disabled={busy}>Choose folder on this computer</Button><span className="text-xs text-muted-foreground">Browser-native fallback; terminal and project indexing require the configured mount.</span></div>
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
          <div
            className={cn(
              "relative grid min-h-0 flex-1 grid-cols-[minmax(180px,220px)_minmax(0,1fr)]",
              assistantOpen && "xl:grid-cols-[minmax(180px,220px)_minmax(0,1fr)_minmax(280px,360px)]",
            )}
          >
              <aside className="flex min-h-0 flex-col border-r border-border bg-muted/20">
                <div className="flex min-h-11 items-center gap-2 border-b border-border px-3">
                  <span className="text-xs font-medium text-muted-foreground">Files</span>
                  <div className="ml-auto flex items-center gap-1">
                    <Button variant="ghost" size="icon" className="size-7" aria-label="New file" title="New file" onClick={() => void createWorkspaceEntry("file")}><FilePlus2 className="size-3.5" /></Button>
                    <Button variant="ghost" size="icon" className="size-7" aria-label="New folder" title="New folder" onClick={() => void createWorkspaceEntry("directory")}><FolderPlus className="size-3.5" /></Button>
                    <Button variant="ghost" size="icon" className="size-7" aria-label="Refresh files" onClick={() => void refresh()}><RefreshCw className="size-3.5" /></Button>
                  </div>
                </div>
                <div className="border-b border-border p-2"><Input value={search} onChange={(event) => setSearch(event.target.value)} placeholder={indexStatus?.status === "ready" ? "Search project and symbols" : "Filter files"} className="h-8 text-xs" aria-label="Filter files" /></div>
                {gitOpen && gitSnapshot?.available && <div className="max-h-64 overflow-y-auto border-b border-border bg-background p-2 text-[11px]"><div className="flex items-center justify-between gap-2"><span className="font-medium">{gitSnapshot.branch}</span><span className={gitSnapshot.clean ? "text-muted-foreground" : "text-foreground"}>{gitSnapshot.clean ? "clean" : `${gitSnapshot.changes.length} change${gitSnapshot.changes.length === 1 ? "" : "s"}`}</span></div>{gitSnapshot.changes.length > 0 && <div className="mt-2 space-y-1">{gitSnapshot.changes.slice(0, 20).map((change) => <div key={`${change.code}:${change.path}`} className="flex gap-2"><code className="w-5 text-muted-foreground">{change.code}</code><span className="truncate">{change.path}</span></div>)}</div>}{gitSnapshot.commits.length > 0 && <div className="mt-3 border-t border-border pt-2"><p className="mb-1 text-muted-foreground">Recent commits</p>{gitSnapshot.commits.slice(0, 3).map((commit) => <p key={commit.sha} className="truncate">{commit.subject}</p>)}</div>}</div>}
                {tasksOpen && tasks.length > 0 && <div className="max-h-64 overflow-y-auto border-b border-border bg-background p-2 text-[11px]"><p className="mb-2 text-muted-foreground">Detected commands (copy into a terminal to run)</p><div className="space-y-1.5">{tasks.map((task) => <div key={task.id} className="flex items-center gap-2"><span className="min-w-0 flex-1 truncate">{task.label}</span><code className="max-w-[55%] truncate text-muted-foreground">{task.command}</code><Button variant="ghost" size="icon" className="size-6 shrink-0" aria-label={`Copy ${task.command}`} onClick={() => void navigator.clipboard?.writeText(task.command)}><Clipboard className="size-3" /></Button></div>)}</div></div>}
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
                      <Button variant="ghost" size="icon" className="mr-1 size-6" onClick={() => closeFile(file.path)} aria-label={`Close ${file.name}`}><X className="size-3" /></Button>
                    </div>
                  ))}
                  {activeFile && <div className="ml-auto mr-2 flex items-center gap-1"><Button variant="ghost" size="sm" className="h-7 px-2 text-[11px]" onClick={() => void checkDiagnostics()} disabled={busy} title="Check with configured local language server">Check{languageAvailable === true && diagnostics.length > 0 ? ` · ${diagnostics.length}` : ""}</Button>{!isNativeWorkspace && <Button variant="ghost" size="sm" className="h-7 px-2 text-[11px]" onClick={() => void requestCompletions()} disabled={busy} title="Request completions from the configured local language server">Suggest</Button>}<Button variant="ghost" size="icon" className="size-7" aria-label="Rename active file" title="Rename active file" onClick={() => void renameActiveFile()} disabled={busy}><Pencil className="size-3.5" /></Button><Button variant="ghost" size="icon" className="size-7 text-destructive hover:text-destructive" aria-label="Delete active file" title="Delete active file" onClick={() => void deleteActiveFile()} disabled={busy}><Trash2 className="size-3.5" /></Button>{activeFile.dirty && <Button variant="ghost" size="sm" className="gap-2" onClick={() => void saveFile()} disabled={busy}><Save className="size-3.5" />Save</Button>}</div>}
                </div>
                <div className="min-h-0 flex-1">
                  {activeFile ? <div className="flex h-full min-h-0 flex-col">{completionItems.length > 0 && <div className="max-h-28 shrink-0 overflow-y-auto border-b border-border bg-muted/20 px-2 py-1">{completionItems.map((item, index) => <button key={`${item.label}:${index}`} type="button" className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-[11px] hover:bg-accent" onClick={() => insertCompletion(item)}><span className="truncate font-medium">{item.label}</span>{item.detail && <span className="truncate text-muted-foreground">{item.detail}</span>}</button>)}</div>}<div className="min-h-0 flex-1"><Editor height="100%" theme={theme === "dark" ? "vs-dark" : "light"} language={activeFile.language} path={activeFile.path} value={activeFile.content} onMount={(editor, monaco) => { const instance = editor as unknown as MonacoEditorInstance; editorRef.current = instance; instance.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => { void saveFileRef.current(); }); }} onChange={updateFile} options={{ automaticLayout: true, minimap: { enabled: false }, fontSize: 13, lineNumbers: "on", padding: { top: 12 }, scrollBeyondLastLine: false }} /></div>{diagnostics.length > 0 && <div className="max-h-24 shrink-0 overflow-y-auto border-t border-border bg-destructive/5 px-3 py-2 text-[11px] text-destructive">{diagnostics.slice(0, 20).map((diagnostic, index) => <p key={`${diagnostic.message}:${index}`}>{diagnostic.range?.start?.line !== undefined ? `${diagnostic.range.start.line + 1}: ` : ""}{diagnostic.message ?? "Language-server diagnostic"}</p>)}</div>}</div> : <div className="grid h-full place-items-center text-sm text-muted-foreground"><div className="text-center"><Code2 className="mx-auto mb-3 size-8 opacity-40" /><p>Choose a file to start editing.</p></div></div>}
                </div>
              </div>
          {assistantOpen ? <aside className="hidden min-h-0 flex-col border-l border-border bg-muted/10 xl:flex">
              <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border px-3 text-xs font-medium"><Code2 className="size-3.5" />Jinx assistant<span className="ml-auto text-muted-foreground">local</span><Button variant="ghost" size="icon" className="size-7" aria-label="Hide Jinx assistant" onClick={() => setAssistantOpen(false)}><PanelRight className="size-3.5" /></Button></div>
              {assistantPanelBody}
            </aside> : <Button variant="outline" size="sm" className="absolute bottom-14 right-4 z-10 hidden xl:flex" onClick={() => setAssistantOpen(true)}>Show Jinx</Button>}
          {assistantDrawerOpen && <aside className="absolute inset-2 z-20 flex min-h-0 flex-col border border-border bg-background shadow-lg xl:hidden" aria-label="Jinx assistant">
            <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border px-3 text-xs font-medium"><Code2 className="size-3.5" />Jinx assistant<span className="ml-auto text-muted-foreground">local</span><Button variant="ghost" size="icon" className="size-7" aria-label="Close Jinx assistant" onClick={() => setAssistantDrawerOpen(false)}><X className="size-3.5" /></Button></div>
            {assistantPanelBody}
          </aside>}
          </div>

          <div className={cn("shrink-0 border-t border-border bg-muted/10", terminalOpen ? "h-44" : "h-10")}>
            <div className="flex h-10 items-center gap-1 border-b border-border px-3">
              <button type="button" onClick={() => setTerminalOpen((value) => !value)} className="flex h-10 items-center gap-2 px-1 text-left text-xs font-medium text-muted-foreground hover:text-foreground"><TerminalSquare className="size-3.5" />Terminal</button>
              {terminalOpen && terminalTabs.map((tab) => <div key={tab.id} className={cn("group flex h-7 items-center gap-1 rounded px-2 text-[11px]", activeTerminalId === tab.id ? "bg-background text-foreground" : "text-muted-foreground hover:bg-accent/50")}><button type="button" onClick={() => setActiveTerminalId(tab.id)}>{tab.label}</button>{terminalTabs.length > 1 && <button type="button" className="opacity-60 hover:opacity-100" aria-label={`Close ${tab.label}`} onClick={() => closeTerminal(tab.id)}><X className="size-3" /></button>}</div>)}
              {terminalOpen && <Button variant="ghost" size="icon" className="ml-1 size-7" aria-label="New terminal" title="New terminal" onClick={addTerminal}><Plus className="size-3.5" /></Button>}
              <button type="button" onClick={() => setTerminalOpen((value) => !value)} className="ml-auto px-1 text-[11px] text-muted-foreground hover:text-foreground">{terminalOpen ? "Hide" : "Show"}</button>
            </div>
            {terminalOpen && (isNativeWorkspace ? <div className="grid h-[calc(100%-2.5rem)] place-items-center px-4 text-center text-[11px] text-muted-foreground">Terminal sessions require a configured workspace mount. Close this folder and open a mounted workspace to run local commands.</div> : terminalTabs.map((tab) => <div key={tab.id} className={cn("h-[calc(100%-2.5rem)]", activeTerminalId === tab.id ? "block" : "hidden")}><WorkspaceTerminal workspaceId={activeWorkspace.id} onError={setError} onOutput={captureTerminalOutput} /></div>))}
          </div>
        </div>
      )}
    </section>
  );
}
