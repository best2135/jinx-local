# Jinx workspace mount

Docker mounts the host directory configured by `JINX_WORKSPACE_HOST_ROOT`
into the FastAPI container at `/workspaces`. Jinx only accepts paths relative
to that mount, so the Code workspace cannot traverse into unrelated host
directories.

For a different host folder, set `JINX_WORKSPACE_HOST_ROOT` in `.env.docker`
before starting Compose. In non-Docker development, set
`JINX_WORKSPACE_ROOT` directly to the directory that should be exposed.
