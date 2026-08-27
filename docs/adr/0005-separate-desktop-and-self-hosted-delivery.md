---
status: accepted
---

# Separate desktop and self-hosted delivery targets

The desktop edition will embed its interface in Tauri and connect it to a managed backend instead of bundling the complete Next.js server as another desktop process. The existing Next.js and Docker topology remains a separately documented self-hosted edition, preserving technical and future mobile-gateway use cases without forcing their server lifecycle into the mainstream Windows product.
