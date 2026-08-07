export function Footer() {
  return (
    <footer className="studio-footer shrink-0 border-t border-rule bg-paper px-6 py-4">
      <p className="mx-auto flex max-w-[1400px] flex-wrap items-center justify-center gap-x-2 gap-y-1 text-center text-sm text-ink-2">
        <span>local chat, image, and video generation.</span>
        <span className="text-ink">nothing leaves this machine.</span>
        <span className="studio-footer__signal"><span aria-hidden className="studio-footer__dot" /> local mode</span>
      </p>
    </footer>
  );
}
