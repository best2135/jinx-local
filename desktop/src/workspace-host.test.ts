import { describe, expect, it } from "vitest";

import { catalogEntryToModel, parseNavigation } from "./workspace-model";
import type { ModelCatalogEntry } from "@/lib/jinx-client/types";

const catalogEntry = {
  key: "starter-chat",
  kind: "chat",
  label: "Starter Chat",
  version: "1.0",
  capabilities: ["chat"],
  source: { provider: "Ollama", url: "https://ollama.com/library/starter", revision: "v1" },
  files: [],
  license: { identifier: "Apache-2.0", url: "https://example.com/license", acceptance_required: false },
  rights: { commercial_use: "allowed", redistribution: "allowed", terms_url: "https://example.com/terms" },
  attribution: null,
  acquisition: { mode: "direct", requires_user_acceptance: false, mirror_policy: "upstream-only" },
  hardware: { min_vram_gb: null, recommended_vram_gb: null, gpu_vendor: "any", architectures: ["x86_64"] },
  storage: { download_size_bytes: 1024 ** 3, install_size_bytes: 2 * 1024 ** 3, library_subfolder: "chat" },
  update: { strategy: "pinned-hash", material_change_requires_acceptance: false, previous_version: null },
  provenance: { status: "audited", notes: "Pinned for beta." },
  status: "downloadable",
  action: "download",
  downloadable: true,
  blocked_reasons: [],
  acceptance: { required: false, accepted: false, accepted_at: null, fingerprint: "a".repeat(64) },
  installed: false,
} as ModelCatalogEntry;

describe("desktop workspace host", () => {
  it("maps catalog chat entries to the shared model contract", () => {
    expect(catalogEntryToModel(catalogEntry)).toMatchObject({
      key: "starter-chat",
      label: "Starter Chat",
      type: "chat",
      size_gb: 1,
      downloadable: true,
      capabilities: ["chat"],
    });
  });

  it("keeps navigation inside the beta workspace set", () => {
    expect(parseNavigation("/chat")).toEqual({ view: "chat" });
    expect(parseNavigation("/image")).toEqual({ view: "studio" });
    expect(parseNavigation("/backup")).toEqual({ view: "backup" });
    expect(parseNavigation("/models")).toEqual({ view: "models" });
    expect(parseNavigation("/settings?section=models")).toEqual({ view: "models" });
    expect(parseNavigation("/code")).toEqual({ view: "chat" });
  });
});
