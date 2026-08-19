export function Footer() {
  return (
    <footer className="shrink-0 border-t border-border bg-background px-6 py-3">
      <p className="mx-auto flex max-w-[1400px] flex-wrap items-center justify-center gap-x-2 gap-y-1 text-center text-xs text-muted-foreground">
        <span>Local chat, image, and video generation.</span>
        <span aria-hidden>·</span>
        <span className="text-foreground">Nothing leaves this machine.</span>
      </p>
    </footer>
  );
}
