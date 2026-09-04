import { redirect } from "next/navigation";

// The public acquisition page is built from site/. The installed app opens its
// shared workspace shell at Chat, which is also the safe default for a fresh
// self-hosted session.
export default function Home() {
  redirect("/chat");
}
