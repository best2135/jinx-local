import { notFound } from "next/navigation";

import { Badge, Button, EmptyState, Field, InlineNotice, PageHeader, Panel, Toolbar } from "@/components/ui/Primitives";

export default function DesignSystemPage() {
  if (process.env.NODE_ENV === "production") notFound();

  return (
    <div className="app-page mx-auto w-full max-w-5xl space-y-10 px-5 py-8 sm:px-8">
      <PageHeader>
        <div>
          <p className="mono-label">Development harness</p>
          <h1 className="page-title mt-1">Jinx interface states</h1>
        </div>
        <Badge tone="info">Not in production navigation</Badge>
      </PageHeader>

      <Panel className="space-y-5 p-5">
        <h2 className="section-title">Actions</h2>
        <Toolbar className="flex-wrap">
          <Button>Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Danger</Button>
          <Button loading>Working</Button>
          <Button disabled>Disabled</Button>
        </Toolbar>
      </Panel>

      <Panel className="grid gap-5 p-5 md:grid-cols-2">
        <Field label="Model alias" htmlFor="harness-input" description="A compact field with supporting copy.">
          <input id="harness-input" name="harness_model" autoComplete="off" className="field-control" placeholder="Example: gemma3:1b…" />
        </Field>
        <div className="space-y-2">
          <p className="field-label">Status</p>
          <div className="flex flex-wrap gap-2">
            <Badge>Local</Badge>
            <Badge tone="success">Ready</Badge>
            <Badge tone="warning">Loading</Badge>
            <Badge tone="danger">Unavailable</Badge>
          </div>
        </div>
      </Panel>

      <div className="grid gap-3 md:grid-cols-2">
        <InlineNotice tone="info">Model metadata is stored on this machine.</InlineNotice>
        <InlineNotice tone="success">Ollama is ready.</InlineNotice>
        <InlineNotice tone="warning">A download is still running.</InlineNotice>
        <InlineNotice tone="danger">ComfyUI could not be reached.</InlineNotice>
      </div>

      <EmptyState className="border-y border-border-subtle">
        <h2 className="section-title">No generated media yet</h2>
        <p>Completed images and videos will appear here.</p>
        <Button variant="secondary">Open image studio</Button>
      </EmptyState>
    </div>
  );
}
