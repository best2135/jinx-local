import type { Metadata } from "next";

import { BackupClient } from "./BackupClient";

export const metadata: Metadata = {
  title: "Data & Backups - Jinx AI",
};

export default function BackupPage() {
  return <BackupClient />;
}
