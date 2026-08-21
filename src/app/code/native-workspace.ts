/* Browser-native folder access fallback for Chromium's File System Access API.
 * It is intentionally a separate provider: it never sends an absolute path to
 * FastAPI and does not pretend that a browser handle can power a remote PTY.
 */

const IGNORED_DIRECTORIES = new Set([".git", ".hg", ".svn", ".next", ".nuxt", ".turbo", "node_modules", "dist", "build", "coverage", "__pycache__", ".venv", "venv"]);
const MAX_FILE_BYTES = 2 * 1024 * 1024;

export interface NativeEntry {
  name: string;
  path: string;
  kind: "file" | "directory";
  size: number | null;
  modified_at: number;
  language: string | null;
}

export interface NativeFile {
  path: string;
  name: string;
  language: string;
  content: string;
  size: number;
  sha256: string;
  modified_at: number;
}

type DirectoryHandle = FileSystemDirectoryHandle & {
  entries?: () => AsyncIterableIterator<[string, FileSystemHandle]>;
};

function normalize(path: string): string {
  const parts = path.replaceAll("\\", "/").split("/").filter(Boolean);
  if (parts.some((part) => part === ".." || part === "." || part.includes("\0"))) throw new Error("path traversal is not allowed");
  return parts.join("/");
}

function language(name: string): string {
  const suffix = name.toLowerCase().split(".").pop() ?? "";
  return ({ py: "python", ts: "typescript", tsx: "typescript", js: "javascript", jsx: "javascript", json: "json", css: "css", scss: "scss", html: "html", md: "markdown", yml: "yaml", yaml: "yaml", sh: "shell", sql: "sql", go: "go", rs: "rust", java: "java", kt: "kotlin" } as Record<string, string>)[suffix] ?? "plaintext";
}

async function hash(content: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", content);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function childDirectory(root: DirectoryHandle, path: string): Promise<DirectoryHandle> {
  let current = root;
  for (const part of normalize(path).split("/").filter(Boolean)) current = await current.getDirectoryHandle(part);
  return current;
}

export class NativeWorkspace {
  readonly id: string;
  readonly name: string;
  private readonly root: DirectoryHandle;

  constructor(root: DirectoryHandle) {
    this.root = root;
    this.name = root.name;
    this.id = `native:${root.name}:${Date.now()}`;
  }

  async tree(path = ""): Promise<{ path: string; entries: NativeEntry[]; truncated: boolean }> {
    const normalized = normalize(path);
    const directory = await childDirectory(this.root, normalized);
    const entries: NativeEntry[] = [];
    if (!directory.entries) throw new Error("this browser does not support folder iteration");
    for await (const [name, handle] of directory.entries()) {
      if (handle.kind === "directory" && IGNORED_DIRECTORIES.has(name)) continue;
      let size: number | null = null;
      let modified = Date.now();
      if (handle.kind === "file") {
        const file = await (handle as FileSystemFileHandle).getFile();
        size = file.size;
        modified = file.lastModified;
      }
      entries.push({ name, path: [normalized, name].filter(Boolean).join("/"), kind: handle.kind, size, modified_at: modified, language: handle.kind === "file" ? language(name) : null });
      if (entries.length >= 500) break;
    }
    entries.sort((a, b) => Number(b.kind === "file") - Number(a.kind === "file") || a.name.localeCompare(b.name));
    return { path: normalized, entries, truncated: entries.length >= 500 };
  }

  async read(path: string): Promise<NativeFile> {
    const normalized = normalize(path);
    if (!normalized) throw new Error("a file path is required");
    const parts = normalized.split("/");
    const directory = await childDirectory(this.root, parts.slice(0, -1).join("/"));
    const handle = await directory.getFileHandle(parts.at(-1)!);
    const file = await handle.getFile();
    if (file.size > MAX_FILE_BYTES) throw new Error("file is larger than 2 MB");
    const buffer = await file.arrayBuffer();
    const bytes = new Uint8Array(buffer);
    if (bytes.includes(0)) throw new Error("binary files are not editable");
    return { path: normalized, name: file.name, language: language(file.name), content: new TextDecoder().decode(buffer), size: file.size, sha256: await hash(buffer), modified_at: file.lastModified };
  }

