export type ModelCatalogStatus = "verified" | "unavailable" | "invalid" | "stale";
export type ModelCatalogEntryStatus = "downloadable" | "terms-required" | "import-only" | "unavailable";
export type ModelCatalogEntryAction = "download" | "review-terms" | "import-manually" | "unavailable";
export type ModelCatalogKind = "chat" | "image" | "video" | "lora";

export interface ModelCatalogSource {
  provider: string;
  url: string | null;
  revision: string | null;
}

export interface ModelCatalogFile {
  id: string;
  url: string | null;
  filename: string;
  subfolder: string;
  sha256: string | null;
  size_bytes: number | null;
}

export interface ModelCatalogEntry {
  key: string;
  kind: ModelCatalogKind;
  label: string;
  version: string | null;
  capabilities: string[];
  source: ModelCatalogSource | null;
  files: ModelCatalogFile[];
  license: { identifier: string | null; url: string | null; acceptance_required: boolean } | null;
  rights: { commercial_use: string; redistribution: string; terms_url: string } | null;
  attribution: string | null;
  acquisition: { mode: "direct" | "gated-user-authorized" | "browser-manual" | "blocked"; requires_user_acceptance: boolean; mirror_policy: string };
  hardware: { min_vram_gb: number | null; recommended_vram_gb: number | null; gpu_vendor: string; architectures: string[] };
  storage: { download_size_bytes: number | null; install_size_bytes: number | null; library_subfolder: string | null };
  update: { strategy: "pinned-hash"; material_change_requires_acceptance: boolean; previous_version: string | null };
  provenance: { status: "audited" | "example-only"; notes: string };
  status: ModelCatalogEntryStatus;
  action: ModelCatalogEntryAction;
  downloadable: boolean;
  blocked_reasons: string[];
  acceptance: { required: boolean; accepted: boolean; accepted_at: string | null; fingerprint: string };
  installed: boolean;
}

export interface ModelCatalogSnapshot {
  status: ModelCatalogStatus;
  catalog_id: string | null;
  catalog_version: string | null;
  verified_at: string | null;
  entries: ModelCatalogEntry[];
  error: string | null;
}

export interface ModelCatalogDownloadStatus {
  status: "queued" | "running" | "paused" | "done" | "error" | "cancelled" | "interrupted";
  progress: number | null;
  bytes_done?: number;
  bytes_total?: number | null;
  speed_bps?: number | null;
  eta_seconds?: number | null;
  status_text: string | null;
  error: string | null;
}

export interface PreflightCompatibilityInput {
  overall: string;
  architecture: { status: string; value: string | null };
  nvidiaDriver: { status: string };
}

export interface StarterCompatibility {
  compatible: boolean;
  detail: string;
}

const CATALOG_STATUSES: readonly ModelCatalogStatus[] = ["verified", "unavailable", "invalid", "stale"];
const ENTRY_STATUSES: readonly ModelCatalogEntryStatus[] = ["downloadable", "terms-required", "import-only", "unavailable"];
const ENTRY_ACTIONS: readonly ModelCatalogEntryAction[] = ["download", "review-terms", "import-manually", "unavailable"];
const KINDS: readonly ModelCatalogKind[] = ["chat", "image", "video", "lora"];

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("invalid model catalog response");
  return value as Record<string, unknown>;
}

function nullableString(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string") throw new Error("invalid model catalog field");
  return value;
}

function stringArray(value: unknown): string[] {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) throw new Error("invalid model catalog field");
  return value;
}

function finiteNumberOrNull(value: unknown): number | null {
  if (value === null) return null;
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) throw new Error("invalid model catalog field");
  return value;
}

function parseFile(value: unknown): ModelCatalogFile {
  const file = record(value);
  if (
    typeof file.id !== "string" || !file.id.trim() ||
    typeof file.filename !== "string" || !file.filename.trim() ||
    typeof file.subfolder !== "string" || !file.subfolder.trim() ||
    typeof file.url !== "string" && file.url !== null ||
    typeof file.sha256 !== "string" && file.sha256 !== null ||
    typeof file.size_bytes !== "number" && file.size_bytes !== null ||
    typeof file.url === "string" && !isSafeCatalogUrl(file.url) ||
    typeof file.sha256 === "string" && !/^[a-f0-9]{64}$/i.test(file.sha256) ||
    typeof file.size_bytes === "number" && (!Number.isSafeInteger(file.size_bytes) || file.size_bytes < 0)
  ) throw new Error("invalid model catalog file");
  return {
    id: file.id.trim(),
    url: file.url as string | null,
    filename: file.filename.trim(),
    subfolder: file.subfolder.trim(),
    sha256: file.sha256 as string | null,
    size_bytes: file.size_bytes as number | null,
  };
}

