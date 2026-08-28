"use client";

import { createContext, useContext } from "react";

import type { JinxClient } from "@/lib/jinx-client/port";
import { createSelfHostedJinxClient } from "@/lib/jinx-client/self-hosted";

const defaultClient = createSelfHostedJinxClient();
const JinxClientContext = createContext<JinxClient | null>(null);

export function JinxClientProvider({
  children,
  client = defaultClient,
}: {
  children: React.ReactNode;
  client?: JinxClient;
}) {
  return <JinxClientContext.Provider value={client}>{children}</JinxClientContext.Provider>;
}

export function useJinxClient(): JinxClient {
  const client = useContext(JinxClientContext);
  if (!client) throw new Error("useJinxClient must be used inside JinxClientProvider");
  return client;
}
