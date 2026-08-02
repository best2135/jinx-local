import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  experimental: { viewTransition: true },
  // Emit only the runtime files needed by Next.js. The Docker image copies
  // this output instead of shipping the full source tree and node_modules.
  output: "standalone",
};

export default nextConfig;
