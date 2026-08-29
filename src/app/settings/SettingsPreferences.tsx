"use client";

import { ArrowUpRight, Check, ExternalLink, MonitorCog, Moon, RefreshCw, Sun } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { LibraryStorageSettings } from "./LibraryStorageSettings";

type Theme = "light" | "dark";

function readTheme(): Theme {
  if (typeof document === "undefined") return "light";
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function AppearanceSettings() {
  const [theme, setTheme] = useState<Theme | null>(null);

  useEffect(() => {
    function syncTheme() {
      setTheme(readTheme());
    }
    syncTheme();
  }, []);

  const selectedTheme = theme ?? "light";

  function changeTheme(next: Theme) {
    setTheme(next);
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem("theme", next);
    } catch {
      // The in-memory theme still applies when browser storage is unavailable.
    }
  }

  return (
    <section aria-labelledby="appearance-preferences-heading" className="space-y-6">
      <div>
        <h3 id="appearance-preferences-heading" className="text-lg font-semibold tracking-[-0.02em]">
          Presentation
        </h3>
        <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
          Keep the workspace comfortable across long sessions. This preference is saved in this browser profile.
        </p>
      </div>
      <div className="divide-y rounded-xl border">
        <div className="flex flex-col gap-4 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Theme</h4>
            <p className="mt-1 text-sm text-muted-foreground">Choose the light or dark workspace surface.</p>
          </div>
          <div className="flex flex-wrap gap-2" role="group" aria-label="Theme">
            <Button
              type="button"
              variant={selectedTheme === "light" ? "secondary" : "outline"}
              aria-pressed={selectedTheme === "light"}
              onClick={() => changeTheme("light")}
            >
              <Sun aria-hidden="true" /> Light
            </Button>
            <Button
              type="button"
              variant={selectedTheme === "dark" ? "secondary" : "outline"}
              aria-pressed={selectedTheme === "dark"}
              onClick={() => changeTheme("dark")}
            >
              <Moon aria-hidden="true" /> Dark
            </Button>
          </div>
        </div>
        <div className="flex items-start gap-3 px-5 py-5">
          <Check className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <p className="text-sm leading-relaxed text-muted-foreground">
            Theme changes apply immediately and do not affect local inference, model files, or saved conversations.
          </p>
        </div>
      </div>
    </section>
  );
}

function DataBackupsSettings({ isDesktop, onNavigate }: { isDesktop: boolean; onNavigate: (path: string) => void }) {
  return (
    <section aria-labelledby="data-preferences-heading" className="space-y-6">
      <div>
        <h3 id="data-preferences-heading" className="text-lg font-semibold tracking-[-0.02em]">Your data</h3>
        <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
          Jinx keeps authored state and generated work on this computer. Export and import are explicit, reviewable actions.
        </p>
      </div>
      <div className="divide-y rounded-xl border">
        <div className="flex flex-col gap-4 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Backups</h4>
            <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
              Export authored state or review a backup before importing it. Model weights, runtime files, credentials, and tokens stay out of the archive.
            </p>
          </div>
          <Button type="button" variant="outline" onClick={() => onNavigate("/backup")} className="shrink-0">
            Open Data &amp; Backups <ArrowUpRight aria-hidden="true" />
          </Button>
        </div>
        <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Retention</h4>
            <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
              Nothing is deleted or uploaded automatically. Remove generated work from Archive when you are ready.
            </p>
          </div>
          <Badge variant="outline" className="w-fit shrink-0 font-mono text-xs">manual</Badge>
        </div>
        <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">User-data location</h4>
            <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
              {isDesktop
                ? "The desktop runtime owns this computer's local data directory."
                : "The configured local API data directory owns conversations, artifacts, and backups."}
            </p>
          </div>
          <Badge variant="secondary" className="w-fit shrink-0 font-mono text-xs">this computer</Badge>
        </div>
      </div>
      <LibraryStorageSettings isDesktop={isDesktop} />
    </section>
  );
}

