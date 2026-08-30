import { renderToStaticMarkup } from "react-dom/server";
import { MessageSquare } from "lucide-react";
import { describe, expect, it, vi } from "vitest";

// This test is executed by the repository-root Vitest config, which does not
// inherit the desktop Vite alias. Keep the shared primitives importable from
// both runners without coupling the root test runner to desktop config.
import { WorkspaceHeader } from "../../src/components/layout/WorkspaceHeader";
import { WorkspaceMobileNavigation, WorkspaceRail } from "../../src/components/layout/WorkspaceRail";

const items = [
  { id: "chat", label: "Chat", Icon: MessageSquare },
  { id: "models", label: "Model Library", Icon: MessageSquare },
  { id: "settings", label: "Settings", Icon: MessageSquare },
] as const;

describe("workspace shell primitives", () => {
  it("keeps mobile navigation callback-driven and exposes the active route", () => {
    const markup = renderToStaticMarkup(
      <WorkspaceMobileNavigation items={items} activeId="models" onNavigate={vi.fn()} />,
    );

    expect(markup).toContain("aria-label=\"Primary\"");
    expect(markup).toContain("aria-current=\"page\"");
    expect(markup).toContain("Model Library");
    expect(markup).toContain("Chat");
  });

  it("uses the web rail width and does not require route APIs", () => {
    const markup = renderToStaticMarkup(
      <WorkspaceRail items={items} activeId="models" onNavigate={vi.fn()} onHome={vi.fn()} settingsId="settings" />,
    );

    expect(markup).toContain("w-[4.25rem]");
    expect(markup).toContain("aria-label=\"Workspace navigation\"");
    expect(markup).toContain("Expand navigation");
    expect(markup).toContain("Model Library");
  });

  it("keeps the shared header height and semantic surface token", () => {
    const markup = renderToStaticMarkup(<WorkspaceHeader start={<span>Chat</span>} end={<span>Runtime</span>} />);

    expect(markup).toContain("min-h-12");
    expect(markup).toContain("bg-background");
    expect(markup).toContain("Runtime");
  });
});
