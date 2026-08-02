import type { Metadata } from "next";

import { ChatClient } from "./ChatClient";

export const metadata: Metadata = {
  title: "Chat — Jinx AI",
};

export default function ChatPage() {
  return <ChatClient userName="you" />;
}