function UpdatesSettings({ isDesktop, onNavigate }: { isDesktop: boolean; onNavigate: (path: string) => void }) {
  return (
    <section aria-labelledby="updates-preferences-heading" className="space-y-6">
      <div>
        <h3 id="updates-preferences-heading" className="text-lg font-semibold tracking-[-0.02em]">Release updates</h3>
        <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
          Updates are opt-in and stay at the restart boundary so active local work is not interrupted.
        </p>
      </div>
      <div className="divide-y rounded-xl border">
        <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Release channel</h4>
            <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
              {isDesktop
                ? "Choose Stable or Beta from Diagnostics when the signed desktop update service is available."
                : "Self-hosted deployments use the release process for the installation you manage."}
            </p>
          </div>
          <Badge variant="outline" className="w-fit shrink-0 font-mono text-xs">Stable</Badge>
        </div>
        <div className="flex flex-col gap-4 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Check and restart</h4>
            <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
              {isDesktop ? "Review available versions, stage a verified release, and apply it after a restart." : "Check your deployment's release notes before restarting its local services."}
            </p>
          </div>
          <Button type="button" variant="outline" onClick={() => onNavigate("/diagnostics")} className="shrink-0">
            <RefreshCw aria-hidden="true" /> Open Diagnostics
          </Button>
        </div>
        <div className="flex items-start gap-3 px-5 py-5">
          <MonitorCog className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <p className="text-sm leading-relaxed text-muted-foreground">
            A staged update never replaces the running app until you explicitly restart. Active jobs and downloads remain protected.
          </p>
        </div>
      </div>
    </section>
  );
}

function AboutLicensesSettings({ isDesktop }: { isDesktop: boolean }) {
  return (
    <section aria-labelledby="about-preferences-heading" className="space-y-6">
      <div>
        <h3 id="about-preferences-heading" className="text-lg font-semibold tracking-[-0.02em]">Jinx local-first workspace</h3>
        <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">
          This app keeps inference on your computer. Runtime components and model weights remain separately managed and carry their own terms.
        </p>
      </div>
      <div className="divide-y rounded-xl border">
        <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Version</h4>
            <p className="mt-1 text-sm text-muted-foreground">{isDesktop ? "Jinx desktop beta" : "Jinx self-hosted"}</p>
          </div>
          <Badge variant="secondary" className="w-fit shrink-0 font-mono text-xs">{isDesktop ? "desktop build" : "local deployment"}</Badge>
        </div>
        <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h4 className="text-sm font-semibold">Source and acknowledgements</h4>
            <p className="mt-1 max-w-xl text-sm leading-relaxed text-muted-foreground">
              Review the project source, runtime evidence, and third-party notices before redistributing a build.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button asChild type="button" variant="outline">
              <a href="https://github.com/best2135/jinx-local" target="_blank" rel="noreferrer">
                Source <ExternalLink aria-hidden="true" />
              </a>
            </Button>
            <Button asChild type="button" variant="outline">
              <a href="https://github.com/best2135/jinx-local/tree/master/compliance" target="_blank" rel="noreferrer">
                Notices <ExternalLink aria-hidden="true" />
              </a>
            </Button>
          </div>
        </div>
        <div className="flex items-start gap-3 px-5 py-5">
          <span className={cn("mt-0.5 grid size-4 shrink-0 place-items-center rounded-full bg-muted")} aria-hidden="true">
            <Check className="size-3" />
          </span>
          <p className="text-sm leading-relaxed text-muted-foreground">
            Model licenses and acceptance terms are shown at the point of installation in Model Library.
          </p>
        </div>
      </div>
    </section>
  );
}

export interface SettingsPreferencesProps {
  section: "appearance" | "data" | "updates" | "about";
  isDesktop: boolean;
  onNavigate: (path: string) => void;
}

export function SettingsPreferences({ section, isDesktop, onNavigate }: SettingsPreferencesProps) {
  if (section === "appearance") return <AppearanceSettings />;
  if (section === "data") return <DataBackupsSettings isDesktop={isDesktop} onNavigate={onNavigate} />;
  if (section === "updates") return <UpdatesSettings isDesktop={isDesktop} onNavigate={onNavigate} />;
  return <AboutLicensesSettings isDesktop={isDesktop} />;
}
