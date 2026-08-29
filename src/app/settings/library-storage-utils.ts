import type { JinxLibraryValidation, JinxStorageMove, JinxStorageMoveStatus } from "@/lib/jinx-client/types";

const TERMINAL_MOVE_JOB_STATUSES: readonly JinxStorageMoveStatus["status"][] = [
  "done",
  "error",
  "cancelled",
  "interrupted",
];

export function formatLibraryBytes(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value) || value <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let amount = value;
  let unitIndex = 0;
  while (amount >= 1024 && unitIndex < units.length - 1) {
    amount /= 1024;
    unitIndex += 1;
  }
  return `${amount >= 10 || unitIndex === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[unitIndex]}`;
}

export function libraryMoveStatusLabel(
  jobStatus: JinxStorageMoveStatus["status"] | null,
  move: JinxStorageMove | null,
): string {
  if (jobStatus) {
    if (jobStatus === "done") return "Completed";
    if (jobStatus === "error") return "Needs attention";
    if (jobStatus === "cancelled") return "Cancelled";
    if (jobStatus === "interrupted") return "Interrupted";
    if (jobStatus === "paused") return "Paused";
    if (jobStatus === "running") return "Moving";
    return "Queued";
  }
  if (move?.status === "interrupted") return "Interrupted";
  if (move?.status === "resumable") return "Ready to resume";
  return "No move in progress";
}

export function canStartLibraryMove(validation: JinxLibraryValidation | null): boolean {
  return Boolean(validation?.valid && validation.status !== "ready");
}

export function libraryMoveActionAvailability(
  move: JinxStorageMove | null,
  jobStatus: JinxStorageMoveStatus["status"] | null,
  hasJob: boolean,
): { canCancel: boolean; canResume: boolean; canRollback: boolean } {
  const hasStagedMove = Boolean(move && move.status !== "idle");
  const switched = move?.phase === "switched" || move?.phase === "switched_pending_cleanup";
  const terminal = jobStatus !== null && TERMINAL_MOVE_JOB_STATUSES.includes(jobStatus);
  return {
    canCancel: hasJob && !terminal,
    canResume: !hasJob && hasStagedMove,
    canRollback: !hasJob && hasStagedMove && !switched,
  };
}
