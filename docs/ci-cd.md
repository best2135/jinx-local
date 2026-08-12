# CI/CD

Jinx is self-hosted and GPU-bound, so its pipeline separates source
validation from deployment. GitHub-hosted runners never need Ollama,
ComfyUI, model weights, or the production SQLite volume.

## Continuous integration

Pull requests and branch pushes run:

- TypeScript, ESLint, Next.js production build, and Python checks
- SQLite/backend unit tests
- `docker compose config` using `.env.docker.example`
- Web and API Docker image builds
- dependency review on pull requests
- npm and pip vulnerability audits

The ComfyUI CUDA image is deliberately not built for every pull request. It
is built by the release workflow because it is large and depends on a pinned
CUDA/PyTorch base image.

## Release images

Create and push an annotated tag from a reviewed commit:

```bash
git tag -a v1.0.0 -m "Release v1.0.0"
git push origin v1.0.0
```

`.github/workflows/release.yml` publishes these images to GHCR:

```text
ghcr.io/best2135/jinx-local/web:v1.0.0
ghcr.io/best2135/jinx-local/api:v1.0.0
ghcr.io/best2135/jinx-local/comfyui:v1.0.0
```

The workflow also publishes SBOM/provenance metadata and an image
attestation. A release can be rebuilt manually from an existing tag through
the workflow-dispatch form.

## Fedora GPU deployment

The production deployment is intentionally manual and protected:

1. Install Docker, the Compose plugin, the NVIDIA driver, and NVIDIA
   Container Toolkit on Fedora.
2. Create a persistent deployment directory for the runner user:

   ```bash
   mkdir -p "$HOME/jinx-local"
   cd "$HOME/jinx-local"
   git clone https://github.com/best2135/jinx-local.git .
   COMPOSE_PROJECT_NAME=jinx-local ./scripts/install.sh
   ```

   The installer creates `.env.docker` and persistent Compose volumes. Keep
   `.env.docker` on this host; it is never committed or copied into Actions.
3. Install a GitHub Actions self-hosted runner on this same machine with the
   labels `self-hosted`, `linux`, `x64`, and `jinx-gpu`.
4. In the GitHub repository, create an environment named `production` and
   require at least one reviewer approval before jobs may use it.
5. Run **Jinx Fedora deployment** from the Actions tab and enter an existing
   release tag such as `v1.0.0`.

The deployment workflow logs into GHCR with its read-only package permission,
then calls `scripts/deploy-fedora.sh`. The script:

- validates the host environment file and release tag
- archives the `jinx_api_data` volume before changing containers
- pulls only the tagged web/API/ComfyUI images
- starts the Compose stack with healthcheck waiting
- checks the web root and FastAPI `/health`
- records the successful tag in `.jinx-last-version`
- attempts the recorded tag automatically if the new deployment fails

Backups contain the SQLite database, generated images, and generated videos.
They are written to `~/jinx-local/backups` by default. Ollama and ComfyUI
model volumes are not rebuilt or deleted during deployment.

For a non-default config location, set `JINX_DEPLOY_DIR` and
`JINX_BACKUP_DIR` in the runner environment before starting the runner. The
deployment job must be able to read the `.env.docker` file and access Docker
without `sudo`.

## Rollback

If a deployment fails health checks, the script automatically tries the last
successful tag. To perform a deliberate rollback, dispatch the workflow with
the previous tag. Do not use `docker compose down --volumes`: that permanently
deletes the model, database, and generation volumes.
