import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  experimental: { viewTransition: true },
  // Emit only the runtime files needed by Next.js. The Docker image copies
  // this output instead of shipping the full source tree and node_modules.
  output: "standalone",
  // Next 16's dev server blocks cross-origin dev resources (webpack HMR,
  // dev overlay) by default — needed here since this app is designed to be
  // reached over the LAN (mobile pairing, testing from another device on
  // the same network) or Tailscale, not just localhost. Wildcarded rather
  // than one hardcoded IP since DHCP can reassign this machine's address
  // between sessions. Dev-only; doesn't affect the production/Docker build,
  // and this is still just the dev *resource* allowlist — API auth
  // (X-Internal-Secret, device tokens) is the real security boundary, this
  // only controls HMR/dev-overlay asset access.
  allowedDevOrigins: [
    "192.168.*.*",
    "10.*.*.*",
    "172.16.*.*",
    "172.17.*.*",
    "172.18.*.*",
    "172.19.*.*",
    "172.2*.*.*",
    "172.30.*.*",
    "172.31.*.*",
    "100.*.*.*",
  ],
};

export default nextConfig;
