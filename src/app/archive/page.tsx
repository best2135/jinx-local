import type { Metadata } from "next";

import { ArchiveRouteClient } from "./ArchiveRouteClient";

export const metadata: Metadata = {
  title: "Archive - Jinx AI",
};

export default function ArchivePage() {
  return <ArchiveRouteClient />;
}
