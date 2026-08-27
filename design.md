# Jinx UI contract

Jinx should feel like a calm desktop tool: content-first, precise, compact, and
honest about local runtime state. This file is the visual and interaction source
of truth. `components.json`, `src/components/ui/`, and
`src/app/globals.css` are the implementation sources of truth.

## Status language

Some rules describe the accepted desktop direction before its screens exist:

- **Current** means implemented in the self-hosted web UI.
- **Target** means accepted for the desktop redesign and must not be described
  as shipped until implemented.

The target surfaces are Onboarding, Model Library, Diagnostics, Character
Library, and the public download site.

## Design system

- Use shadcn/ui's `radix-nova` components and neutral base color.
- Use Lucide icons. `Logomark.tsx` is the only custom-symbol exception.
- Use semantic OKLCH tokens from `globals.css`; avoid raw page-specific color
  systems.
- Dark mode uses `data-theme="light"|"dark"` on `<html>`, with the
  pre-paint script in `layout.tsx`. Do not introduce `next-themes` or a
  `.dark`-class contract.
- Use Geist Sans for interface text, Geist Mono for compact technical labels,
  and the existing Inter-based `font-reply` only for chat reply prose.
- Prefer separators and spacing over cards. Use a Card only when content is a
  genuinely independent surface; never nest cards for visual decoration.
- Controls have explicit labels, visible focus, and a 44×44px minimum target.
- Use one primary action per task.
- Motion is limited to short opacity/position transitions, never delays work,
  and respects `prefers-reduced-motion`.

Do not add gradients, texture, glow-heavy AI styling, colored full-bleed
workbench backgrounds, decorative offset shadows, or one-off component
imitations.

## Shared shell

Current workspace routes use `AppRail`, a quiet header, and one scrolling main
region. The rail is compact by default and can be expanded manually; the
preference persists under `jinx:rail-expanded`.

On desktop Chat, `ChatClient.tsx` owns the session list and portals it into
`AppRail` through `ChatRailSlot.tsx`. On narrow screens it renders that same
list inline. A media query chooses one placement so duplicate ids, state, and
event handlers are never mounted.

The desktop edition should preserve this workspace model. Onboarding is a
temporary first-run flow, not permanent shell navigation.

Desktop is single-instance. Open the shell immediately and represent runtime
startup with a brief, non-blocking **Starting local AI** status. A bounded
startup failure transitions to Diagnostics with preserved logs and one clear
repair action rather than leaving an indefinite loading screen.

A shell-level Downloads control shows the active transfer and queued count. It
opens a queue drawer with pause, resume, cancel, retry, transferred size, speed,
and remaining-time information. This state survives workspace navigation and
application restarts.

## Workspace rules

### Chat

- Keep messages centered and the composer anchored at the bottom.
- Treat the composer as one joined surface containing model, character, tool,
  attachment, and visual controls.
- A character can be assigned only before the first message and remains visible
  afterward. Branches inherit it.
- Chat visual mode exposes the image model only while a visual action is active.
- Preserve the custom scroll-anchored `role="log"` container and accessible
  streaming/loading states.
- Target: move profile management out of Settings into a Character Library
  reached from Chat. Chat itself keeps only selection and current identity.

### Studio

- Image and Video are modes of one Studio workspace rather than unrelated
  navigation destinations. Show Video only when both the release and current
  computer support it; otherwise explain why it is unavailable without a dead
  or misleading control.
- Use a control-column plus output-canvas workbench, not two floating cards.
- The prompt is the dominant control. Related generation controls tile in a
  compact two-column grid.
- The output canvas fills the remaining space and preserves its frame size
  across idle, queued, running, error, cancelled, interrupted, and ready states.
- Progress, status text, and warnings come from real job state.
- Finished media shows concise provenance and only actions with real handlers.
- Image supports installed compatible LoRA stacks. Video exposes source-image
  requirements and joined-clip progress without inventing unsupported runtime
  states.

### Archive

Use a responsive media grid, expandable preview, download, derived operations,
and guarded deletion. Keep prompts, model provenance, and parent/derived
relationships understandable without turning cards into metadata dumps.

### Code

Use an editor grid: lazy explorer, Monaco editor, optional assistant, and
collapsible PTY terminal.

- Paths remain relative to the configured workspace root.
- Editing is hash-guarded.
- Git inspection is read-only.
- Tasks and AI-generated commands are copyable suggestions, never automatic
  execution.
- Assistant changes require explicit review and apply.
- Terminal output reaches the assistant only when the user enables it.
- Native-folder fallback may browse/edit, but indexing, PTY, and language
  services require a configured server mount.

## Target product surfaces

### Onboarding

Onboarding is resumable and ends with the first successful local chat:

1. Welcome and local-inference promise
2. Hardware, driver, network, and disk compatibility
3. Model Library storage location and first-install network requirement
4. Managed runtime download and verification
5. Recommended starter-model confirmation and download
6. First conversation

Show download size, completed work, current action, and recoverable errors.
Interrupted downloads resume; verified components are not fetched twice.
Unsupported hardware receives a clear compatibility screen and Diagnostics
access rather than a dead application or false success.

Report capability support independently for Chat, Image, and Video as
supported, limited, or unavailable. Allow useful supported capabilities while
preventing incompatible model installation. Published thresholds come from
measured hardware tests rather than model file-size guesses.

