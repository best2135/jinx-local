import { describe, expect, it } from "vitest";

import {
  canStartLibraryMove,
  formatLibraryBytes,
  libraryMoveActionAvailability,
  libraryMoveStatusLabel,
} from "./library-storage-utils";
import type { JinxLibraryValidation, JinxStorageMove } from "@/lib/jinx-client/types";

const move = (overrides: Partial<JinxStorageMove> = {}): JinxStorageMove => ({
  status: "resumable",
  move_id: "move-1",
  target_root: "C:\\Jinx Library",
  phase: "staging",
  ...overrides,
});

const validation = (overrides: Partial<JinxLibraryValidation> = {}): JinxLibraryValidation => ({
  valid: true,
  path: "C:\\Jinx Library",
  status: "empty",
  detail: "this empty folder can become a Jinx Library",
  exists: true,
  marker_valid: false,
  writable: true,
  ...overrides,
});

describe("Library storage presentation contract", () => {
  it("formats archive sizes without inventing a value for missing space", () => {
    expect(formatLibraryBytes(0)).toBe("0 B");
    expect(formatLibraryBytes(2048)).toBe("2.0 KB");
    expect(formatLibraryBytes(2 * 1024 * 1024 * 1024)).toBe("2.0 GB");
    expect(formatLibraryBytes(null)).toBe("0 B");
  });

  it("allows only a validated new or empty destination to start a move", () => {
    expect(canStartLibraryMove(validation())).toBe(true);
    expect(canStartLibraryMove(validation({ status: "new" }))).toBe(true);
    expect(canStartLibraryMove(validation({ status: "ready" }))).toBe(false);
    expect(canStartLibraryMove(validation({ valid: false }))).toBe(false);
    expect(canStartLibraryMove(null)).toBe(false);
  });

  it("keeps cancel, resume, and rollback at the backend-supported boundaries", () => {
    expect(libraryMoveActionAvailability(move(), "running", true)).toEqual({
      canCancel: true,
      canResume: false,
      canRollback: false,
    });
    expect(libraryMoveActionAvailability(move(), "error", false)).toEqual({
      canCancel: false,
      canResume: true,
      canRollback: true,
    });
    expect(libraryMoveActionAvailability(move({ phase: "switched_pending_cleanup" }), "interrupted", false)).toEqual({
      canCancel: false,
      canResume: true,
      canRollback: false,
    });
    expect(libraryMoveActionAvailability(null, null, false)).toEqual({
      canCancel: false,
      canResume: false,
      canRollback: false,
    });
  });

  it("labels durable and active move states plainly", () => {
    expect(libraryMoveStatusLabel(null, null)).toBe("No move in progress");
    expect(libraryMoveStatusLabel(null, move({ status: "interrupted" }))).toBe("Interrupted");
    expect(libraryMoveStatusLabel("running", move())).toBe("Moving");
    expect(libraryMoveStatusLabel("done", move())).toBe("Completed");
  });
});