function parseEntry(value: unknown): ModelCatalogEntry {
  const item = record(value);
  if (
    typeof item.key !== "string" ||
    typeof item.label !== "string" ||
    !KINDS.includes(item.kind as ModelCatalogKind) ||
    !ENTRY_STATUSES.includes(item.status as ModelCatalogEntryStatus) ||
    !ENTRY_ACTIONS.includes(item.action as ModelCatalogEntryAction) ||
    !Array.isArray(item.files)
  ) throw new Error("invalid model catalog entry");

  const source = item.source === null ? null : record(item.source);
  const license = item.license === null ? null : record(item.license);
  const rights = item.rights === null ? null : record(item.rights);
  const acquisition = record(item.acquisition);
  const hardware = record(item.hardware);
  const storage = record(item.storage);
  const update = record(item.update);
  const provenance = record(item.provenance);
  const acceptance = record(item.acceptance);
  const capabilities = stringArray(item.capabilities);
  const blockedReasons = stringArray(item.blocked_reasons);
  const files = (item.files as unknown[]).map(parseFile);
  const architectures = stringArray(hardware.architectures);
  const minVram = finiteNumberOrNull(hardware.min_vram_gb);
  const recommendedVram = finiteNumberOrNull(hardware.recommended_vram_gb);
  const downloadSize = finiteNumberOrNull(storage.download_size_bytes);
  const installSize = finiteNumberOrNull(storage.install_size_bytes);
  const expectedAction: Record<ModelCatalogEntryStatus, ModelCatalogEntryAction> = {
    downloadable: "download",
    "terms-required": "review-terms",
    "import-only": "import-manually",
    unavailable: "unavailable",
  };
  const providerOwnedChat = item.kind === "chat" && source?.provider === "ollama" && files.length === 0;
  if (
    typeof item.key !== "string" || !item.key.trim() ||
    typeof item.label !== "string" || !item.label.trim() ||
    source && (typeof source.provider !== "string" || !source.provider.trim() || typeof source.url !== "string" && source.url !== null || typeof source.url === "string" && !isSafeCatalogUrl(source.url) || typeof source.revision !== "string" && source.revision !== null) ||
    license && (typeof license.identifier !== "string" && license.identifier !== null || typeof license.url !== "string" && license.url !== null || typeof license.url === "string" && !isSafeCatalogUrl(license.url) || typeof license.acceptance_required !== "boolean") ||
    rights && (typeof rights.commercial_use !== "string" || typeof rights.redistribution !== "string" || typeof rights.terms_url !== "string" || !isSafeCatalogUrl(rights.terms_url)) ||
    !["direct", "gated-user-authorized", "browser-manual", "blocked"].includes(String(acquisition.mode)) ||
    typeof acquisition.requires_user_acceptance !== "boolean" ||
    !["forbidden", "upstream-only", "allowed-after-audit"].includes(String(acquisition.mirror_policy)) ||
    typeof hardware.gpu_vendor !== "string" ||
    typeof storage.library_subfolder !== "string" && storage.library_subfolder !== null ||
    update.strategy !== "pinned-hash" || typeof update.material_change_requires_acceptance !== "boolean" || typeof update.previous_version !== "string" && update.previous_version !== null ||
    !["audited", "example-only"].includes(String(provenance.status)) ||
    typeof provenance.status !== "string" || typeof provenance.notes !== "string" ||
    typeof acceptance.required !== "boolean" || typeof acceptance.accepted !== "boolean" ||
    typeof acceptance.fingerprint !== "string" || !acceptance.fingerprint || typeof acceptance.accepted_at !== "string" && acceptance.accepted_at !== null ||
    !Array.isArray(item.files) ||
    typeof item.downloadable !== "boolean" || typeof item.installed !== "boolean" ||
    expectedAction[item.status as ModelCatalogEntryStatus] !== item.action ||
    item.downloadable !== (item.action === "download") ||
    !/^[a-f0-9]{64}$/i.test(acceptance.fingerprint) ||
    item.action === "review-terms" && !acceptance.required ||
    item.action === "download" && !["direct", "gated-user-authorized"].includes(String(acquisition.mode)) ||
    item.action === "review-terms" && !["direct", "gated-user-authorized"].includes(String(acquisition.mode)) ||
    item.action === "import-manually" && acquisition.mode !== "browser-manual" ||
    item.action === "download" && (
      !source || typeof source.url !== "string" ||
      providerOwnedChat && (source.url === null || source.revision === null) ||
      !providerOwnedChat && (
        files.length === 0 ||
        files.some((file) => file.url === null || file.sha256 === null || file.size_bytes === null)
      )
    )
  ) throw new Error("invalid model catalog entry");

  return {
    key: (item.key as string).trim(),
    kind: item.kind as ModelCatalogKind,
    label: item.label,
    version: nullableString(item.version),
    capabilities,
    source: source ? { provider: source.provider as string, url: nullableString(source.url), revision: nullableString(source.revision) } : null,
    files,
    license: license ? { identifier: nullableString(license.identifier), url: nullableString(license.url), acceptance_required: license.acceptance_required as boolean } : null,
    rights: rights ? { commercial_use: rights.commercial_use as string, redistribution: rights.redistribution as string, terms_url: rights.terms_url as string } : null,
    attribution: nullableString(item.attribution),
    acquisition: {
      mode: acquisition.mode as ModelCatalogEntry["acquisition"]["mode"],
      requires_user_acceptance: acquisition.requires_user_acceptance as boolean,
      mirror_policy: acquisition.mirror_policy as string,
    },
    hardware: {
      min_vram_gb: minVram,
      recommended_vram_gb: recommendedVram,
      gpu_vendor: hardware.gpu_vendor as string,
      architectures,
    },
    storage: {
      download_size_bytes: downloadSize,
      install_size_bytes: installSize,
      library_subfolder: nullableString(storage.library_subfolder),
    },
    update: {
      strategy: "pinned-hash",
      material_change_requires_acceptance: update.material_change_requires_acceptance as boolean,
      previous_version: nullableString(update.previous_version),
    },
    provenance: { status: provenance.status as "audited" | "example-only", notes: provenance.notes as string },
    status: item.status as ModelCatalogEntryStatus,
    action: item.action as ModelCatalogEntryAction,
    downloadable: item.downloadable,
    blocked_reasons: blockedReasons,
    acceptance: {
      required: acceptance.required as boolean,
      accepted: acceptance.accepted as boolean,
      accepted_at: nullableString(acceptance.accepted_at),
      fingerprint: acceptance.fingerprint as string,
    },
    installed: item.installed,
  };
}