No account is required. The first beta performs no automatic telemetry or crash
upload. Diagnostics may create a reviewable support bundle that excludes
credentials and user content by default; the user explicitly saves or shares
it.

### Model Library

Model installation is operational work, not a preference. Organize it around:

- Discover
- Installed
- Chat
- Image
- Video
- Imported

Use a searchable compact list with category filters and a persistent details
panel. Reserve a larger featured treatment for the recommended starter model;
do not turn the catalog into a marketplace grid of repetitive cards.

Supported model entries show purpose, source, license, download size, estimated
hardware needs, compatibility, and installed state before the primary action.
Imported models are clearly distinguished from tested entries.

Acquisition is explicit and separate from hardware fit. Every entry is labeled
Downloadable, Terms required, Import only, or Unavailable. Terms-required
models open a focused review/acceptance step; import-only models explain where
the user must obtain the file; unavailable entries have no enabled install
action. Never disguise a missing license or source as a generic download error.

Use a persistent queue with one active transfer and queued follow-ups. Support
pause/resume where the source permits, cancel, retry, navigation-safe progress,
and restart recovery. Closing Jinx safely pauses an active transfer; the next
launch resumes eligible work. Storage management and model removal belong here.

Advanced import scans only a user-selected folder and reuses compatible files
without copying. Before removal, show defaults and conversations that reference
the model; block removal during active work, preserve history and artifacts,
and explain how to reinstall or switch before the next affected chat turn.

LoRA discovery, metadata, compatibility, and removal also belong in Model
Library, not Settings.

### Diagnostics

Diagnostics explains and repairs runtime, GPU, driver, storage, download, and
service problems. Present a human-readable diagnosis first and make raw logs
available second. Repair acts on one managed component without deleting models
or user creations.

Provide **Create support bundle** and **Report an issue** actions. Creating a
bundle saves a locally reviewable artifact; reporting opens the project issue
form in the system browser. Nothing is attached or uploaded automatically.

### Settings

Settings contains only six durable-preference sections:

- **General:** assistant identity, default workspace, and startup behavior
- **Appearance:** theme and presentation preferences
- **Privacy & Internet Tools:** network permissions and MCP connections
- **Data & Backups:** export, explicit import, retention, and user-data location
- **Updates:** Stable/Beta channel, available version, and restart state
- **About & Licenses:** version, acknowledgements, notices, and source links

Render these through a narrow section-navigation column and one calm content
pane built from labeled rows, dividers, and occasional grouped panels. They are
not six dashboard cards.

Simple toggles and selects save immediately with a subtle status indicator.
Multi-field editors such as system prompts and MCP definitions use explicit
Save and Cancel boundaries.

Model downloads, LoRAs, characters, runtime health, repair, and initial setup do
not belong in Settings. Paired Devices can return as a Connections area when
the desktop edition restores mobile pairing.

## Public landing page

Target: the public site is a separate static acquisition/download build, not a
route or asset bundle inside the installed app. Tauri opens Onboarding or the
last workspace. Desktop and self-hosted editions share workspace components;
the public site may share tokens and privacy-safe preview components but not
marketing navigation, analytics, or behavior.

The hero sells one outcome:

> A private AI workspace for chat, creation, and code—running on your PC.

Until Code ships in the desktop edition, beta copy instead promises:

> Private AI for chat and creation—running on your PC.

Use the same neutral, precise visual family as the product, elevated with
restrained editorial typography and real, privacy-safe product imagery. Remove
the current warm-theme divergence, decorative orb, rotating-word dependency,
and “Open Jinx” CTA.

Product imagery comes from real Jinx surfaces populated with deterministic demo
content. Use one strong desktop composition near the hero and focused Chat and
Studio captures later. Do not use real history, generated UI mockups, fake
browser chrome, or controls that are absent from the application.

Until a signed desktop beta exists, the primary action is **Self-host Jinx** and
the Windows edition is described as coming. Once the signed beta is verified,
switch the primary action to **Download for Windows**. Place supported
Windows/NVIDIA requirements and expected download/storage implications next to
it. Link the advanced Linux/self-hosted edition separately.

Recommended narrative:

1. Outcome-led hero and download
2. Real workspace preview
3. Chat and Studio as the two desktop-beta jobs; Code is labeled self-hosted
4. How local inference and optional network tools differ
5. Model choice, storage, and hardware expectations
6. Privacy and local data ownership
7. Compatibility/download call to action

Do not invent pricing, testimonials, customer logos, compliance claims,
platform support, or an available installer.

## Responsive and accessibility requirements

- Preserve a clear heading hierarchy and logical focus order.
- Keyboard users can reach every action and escape dialogs/sheets.
- Selection and status never rely on color alone.
- Loading, empty, error, cancelled, interrupted, and offline states have text.
- Rich media is expandable and retains accessible labels.
- Narrow screens reduce columns and move navigation; they do not hide required
  functionality without an intentional mobile scope decision.
- Every animation honors reduced motion.

## Engineering constraints

Visual work preserves route behavior, local-inference guarantees, user edits,
job polling, archive persistence, Range support, and pairing compatibility.

Prefer existing shadcn/Radix primitives. Bespoke CSS is reserved for layout
with no component equivalent, such as the application shell, Chat workspace,
composer, markdown, and output canvas. Keep those rules token-based and avoid
page-specific override stacks.
