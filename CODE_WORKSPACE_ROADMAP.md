# Code workspace expansion

The first Code workspace commit shipped the mount-scoped editor, PTY terminal,
local assistant, and hash-guarded diffs. The follow-on expansion keeps the
same boundaries and adds the deferred capabilities in reversible slices.

## Delivered

1. **Workspace foundation** — configured/bind-mounted roots, lazy files,
   Monaco, terminal, local Ollama context, and explicit diff application.
2. **Project intelligence** — bounded SQLite index with lightweight symbols,
   lexical references, background rebuild/status, and opt-in assistant context
   retrieval. It is not an embedding service and never indexes ignored or
   binary/generated directories.
3. **Local Git awareness** — read-only branch/status/diff/history inspection.
   No remote, push, hooks, staging, or AI-triggered Git command exists.
4. **Toolchain and language services** — discovered npm/Make/Python tasks are
   shown as copyable user commands. Optional LSP diagnostics/completion use
   only the owner-configured `JINX_LSP_COMMANDS` map and short-lived stdio
   processes.
5. **Multi-terminal and agent proposals** — multiple explicit PTY tabs and a
   plan action that returns ordered steps and display-only command suggestions.
   AI still cannot execute commands or apply edits without user action.
6. **Native folder fallback** — Chromium's File System Access API can open a
   folder without exposing its absolute path to FastAPI. It supports browsing,
   editing, search, rename, and delete in the browser; terminal, indexing, and
   server-side AI remain intentionally unavailable until the folder is placed
   under the configured mount.
7. **Interaction hardening** — the assistant is reachable through a responsive
   narrow-screen drawer, terminal output is included only through an explicit
   opt-in, explorer actions work for files and folders, Cmd/Ctrl+S saves the
   active editor, and workspace/file navigation guards against discarding
   unsaved edits. These safeguards remain client-side presentation behavior;
   hash checks and local path validation stay enforced by the backend/native
   filesystem boundary.

## Deliberately not automatic

Debugger adapters/breakpoints, remote development, GitHub/cloud integrations,
embeddings, autonomous shell execution, and background agent loops remain
explicit future work. The provider and context abstractions leave room for
them without weakening the local-only safety boundary. In particular, “local
Git awareness” means inspection only; Jinx does not stage, commit, push, run
hooks, or let an assistant invoke a command.