export function parseModelCatalogSnapshot(payload: unknown): ModelCatalogSnapshot {
  const candidate = record(payload);
  if (
    !CATALOG_STATUSES.includes(candidate.status as ModelCatalogStatus) ||
    !Array.isArray(candidate.entries) ||
    candidate.status === "verified" && candidate.entries.length === 0 ||
    candidate.status === "verified" && (
      typeof candidate.catalog_id !== "string" || !candidate.catalog_id.trim() ||
      typeof candidate.catalog_version !== "string" || !candidate.catalog_version.trim() ||
      typeof candidate.verified_at !== "string" || !candidate.verified_at.trim() ||
      !Number.isFinite(Date.parse(candidate.verified_at))
    )
  ) throw new Error("invalid model catalog response");
  return {
    status: candidate.status as ModelCatalogStatus,
    catalog_id: nullableString(candidate.catalog_id),
    catalog_version: nullableString(candidate.catalog_version),
    verified_at: nullableString(candidate.verified_at),
    entries: candidate.entries.map(parseEntry),
    error: nullableString(candidate.error),
  };
}

export function parseModelCatalogDownloadStatus(payload: unknown): ModelCatalogDownloadStatus {
  const candidate = record(payload);
  const statuses: readonly ModelCatalogDownloadStatus["status"][] = [
    "queued",
    "running",
    "paused",
    "done",
    "error",
    "cancelled",
    "interrupted",
  ];
  if (!statuses.includes(candidate.status as ModelCatalogDownloadStatus["status"]) ||
    candidate.progress !== null && candidate.progress !== undefined &&
      (typeof candidate.progress !== "number" || !Number.isFinite(candidate.progress) || candidate.progress < 0 || candidate.progress > 1)) {
    throw new Error("invalid model catalog download status");
  }
  return {
    status: candidate.status as ModelCatalogDownloadStatus["status"],
    progress: typeof candidate.progress === "number" ? candidate.progress : null,
    bytes_done: typeof candidate.bytes_done === "number" ? candidate.bytes_done : undefined,
    bytes_total: typeof candidate.bytes_total === "number" ? candidate.bytes_total : null,
    speed_bps: typeof candidate.speed_bps === "number" ? candidate.speed_bps : null,
    eta_seconds: typeof candidate.eta_seconds === "number" ? candidate.eta_seconds : null,
    status_text: nullableString(candidate.status_text),
    error: nullableString(candidate.error),
  };
}

export function starterCompatibility(entry: ModelCatalogEntry, preflight: PreflightCompatibilityInput | null): StarterCompatibility {
  if (entry.kind !== "chat" || !entry.capabilities.includes("chat")) return { compatible: false, detail: "Not a chat-capable entry." };
  if (entry.action === "unavailable" || entry.status === "unavailable") return { compatible: false, detail: entry.blocked_reasons.length ? `Unavailable: ${entry.blocked_reasons.join(", ")}` : "Unavailable in this catalog." };
  if (!preflight || preflight.overall !== "ready") return { compatible: false, detail: "Complete the Windows/NVIDIA preflight before choosing this model." };
  if (preflight.architecture.status !== "ready" || !preflight.architecture.value || !entry.hardware.architectures.includes(preflight.architecture.value)) return { compatible: false, detail: `Requires ${entry.hardware.architectures.join(" or ")} architecture.` };
  if (entry.hardware.gpu_vendor !== "any" && (entry.hardware.gpu_vendor !== "nvidia" || preflight.nvidiaDriver.status !== "ready")) return { compatible: false, detail: "Requires a detected NVIDIA driver." };
  const vram = entry.hardware.min_vram_gb == null ? "VRAM not specified" : `${entry.hardware.min_vram_gb} GB VRAM minimum`;
  return { compatible: true, detail: `${vram}. Confirm the requirement against your GPU before downloading.` };
}

export function isSafeCatalogUrl(value: string | null): value is string {
  if (!value) return false;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && Boolean(url.hostname) && !url.username && !url.password && !url.hash && !url.port;
  } catch {
    return false;
  }
}
