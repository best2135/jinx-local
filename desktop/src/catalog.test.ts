import { describe, expect, it } from "vitest";
import {
  isSafeCatalogUrl,
  parseModelCatalogDownloadStatus,
  parseModelCatalogSnapshot,
  starterCompatibility,
  type ModelCatalogEntry,
} from "./catalog";

const entry: ModelCatalogEntry = {
  key: "starter-chat",
  kind: "chat",
  label: "Starter Chat",
  version: "1.0.0",
  capabilities: ["chat"],
  source: { provider: "example", url: "https://models.example.test/starter", revision: "sha-1" },
  files: [{ id: "weights", url: "https://models.example.test/starter.bin", filename: "starter.bin", subfolder: "ollama", sha256: "a".repeat(64), size_bytes: 1 }],
  license: { identifier: "Apache-2.0", url: "https://models.example.test/license", acceptance_required: false },
  rights: { commercial_use: "allowed", redistribution: "upstream-terms", terms_url: "https://models.example.test/terms" },
  attribution: "Example model",
  acquisition: { mode: "direct", requires_user_acceptance: false, mirror_policy: "upstream-only" },
  hardware: { min_vram_gb: 8, recommended_vram_gb: 12, gpu_vendor: "nvidia", architectures: ["x86_64"] },
  storage: { download_size_bytes: 1, install_size_bytes: 1, library_subfolder: "ollama" },
  update: { strategy: "pinned-hash", material_change_requires_acceptance: true, previous_version: null },
  provenance: { status: "audited", notes: "Test fixture" },
  status: "downloadable",
  action: "download",
  downloadable: true,
  blocked_reasons: [],
  acceptance: { required: false, accepted: false, accepted_at: null, fingerprint: "f".repeat(64) },
  installed: false,
};

const readyPreflight = {
  overall: "ready",
  architecture: { status: "ready", value: "x86_64" },
  nvidiaDriver: { status: "ready" },
};

describe("desktop model catalog contract", () => {
  it("parses a verified catalog entry and preserves freshness metadata", () => {
    const snapshot = parseModelCatalogSnapshot({
      status: "verified",
      catalog_id: "catalog",
      catalog_version: "2026.08.0",
      verified_at: "2026-08-29T00:00:00Z",
      entries: [entry],
      error: null,
    });

    expect(snapshot.status).toBe("verified");
    expect(snapshot.catalog_version).toBe("2026.08.0");
    expect(snapshot.entries[0]?.hardware.min_vram_gb).toBe(8);
  });

  it("fails closed for malformed or empty responses", () => {
    expect(() => parseModelCatalogSnapshot({ status: "verified", entries: [] })).toThrow("invalid model catalog response");
    expect(() => parseModelCatalogSnapshot({ status: "signed", entries: [entry] })).toThrow("invalid model catalog response");
    expect(parseModelCatalogSnapshot({ status: "stale", entries: [], error: "catalog is stale" }).entries).toHaveLength(0);
    expect(() => parseModelCatalogSnapshot({ status: "verified", entries: [entry] })).toThrow("invalid model catalog response");
    expect(() => parseModelCatalogSnapshot({
      status: "verified",
      catalog_id: "catalog",
      catalog_version: "2026.08.0",
      verified_at: "2026-08-29T00:00:00Z",
      entries: [{ ...entry, files: [{ ...entry.files[0], sha256: null }] }],
    })).toThrow("invalid model catalog entry");
  });

  it("gates starter recommendations on the reported architecture and NVIDIA driver", () => {
    expect(starterCompatibility(entry, readyPreflight).compatible).toBe(true);
    expect(starterCompatibility(entry, { ...readyPreflight, architecture: { status: "ready", value: "arm64" } }).compatible).toBe(false);
    expect(starterCompatibility(entry, { ...readyPreflight, nvidiaDriver: { status: "attention" } }).compatible).toBe(false);
  });

  it("only opens source URLs over HTTPS without URL credentials", () => {
    expect(isSafeCatalogUrl("https://models.example.test/starter")).toBe(true);
    expect(isSafeCatalogUrl("http://models.example.test/starter")).toBe(false);
    expect(isSafeCatalogUrl("https://user:password@models.example.test/starter")).toBe(false);
    expect(isSafeCatalogUrl("https://models.example.test:8443/starter")).toBe(false);
  });

  it("rejects impossible download progress", () => {
    expect(() => parseModelCatalogDownloadStatus({ status: "running", progress: 1.5 })).toThrow("invalid model catalog download status");
    expect(parseModelCatalogDownloadStatus({ status: "queued", progress: null }).status).toBe("queued");
  });
});
