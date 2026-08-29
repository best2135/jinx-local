import { describe, expect, it } from "vitest";

import { createBackupFilename, formatBackupBytes } from "./backup-utils";

describe("backup workspace presentation helpers", () => {
  it("formats selected and included media sizes", () => {
    expect(formatBackupBytes(512)).toBe("512 B");
    expect(formatBackupBytes(2048)).toBe("2.0 KB");
    expect(formatBackupBytes(2 * 1024 * 1024)).toBe("2.0 MB");
    expect(formatBackupBytes(2 * 1024 * 1024 * 1024)).toBe("2.0 GB");
  });

  it("creates a portable archive filename from the export time", () => {
    expect(createBackupFilename(new Date("2026-08-29T12:34:56.789Z"))).toBe("jinx-backup-2026-08-29T12-34-56-789Z.zip");
  });
});
