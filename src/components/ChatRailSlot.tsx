"use client";

import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

// Lets ChatClient's session list (new/search/history) render its markup
// inside AppRail's chat-route slot via a portal, instead of AppRail owning
// any chat-session state. AppRail registers the slot DOM node when it mounts
// the widened rail on /chat; ChatClient portals into it when present.
interface ChatRailSlotValue {
  slot: HTMLDivElement | null;
  setSlot: (element: HTMLDivElement | null) => void;
}

const ChatRailSlotContext = createContext<ChatRailSlotValue | null>(null);
const FALLBACK_CHAT_RAIL_SLOT: ChatRailSlotValue = { slot: null, setSlot: () => undefined };

export function ChatRailSlotProvider({ children }: { children: ReactNode }) {
  const [slot, setSlot] = useState<HTMLDivElement | null>(null);
  const value = useMemo(() => ({ slot, setSlot }), [slot]);
  return <ChatRailSlotContext.Provider value={value}>{children}</ChatRailSlotContext.Provider>;
}

export function useChatRailSlot() {
  const context = useContext(ChatRailSlotContext);
  return context ?? FALLBACK_CHAT_RAIL_SLOT;
}
