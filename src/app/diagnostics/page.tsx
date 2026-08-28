import type { Metadata } from "next";

import { DiagnosticsClient } from "./DiagnosticsClient";

export const metadata: Metadata = {
  title: "Diagnostics - Jinx AI",
};

export default function DiagnosticsPage() {
  return <DiagnosticsClient />;
}
