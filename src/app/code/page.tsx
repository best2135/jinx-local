import type { Metadata } from "next";

import { CodeClient } from "./CodeClient";

export const metadata: Metadata = {
  title: "Code - Jinx AI",
};

export default function CodePage() {
  return <CodeClient />;
}
