import type { Metadata } from "next";

import { ArchiveClient } from "./ArchiveClient";

export const metadata: Metadata = {
  title: "Archive — Jinx AI",
};

export default function ArchivePage() {
  return <ArchiveClient />;
}
