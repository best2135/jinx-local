---
status: accepted
---

# Share one product interface across desktop and self-hosted delivery

Desktop and self-hosted editions share React workspace components and product
behavior instead of evolving independent interfaces. A desktop connection
adapter talks to FastAPI through authenticated loopback, while the self-hosted
adapter uses Next.js route handlers. The public acquisition site is a separate
static build and is not shipped inside the desktop application, which opens
Onboarding or the last-used workspace.
