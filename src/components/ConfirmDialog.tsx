"use client";

import { useEffect, useId, useRef } from "react";

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  pending?: boolean;
  onConfirm: () => void | Promise<void>;
  onClose: () => void;
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  pending = false,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const cancelButtonRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const descriptionId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.showModal();
      cancelButtonRef.current?.focus();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      aria-busy={pending}
      className="dialog-shell m-auto w-[calc(100%-2rem)] max-w-md overscroll-contain p-0"
      onCancel={(event) => {
        event.preventDefault();
        if (!pending) onClose();
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && !pending) {
          event.preventDefault();
          onClose();
        }
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget && !pending) onClose();
      }}
    >
      <div className="border-b border-border-default px-5 py-4">
        <h2 id={titleId} className="font-display text-base font-semibold">
          {title}
        </h2>
      </div>
      <div className="px-5 py-4">
        <p id={descriptionId} className="text-sm leading-6 text-text-secondary">
          {description}
        </p>
      </div>
      <div className="flex justify-end gap-2 border-t border-border-default px-5 py-4">
        <button
          ref={cancelButtonRef}
          type="button"
          disabled={pending}
          onClick={onClose}
          className="btn btn--outline btn--sm"
        >
          Cancel
        </button>
        <button
          type="button"
          disabled={pending}
          onClick={() => void onConfirm()}
          className="btn btn--danger btn--sm"
        >
          {pending ? "working…" : confirmLabel}
        </button>
      </div>
    </dialog>
  );
}