  async write(path: string, content: string, expectedSha256: string | null): Promise<NativeFile> {
    const current = await this.read(path);
    if (expectedSha256 && current.sha256 !== expectedSha256) throw new Error("file changed since it was opened");
    const parts = normalize(path).split("/");
    const directory = await childDirectory(this.root, parts.slice(0, -1).join("/"));
    const handle = await directory.getFileHandle(parts.at(-1)!, { create: false });
    const writable = await handle.createWritable();
    try { await writable.write(content); } finally { await writable.close(); }
    return this.read(path);
  }

  async create(parentPath: string, name: string, kind: "file" | "directory"): Promise<NativeEntry> {
    if (!name || name.includes("/") || name.includes("\\") || name === "." || name === "..") throw new Error("entry name is invalid");
    const directory = await childDirectory(this.root, parentPath);
    if (kind === "directory") await directory.getDirectoryHandle(name, { create: true });
    else await directory.getFileHandle(name, { create: true });
    return { name, path: [normalize(parentPath), name].filter(Boolean).join("/"), kind, size: kind === "file" ? 0 : null, modified_at: Date.now(), language: kind === "file" ? language(name) : null };
  }

  async rename(path: string, name: string): Promise<NativeEntry> {
    if (!name || name.includes("/") || name.includes("\\") || name === "." || name === "..") throw new Error("entry name is invalid");
    const normalized = normalize(path);
    const parts = normalized.split("/");
    const parent = await childDirectory(this.root, parts.slice(0, -1).join("/"));
    const source = await parent.getFileHandle(parts.at(-1)!).catch(() => parent.getDirectoryHandle(parts.at(-1)!));
    const targetPath = [parts.slice(0, -1).join("/"), name].filter(Boolean).join("/");
    if ("move" in source && typeof source.move === "function") {
      await source.move(parent, name);
    } else {
      throw new Error("this browser does not support native rename; use the mounted workspace instead");
    }
    return { name, path: targetPath, kind: source.kind, size: null, modified_at: Date.now(), language: source.kind === "file" ? language(name) : null };
  }

  async delete(path: string): Promise<void> {
    const normalized = normalize(path);
    const parts = normalized.split("/");
    const parent = await childDirectory(this.root, parts.slice(0, -1).join("/"));
    await parent.removeEntry(parts.at(-1)!, { recursive: true });
  }

  async search(query: string): Promise<Array<{ path: string; line: number | null; preview: string }>> {
    const needle = query.trim().toLocaleLowerCase();
    if (needle.length < 2) return [];
    const results: Array<{ path: string; line: number | null; preview: string }> = [];
    const queue = [""];
    while (queue.length > 0 && results.length < 100) {
      const directory = queue.shift()!;
      const tree = await this.tree(directory);
      for (const entry of tree.entries) {
        if (entry.kind === "directory") { queue.push(entry.path); continue; }
        if ((entry.size ?? 0) > 512 * 1024) continue;
        try {
          const file = await this.read(entry.path);
          const index = file.content.toLocaleLowerCase().indexOf(needle);
          if (index < 0 && !entry.path.toLocaleLowerCase().includes(needle)) continue;
          results.push({ path: entry.path, line: index >= 0 ? file.content.slice(0, index).split("\n").length : null, preview: index >= 0 ? file.content.slice(Math.max(0, index - 80), index + 140).replace(/\s+/g, " ") : "path match" });
        } catch { /* skip unreadable/binary entries */ }
      }
    }
    return results;
  }
}

export async function chooseNativeWorkspace(): Promise<NativeWorkspace> {
  const picker = (window as Window & { showDirectoryPicker?: () => Promise<DirectoryHandle> }).showDirectoryPicker;
  if (!picker) throw new Error("This browser cannot open native folders; configure the workspace mount instead.");
  return new NativeWorkspace(await picker());
}
