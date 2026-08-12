import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from "react";

function classes(...values: Array<string | false | null | undefined>) {
  return values.filter(Boolean).join(" ");
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "default" | "compact";
  loading?: boolean;
};

export function Button({ variant = "primary", size = "default", loading = false, className, disabled, children, ...props }: ButtonProps) {
  const variantClass = {
    primary: "",
    secondary: "btn--secondary",
    ghost: "btn--ghost",
    danger: "btn--danger",
  }[variant];

  return (
    <button
      className={classes("btn", variantClass, size === "compact" && "btn--sm", className)}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...props}
    >
      {loading && <span aria-hidden className="size-3 animate-spin rounded-full border border-current border-t-transparent" />}
      {children}
    </button>
  );
}

type IconButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { label: string };

export function IconButton({ label, className, title, ...props }: IconButtonProps) {
  return <button type="button" aria-label={label} title={title ?? label} className={classes("icon-button", className)} {...props} />;
}

type BadgeProps = HTMLAttributes<HTMLSpanElement> & {
  tone?: "neutral" | "info" | "success" | "warning" | "danger";
};

export function Badge({ tone = "neutral", className, ...props }: BadgeProps) {
  return <span className={classes("badge", className)} data-tone={tone} {...props} />;
}

type NoticeProps = HTMLAttributes<HTMLDivElement> & {
  tone?: "neutral" | "info" | "success" | "warning" | "danger";
  children: ReactNode;
};

export function InlineNotice({ tone = "neutral", className, children, ...props }: NoticeProps) {
  return (
    <div className={classes("inline-notice", className)} data-tone={tone} role={tone === "danger" ? "alert" : "status"} {...props}>
      <span aria-hidden className="status-dot mt-[0.34rem]" />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

export function StatusDot({ tone = "neutral", className }: { tone?: "neutral" | "info" | "success" | "warning" | "danger"; className?: string }) {
  return <span aria-hidden className={classes("status-dot", className)} data-tone={tone} />;
}

type FieldProps = {
  label: string;
  htmlFor: string;
  description?: ReactNode;
  error?: ReactNode;
  children: ReactNode;
  className?: string;
};

export function Field({ label, htmlFor, description, error, children, className }: FieldProps) {
  return (
    <div className={className}>
      <label htmlFor={htmlFor} className="field-label">{label}</label>
      {description && <div className="field-description">{description}</div>}
      {children}
      {error && <p className="mt-1.5 text-xs text-danger" role="alert">{error}</p>}
    </div>
  );
}

export function Toolbar({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={classes("toolbar", className)} {...props} />;
}

export function Panel({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return <section className={classes("panel", className)} {...props} />;
}

export function EmptyState({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={classes("empty-state", className)} {...props} />;
}

export function PageHeader({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return <header className={classes("page-header", className)} {...props} />;
}

export function SectionHeader({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return <header className={classes("flex flex-wrap items-start justify-between gap-4", className)} {...props} />;
}
