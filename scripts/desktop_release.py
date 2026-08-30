#!/usr/bin/env python3
"""Verify the inputs and files used by a Jinx Windows desktop release.

This helper deliberately does not publish a release or create signatures.  It
is the small, dependency-free gate shared by the unsigned Windows workflow and
the protected, manually dispatched release workflow.  The unsigned workflow
may inspect the checked-in development fixtures; a release must provide real
signed envelopes and a passing compliance report.

The checks which require Windows (Authenticode, process lifecycle, and a real
Tauri startup) live in ``desktop_smoke.ps1``.  This module performs portable
checks only and fails closed when an expected path, version, digest, or release
input is absent.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

try:  # Repository-root imports (``python -m scripts.desktop_release``).
    from scripts.model_catalog import verify_catalog_envelope
    from scripts.runtime_manifest import (
        CompatibilityTarget,
        validate_manifest,
        verify_envelope,
    )
    from scripts.runtime_manifest import (
        load_json as load_contract_json,
    )
except ModuleNotFoundError:  # Direct script execution (``python scripts/...``).
    from model_catalog import verify_catalog_envelope  # type: ignore[no-redef]
    from runtime_manifest import (  # type: ignore[no-redef]
        CompatibilityTarget,
        validate_manifest,
        verify_envelope,
    )
    from runtime_manifest import (
        load_json as load_contract_json,
    )


DEFAULT_VERSION = "0.1.0"
DEFAULT_WINDOWS_BUILD = 22000
DEFAULT_CLIENT_VERSION = DEFAULT_VERSION
DEFAULT_API_VERSION = DEFAULT_VERSION
DEFAULT_CAPABILITIES = ("chat", "image")
TAURI_CONFIG_ENV = "TAURI_CONFIG"
# Tauri names its WebView2 modes differently from the signed runtime
# manifest. Keep this translation in one place so a config change cannot make
# the installer silently embed a proprietary runtime that the manifest did not
# authorize. The first desktop release deliberately supports only the online
# Evergreen bootstrapper; offline/fixed modes need their own artifact and
# redistribution evidence before they can be enabled.
WEBVIEW2_TAURI_MODES: Mapping[str, tuple[str, bool]] = {
    "downloadBootstrapper": ("microsoft-evergreen-bootstrapper", False),
}
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
NSIS_NAME_RE = re.compile(
    rf"^Jinx_(?P<version>{VERSION_RE.pattern[1:-1]})_x64-setup\.exe$",
    re.IGNORECASE,
)
# These are intentionally conservative.  A desktop installer is metadata and
# application code only; model weights and NVIDIA driver/toolkit payloads are
# acquired or provided by the host separately.
FORBIDDEN_EXTENSIONS = frozenset({
    ".ckpt",
    ".gguf",
    ".pth",
    ".safetensors",
})
FORBIDDEN_PATH_TOKENS = (
    "\\models\\",
    "/models/",
    "\\checkpoints\\",
    "/checkpoints/",
    "\\diffusion_models\\",
    "/diffusion_models/",
    "\\text_encoders\\",
    "/text_encoders/",
    "\\loras\\",
    "/loras/",
    "\\controlnet\\",
    "/controlnet/",
    "/driver/",
    "/drivers/",
    "\\cuda-toolkit\\",
    "/cuda-toolkit/",
    "\\cudatoolkit\\",
    "/cudatoolkit/",
    "\\full-cuda\\",
    "/full-cuda/",
    "\\cuda\\bin\\",
    "/cuda/bin/",
    "\\cuda\\include\\",
    "/cuda/include/",
    "\\cuda\\lib64\\",
    "/cuda/lib64/",
    "\\nsight\\",
    "/nsight/",
)
FORBIDDEN_NAMES = frozenset({
    "comfyui.exe",
    "nvcuda.dll",
    "nvml.dll",
    "nvapi.dll",
    "nvapi64.dll",
    "nvlddmkm.sys",
    "nvdisplay.container.exe",
    "nvcontainer.exe",
    "nvcc.exe",
    "ollama.exe",
    "python.exe",
    "pythonw.exe",
})
FORBIDDEN_RUNTIME_PATH_TOKENS = (
    "/runtime/",
    "/runtimes/",
    "/backend/",
    "/comfyui/",
    "/ollama/",
)
WEIGHT_NAME_RE = re.compile(r"(?:^|[-_.])(model|weights|pytorch_model|diffusion_model)(?:[-_.]|$)", re.IGNORECASE)


class DesktopReleaseError(ValueError):
    """Raised when a release input is malformed, missing, or unsafe."""


@dataclass(frozen=True)
class WebView2Binding:
    """The explicitly authorized relationship between Tauri and the manifest."""

    tauri_install_mode: str
    manifest_strategy: str
    runtime_bytes_bundled: bool


@dataclass(frozen=True)
class InstallerInspection:
    """Portable facts about a Tauri NSIS installer."""

    path: str
    filename: str
    version: str
    size_bytes: int
    sha256: str
    forbidden_paths: tuple[str, ...]


@dataclass(frozen=True)
class ReleaseInputInspection:
    """Summary emitted after all signed release inputs have been verified."""

    runtime_manifest_id: str
    runtime_manifest_version: str
    runtime_manifest_key_id: str
    catalog_id: str
    catalog_version: str
    catalog_key_id: str
    compliance_outcome: str
    compliance_schema: str


@dataclass(frozen=True)
class StagedInstaller:
    """The final signed installer copied to its inventory-declared path."""

    source: str
    destination: str
    version: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class DesktopBundlePreflight:
    """Deterministic packaging contract checked before invoking Tauri."""

    app_version: str
    installer_filename: str
    identifier: str
    targets: tuple[str, ...]
    install_mode: str
    webview_install_mode: str
    webview_install_silent: bool
    webview_manifest_strategy: str
    webview_runtime_bundled: bool
    before_build_command: str
    frontend_dist: str
    runtime_payloads_bundled: bool
    npm_lockfile_version: int | None


def _canonical_json(value: object) -> bytes:
    """Encode a summary deterministically without floats or non-ASCII text."""

    try:
        encoded = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise DesktopReleaseError(f"cannot encode deterministic summary: {exc}") from exc
    return encoded.encode("utf-8")


def _relative_display(path: Path, root: Path | None = None) -> str:
    """Return a stable, non-machine-specific path for diagnostics."""

    candidate = path
    if root is not None:
        try:
            candidate = path.relative_to(root)
        except ValueError:
            pass
    return candidate.as_posix()


def expected_nsis_installer_name(version: str) -> str:
    """Return the only installer filename accepted for *version*."""

    if not isinstance(version, str) or VERSION_RE.fullmatch(version) is None:
        raise DesktopReleaseError(f"desktop version is not a supported semantic version: {version!r}")
    return f"Jinx_{version}_x64-setup.exe"


def _version_from_installer_name(path: Path) -> str:
    match = NSIS_NAME_RE.fullmatch(path.name)
    if match is None:
        raise DesktopReleaseError(
            f"expected a Tauri x64 NSIS filename like Jinx_{DEFAULT_VERSION}_x64-setup.exe, got {path.name!r}"
        )
    return match.group("version")


def _load_json_object(path: Path, label: str) -> Mapping[str, Any]:
    """Load a regular strict-JSON object used by a packaging preflight."""

    if path.is_symlink():
        raise DesktopReleaseError(f"{label} must not be a symlink: {path}")
    if not path.is_file():
        raise DesktopReleaseError(f"{label} is not a regular file: {path}")
    try:
        value = load_contract_json(path)
    except Exception as exc:
        raise DesktopReleaseError(f"{label} could not be read: {exc}") from exc
    if not isinstance(value, Mapping):
        raise DesktopReleaseError(f"{label} must be a JSON object")
    return value


def _duplicate_key_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DesktopReleaseError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_json_float(value: str) -> Any:
    raise DesktopReleaseError(f"floating-point JSON values are not allowed: {value}")


def _reject_json_constant(value: str) -> Any:
    raise DesktopReleaseError(f"non-finite JSON values are not allowed: {value}")


def _load_tauri_overlay(
    value: str | os.PathLike[str] | Mapping[str, Any],
    root: Path,
    label: str,
) -> Mapping[str, Any]:
    """Load one Tauri CLI config overlay from JSON text, a path, or a mapping.

    Tauri accepts either a JSON object string or a path to a JSON/JSON5/TOML
    config. This release gate intentionally accepts only strict JSON, matching
    the checked-in config and build-script contract. The CLI passes its parsed
    overlay to Cargo through TAURI_CONFIG as JSON, while tests and preflight
    callers may provide a file path directly.
    """

    if isinstance(value, Mapping):
        overlay: Any = copy.deepcopy(dict(value))
    else:
        raw = os.fspath(value)
        if not isinstance(raw, str):
            raise DesktopReleaseError(f"{label} must be a config path or JSON object")
        trimmed = raw.strip()
        if trimmed.startswith("{"):
            try:
                overlay = json.loads(
                    trimmed,
                    object_pairs_hook=_duplicate_key_object,
                    parse_float=_reject_json_float,
                    parse_constant=_reject_json_constant,
                )
            except DesktopReleaseError:
                raise
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                raise DesktopReleaseError(f"{label} is not valid JSON: {exc}") from exc
        else:
            candidate = Path(trimmed)
            if not candidate.is_absolute():
                cwd_candidate = Path.cwd() / candidate
                candidate = (
                    cwd_candidate
                    if cwd_candidate.exists() or cwd_candidate.is_symlink()
                    else root / candidate
                )
            overlay = _load_json_object(candidate, label)
    if not isinstance(overlay, Mapping):
        raise DesktopReleaseError(f"{label} must be a JSON object")
    return overlay


def _merge_tauri_config(base: dict[str, Any], overlay: Mapping[str, Any]) -> None:
    """Apply Tauri's recursive object merge; arrays/scalars replace values."""

    for key, value in overlay.items():
        current = base.get(key)
        if isinstance(current, dict) and isinstance(value, Mapping):
            _merge_tauri_config(current, value)
        else:
            base[key] = copy.deepcopy(value)


def _effective_tauri_config(
    config_path: Path,
    *,
    platform_config: str | os.PathLike[str] | Mapping[str, Any] | None = None,
    config_overlays: Sequence[str | os.PathLike[str] | Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Resolve base, Windows platform, environment, and CLI config layers."""

    base = dict(_load_json_object(config_path, "Tauri config"))
    config_root = config_path.parent
    platform_value: str | os.PathLike[str] | Mapping[str, Any] | None = platform_config
    if platform_value is None:
        candidate = config_root / "tauri.windows.conf.json"
        if candidate.exists() or candidate.is_symlink():
            platform_value = candidate
    if platform_value is not None:
        _merge_tauri_config(
            base,
            _load_tauri_overlay(platform_value, config_root, "Tauri Windows platform config"),
        )
    environment_overlay = os.environ.get(TAURI_CONFIG_ENV)
    if environment_overlay is not None:
        _merge_tauri_config(
            base,
            _load_tauri_overlay(environment_overlay, config_root, f"{TAURI_CONFIG_ENV} overlay"),
        )
    for index, overlay in enumerate(config_overlays):
        _merge_tauri_config(
            base,
            _load_tauri_overlay(overlay, config_root, f"Tauri CLI config overlay #{index + 1}"),
        )
    return base


def _webview2_tauri_binding(webview: Mapping[str, Any]) -> WebView2Binding:
    """Translate and validate the checked-in Tauri WebView2 mode.

    ``downloadBootstrapper`` is the only supported mode today. In particular,
    rejecting every other Tauri mode prevents ``embedBootstrapper``,
    ``offlineInstaller``, or ``fixedRuntime`` from adding Microsoft-owned
    bytes to an installer without a manifest strategy and release audit for
    those bytes.
    """

    install_mode = webview.get("type")
    if not isinstance(install_mode, str) or install_mode not in WEBVIEW2_TAURI_MODES:
        supported = ", ".join(sorted(WEBVIEW2_TAURI_MODES))
        raise DesktopReleaseError(
            f"WebView2 install mode {install_mode!r} is unsupported; supported mode(s): {supported}"
        )
    if webview.get("silent") is not True:
        raise DesktopReleaseError("Tauri WebView2 bootstrapper must remain silent")
    strategy, runtime_bytes_bundled = WEBVIEW2_TAURI_MODES[install_mode]
    return WebView2Binding(
        tauri_install_mode=install_mode,
        manifest_strategy=strategy,
        runtime_bytes_bundled=runtime_bytes_bundled,
    )


def validate_webview2_manifest_binding(
    manifest_payload: Mapping[str, Any],
    *,
    tauri_install_mode: str,
    tauri_runtime_bundled: bool,
) -> WebView2Binding:
    """Require the verified manifest strategy to authorize Tauri's mode.

    The caller must pass the payload returned by ``verify_envelope`` for a
    release decision. Keeping this function independent also lets the
    packaging preflight exercise the same deterministic binding against the
    development fixture before a build starts.
    """

    expected = WEBVIEW2_TAURI_MODES.get(tauri_install_mode)
    if expected is None:
        supported = ", ".join(sorted(WEBVIEW2_TAURI_MODES))
        raise DesktopReleaseError(
            f"WebView2 install mode {tauri_install_mode!r} is unsupported; supported mode(s): {supported}"
        )
    expected_strategy, expected_bundled = expected
    if not isinstance(manifest_payload, Mapping):
        raise DesktopReleaseError("verified runtime manifest payload is malformed")
    components = manifest_payload.get("components")
    if not isinstance(components, Mapping):
        raise DesktopReleaseError("runtime manifest components are malformed")
    webview = components.get("webview2")
    if not isinstance(webview, Mapping):
        raise DesktopReleaseError("runtime manifest WebView2 component is missing")
    manifest_strategy = webview.get("strategy")
    if manifest_strategy != expected_strategy:
        raise DesktopReleaseError(
            "WebView2 strategy mismatch: "
            f"Tauri mode {tauri_install_mode!r} requires manifest strategy {expected_strategy!r}, "
            f"got {manifest_strategy!r}"
        )
    if webview.get("version") != "0.0.0":
        raise DesktopReleaseError(
            "WebView2 dynamic Evergreen component version must be the 0.0.0 policy sentinel"
        )
    artifact_ids = webview.get("artifact_ids")
    if artifact_ids != []:
        raise DesktopReleaseError(
            "WebView2 dynamic Evergreen strategy must not stage proprietary runtime artifacts"
        )
    artifacts = manifest_payload.get("artifacts")
    if not isinstance(artifacts, list):
        raise DesktopReleaseError("runtime manifest artifacts are malformed")
    if any(isinstance(artifact, Mapping) and artifact.get("component") == "webview2" for artifact in artifacts):
        raise DesktopReleaseError(
            "runtime manifest must not contain a staged WebView2 artifact"
        )
    if tauri_runtime_bundled is not expected_bundled:
        raise DesktopReleaseError(
            "WebView2 packaging mismatch: Tauri runtime-byte bundling does not match its authorized mode"
        )
    return WebView2Binding(
        tauri_install_mode=tauri_install_mode,
        manifest_strategy=manifest_strategy,
        runtime_bytes_bundled=tauri_runtime_bundled,
    )


def inspect_desktop_bundle_config(
    config_path: str | os.PathLike[str],
    *,
    expected_version: str = DEFAULT_VERSION,
    package_json: str | os.PathLike[str] | None = None,
    lockfile: str | os.PathLike[str] | None = None,
    runtime_manifest: str | os.PathLike[str] | None = None,
    allow_development: bool = False,
    platform_config: str | os.PathLike[str] | Mapping[str, Any] | None = None,
    config_overlays: Sequence[str | os.PathLike[str] | Mapping[str, Any]] = (),
) -> DesktopBundlePreflight:
    """Verify the static contract for an unsigned Windows NSIS build.

    Managed runtimes and model weights are staged after installation.  The
    preflight therefore rejects Tauri ``resources`` and ``externalBin``
    entries entirely; the only payload Tauri may produce is the Jinx shell and
    its embedded frontend.  The same contract is checked again by the Windows
    smoke script after the build.
    """

    expected_nsis_installer_name(expected_version)
    config = _effective_tauri_config(
        Path(config_path),
        platform_config=platform_config,
        config_overlays=config_overlays,
    )
    if config.get("productName") != "Jinx":
        raise DesktopReleaseError("Tauri productName must be Jinx")
    if config.get("version") != expected_version:
        raise DesktopReleaseError("Tauri config version does not match the expected desktop version")
    if config.get("identifier") != "app.jinx.local":
        raise DesktopReleaseError("Tauri identifier must remain app.jinx.local")

    build = config.get("build")
    if not isinstance(build, Mapping):
        raise DesktopReleaseError("Tauri build configuration is missing")
    before_build = build.get("beforeBuildCommand")
    frontend_dist = build.get("frontendDist")
    if before_build != "npm run desktop:web:build":
        raise DesktopReleaseError("Tauri beforeBuildCommand must build the embedded desktop frontend")
    if frontend_dist != "../desktop/dist":
        raise DesktopReleaseError("Tauri frontendDist must remain ../desktop/dist")

    bundle = config.get("bundle")
    if not isinstance(bundle, Mapping) or bundle.get("active") is not True:
        raise DesktopReleaseError("Tauri bundling must be active")
    targets = bundle.get("targets")
    if not isinstance(targets, list) or targets != ["nsis"]:
        raise DesktopReleaseError('Tauri bundle targets must be exactly ["nsis"]')
    for field in ("resources", "externalBin"):
        value = bundle.get(field)
        if value not in (None, [], {}):
            raise DesktopReleaseError(
                f"Tauri bundle.{field} must stay empty; managed runtimes are staged after installation"
            )

    windows = bundle.get("windows")
    if not isinstance(windows, Mapping):
        raise DesktopReleaseError("Tauri Windows bundle configuration is missing")
    webview = windows.get("webviewInstallMode")
    if not isinstance(webview, Mapping):
        raise DesktopReleaseError("Tauri WebView2 install mode is missing")
    webview_binding = _webview2_tauri_binding(webview)
    if runtime_manifest is not None:
        manifest_input = _load_json_object(Path(runtime_manifest), "runtime manifest")
        manifest_payload = manifest_input.get("payload", manifest_input)
        try:
            validate_manifest(manifest_payload, allow_development=allow_development)
        except Exception as exc:
            raise DesktopReleaseError(f"runtime manifest validation failed: {exc}") from exc
        validate_webview2_manifest_binding(
            manifest_payload,
            tauri_install_mode=webview_binding.tauri_install_mode,
            tauri_runtime_bundled=webview_binding.runtime_bytes_bundled,
        )
    nsis = windows.get("nsis")
    if not isinstance(nsis, Mapping) or nsis.get("installMode") != "currentUser":
        raise DesktopReleaseError("Tauri NSIS installMode must remain currentUser")

    lockfile_version: int | None = None
    if package_json is not None:
        package = _load_json_object(Path(package_json), "package.json")
        if package.get("version") != expected_version:
            raise DesktopReleaseError("package.json version does not match the expected desktop version")
        scripts = package.get("scripts")
        if not isinstance(scripts, Mapping):
            raise DesktopReleaseError("package.json scripts are missing")
        if scripts.get("desktop:build") != "tauri build --config src-tauri/tauri.conf.json":
            raise DesktopReleaseError("package.json desktop:build must invoke the checked-in Tauri config")
        if scripts.get("desktop:web:build") != "vite build --config desktop/vite.config.ts":
            raise DesktopReleaseError("package.json desktop:web:build must invoke the checked-in Vite config")

    if lockfile is not None:
        lock = _load_json_object(Path(lockfile), "package-lock.json")
        lockfile_version = lock.get("lockfileVersion")
        if not isinstance(lockfile_version, int) or isinstance(lockfile_version, bool) or lockfile_version < 1:
            raise DesktopReleaseError("package-lock.json lockfileVersion must be a positive integer")

    return DesktopBundlePreflight(
        app_version=expected_version,
        installer_filename=expected_nsis_installer_name(expected_version),
        identifier="app.jinx.local",
        targets=("nsis",),
        install_mode="currentUser",
        webview_install_mode=webview_binding.tauri_install_mode,
        webview_install_silent=webview.get("silent") is True,
        webview_manifest_strategy=webview_binding.manifest_strategy,
        webview_runtime_bundled=webview_binding.runtime_bytes_bundled,
        before_build_command=before_build,
        frontend_dist=frontend_dist,
        runtime_payloads_bundled=False,
        npm_lockfile_version=lockfile_version,
    )


def _iter_files(root: Path) -> tuple[Path, ...]:
    if not root.exists():
        raise DesktopReleaseError(f"package root does not exist: {root}")
    if root.is_symlink():
        raise DesktopReleaseError(f"package root must not be a symlink: {root}")
    if not root.is_dir():
        raise DesktopReleaseError(f"package root is not a directory: {root}")
    try:
        files_list: list[Path] = []
        for path in root.rglob("*"):
            if path.is_symlink():
                raise DesktopReleaseError(f"package root contains an unsupported symlink: {path}")
            if path.is_file():
                files_list.append(path)
        files = tuple(files_list)
    except OSError as exc:
        raise DesktopReleaseError(f"cannot inspect package root {root}: {exc}") from exc
    return tuple(sorted(files, key=lambda path: path.as_posix().lower()))


def forbidden_payload_paths(root: str | os.PathLike[str]) -> tuple[str, ...]:
    """Return forbidden model/driver/toolkit paths below *root*.

    The result is sorted and relative, making it suitable for deterministic
    CI output.  The scanner never opens binaries or archives; a Windows smoke
    run can pass an extracted install directory for the strongest check.
    """

    package_root = Path(root)
    matches: list[str] = []
    for path in _iter_files(package_root):
        relative = _relative_display(path, package_root)
        normalized = f"/{relative.lower().replace('\\', '/')}/"
        filename = path.name.lower()
        suffix = path.suffix.lower()
        forbidden = suffix in FORBIDDEN_EXTENSIONS
        forbidden = forbidden or filename in FORBIDDEN_NAMES
        forbidden = forbidden or any(
            token in filename for token in ("nvidia-driver", "cuda-toolkit", "cudatoolkit", "full-cuda", "nvcc")
        )
        forbidden = forbidden or any(token in normalized for token in FORBIDDEN_RUNTIME_PATH_TOKENS)
        forbidden = forbidden or any(token in normalized for token in FORBIDDEN_PATH_TOKENS)
        # ``.bin`` is common in application tooling, so only reject it when
        # the name clearly denotes a model rather than a generic resource.
        if suffix == ".bin" and WEIGHT_NAME_RE.search(path.stem):
            forbidden = True
        if WEIGHT_NAME_RE.search(path.stem) and any(
            marker in normalized for marker in ("/models/", "/weights/", "/checkpoints/", "/diffusion_models/")
        ):
            forbidden = True
        if forbidden:
            matches.append(relative)
    return tuple(sorted(matches))


def find_nsis_installer(
    bundle_root: str | os.PathLike[str],
    *,
    expected_version: str = DEFAULT_VERSION,
) -> Path:
    """Find exactly one expected Jinx x64 NSIS installer below *bundle_root*."""

    root = Path(bundle_root)
    candidates = tuple(
        path
        for path in _iter_files(root)
        if path.suffix.lower() == ".exe" and path.name.lower().endswith("-setup.exe")
    )
    expected_name = expected_nsis_installer_name(expected_version).lower()
    matching = tuple(path for path in candidates if path.name.lower() == expected_name)
    if not matching:
        available = ", ".join(_relative_display(path, root) for path in candidates) or "none"
        raise DesktopReleaseError(f"expected NSIS installer {expected_name!r} was not found below {root} (found: {available})")
    if len(matching) != 1:
        names = ", ".join(_relative_display(path, root) for path in matching)
        raise DesktopReleaseError(f"expected exactly one NSIS installer, found: {names}")
    return matching[0]


def inspect_installer(
    installer: str | os.PathLike[str],
    *,
    expected_version: str = DEFAULT_VERSION,
    package_root: str | os.PathLike[str] | None = None,
) -> InstallerInspection:
    """Check installer naming, version, bytes, and optional extracted layout."""

    path = Path(installer)
    if not path.exists():
        raise DesktopReleaseError(f"installer does not exist: {path}")
    if path.is_symlink():
        raise DesktopReleaseError(f"installer must not be a symlink: {path}")
    if not path.is_file():
        raise DesktopReleaseError(f"installer is not a regular file: {path}")
    if path.suffix.lower() != ".exe":
        raise DesktopReleaseError(f"installer must be an .exe: {path}")
    version = _version_from_installer_name(path)
    if version != expected_version:
        raise DesktopReleaseError(f"installer version {version} does not match expected {expected_version}")
    try:
        size_bytes = path.stat().st_size
    except OSError as exc:
        raise DesktopReleaseError(f"cannot inspect installer {path}: {exc}") from exc
    if size_bytes <= 0:
        raise DesktopReleaseError(f"installer is empty: {path}")
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise DesktopReleaseError(f"cannot hash installer {path}: {exc}") from exc
    forbidden = forbidden_payload_paths(package_root) if package_root is not None else ()
    if forbidden:
        joined = ", ".join(forbidden)
        raise DesktopReleaseError(f"forbidden model/driver/toolkit payload(s) found: {joined}")
    return InstallerInspection(
        path=path.as_posix(),
        filename=path.name,
        version=version,
        size_bytes=size_bytes,
        sha256=digest.hexdigest(),
        forbidden_paths=forbidden,
    )


def stage_installer(
    installer: str | os.PathLike[str],
    inventory: str | os.PathLike[str],
    artifact_root: str | os.PathLike[str],
    *,
    expected_version: str = DEFAULT_VERSION,
) -> StagedInstaller:
    """Copy a signed installer to the sole inventory-declared installer path.

    Compliance hashes the bytes at ``artifact_path``.  Staging is explicit and
    happens after Authenticode signing so the inventory cannot accidentally
    describe the pre-signing bytes.  The destination is validated as a
    relative path and remains below ``artifact_root``.
    """

    source = Path(installer)
    inspection = inspect_installer(source, expected_version=expected_version)
    try:
        data = load_contract_json(inventory)
    except Exception as exc:
        raise DesktopReleaseError(f"release inventory could not be read: {exc}") from exc
    if not isinstance(data, Mapping):
        raise DesktopReleaseError("release inventory must be a JSON object")
    components = data.get("components")
    if not isinstance(components, list):
        raise DesktopReleaseError("release inventory components must be an array")
    installer_components = [component for component in components if isinstance(component, Mapping) and component.get("kind") == "installer"]
    if len(installer_components) != 1:
        raise DesktopReleaseError("release inventory must declare exactly one installer component")
    component = installer_components[0]
    artifact_path = component.get("artifact_path")
    if not isinstance(artifact_path, str) or not artifact_path:
        raise DesktopReleaseError("release inventory installer artifact_path is missing")
    if component.get("version") != expected_version:
        raise DesktopReleaseError("release inventory installer version does not match the built installer")
    relative = artifact_path.replace("\\", "/")
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts or relative.startswith("/"):
        raise DesktopReleaseError("release inventory installer artifact_path must stay relative to artifact root")
    root = Path(artifact_root).resolve()
    destination = (root / relative_path).resolve()
    if destination != root and root not in destination.parents:
        raise DesktopReleaseError("release inventory installer artifact_path escapes artifact root")
    if destination.exists() and destination.is_symlink():
        raise DesktopReleaseError("release inventory installer destination cannot be a symlink")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    except OSError as exc:
        raise DesktopReleaseError(f"cannot stage installer at {destination}: {exc}") from exc
    return StagedInstaller(
        source=source.as_posix(),
        destination=_relative_display(destination, root),
        version=inspection.version,
        size_bytes=inspection.size_bytes,
        sha256=inspection.sha256,
    )


def _verified_runtime(
    envelope_path: Path,
    public_key: Path,
    key_id: str,
    *,
    allow_development: bool,
    target: CompatibilityTarget,
) -> Any:
    try:
        envelope = load_contract_json(envelope_path)
        return verify_envelope(
            envelope,
            public_key,
            expected_key_id=key_id,
            target=target,
            allow_development=allow_development,
        )
    except Exception as exc:
        if isinstance(exc, DesktopReleaseError):
            raise
        raise DesktopReleaseError(f"runtime manifest verification failed: {exc}") from exc


def _verified_catalog(
    envelope_path: Path,
    public_key: Path,
    key_id: str,
    *,
    allow_development: bool,
    client_version: str,
) -> Any:
    try:
        envelope = load_contract_json(envelope_path)
        return verify_catalog_envelope(
            envelope,
            public_key,
            expected_key_id=key_id,
            client_version=client_version,
            allow_development=allow_development,
        )
    except Exception as exc:
        if isinstance(exc, DesktopReleaseError):
            raise
        raise DesktopReleaseError(f"model catalog verification failed: {exc}") from exc


def _verify_compliance_report(
    path: Path,
    *,
    expected_outcome: str,
    bundle_dir: Path | None = None,
) -> Mapping[str, Any]:
    if expected_outcome not in {"pass", "blocked"}:
        raise DesktopReleaseError(f"unsupported expected compliance outcome: {expected_outcome}")
    try:
        report = load_contract_json(path)
    except Exception as exc:
        raise DesktopReleaseError(f"compliance report could not be read: {exc}") from exc
    if not isinstance(report, dict):
        raise DesktopReleaseError("compliance report must be a JSON object")
    allowed = {
        "schema",
        "schema_version",
        "outcome",
        "blocker_count",
        "blockers",
        "component_status",
        "inventory_sha256",
        "outputs",
        "release",
        "runtime_manifest",
    }
    unknown = sorted(set(report) - allowed)
    required = {"schema", "schema_version", "outcome", "blocker_count", "blockers", "release", "runtime_manifest"}
    missing = sorted(required - set(report))
    if unknown:
        raise DesktopReleaseError(f"compliance report contains unknown field(s): {', '.join(unknown)}")
    if missing:
        raise DesktopReleaseError(f"compliance report is missing field(s): {', '.join(missing)}")
    if report["schema"] != "jinx.release-compliance-report" or report["schema_version"] != 1:
        raise DesktopReleaseError("compliance report schema is unsupported")
    if report["outcome"] != expected_outcome:
        raise DesktopReleaseError(
            f"compliance outcome is {report['outcome']!r}; expected {expected_outcome!r}"
        )
    if not isinstance(report["blocker_count"], int) or isinstance(report["blocker_count"], bool):
        raise DesktopReleaseError("compliance report blocker_count must be an integer")
    blockers = report["blockers"]
    if not isinstance(blockers, list) or len(blockers) != report["blocker_count"]:
        raise DesktopReleaseError("compliance report blockers do not match blocker_count")
    if expected_outcome == "pass" and report["blocker_count"] != 0:
        raise DesktopReleaseError("passing compliance report cannot contain blockers")
    if expected_outcome == "blocked" and report["blocker_count"] == 0:
        raise DesktopReleaseError("blocked compliance report must contain at least one blocker")
    if bundle_dir is not None:
        outputs = report.get("outputs")
        if not isinstance(outputs, Mapping):
            raise DesktopReleaseError("compliance report outputs metadata is missing")
        expected_outputs = ("provenance", "sbom", "source_offer", "third_party_notices")
        for output_name in expected_outputs:
            relative_name = outputs.get(output_name)
            if not isinstance(relative_name, str) or not relative_name:
                raise DesktopReleaseError(f"compliance report output {output_name} is missing")
            relative_path = Path(relative_name.replace("\\", "/"))
            if relative_path.is_absolute() or ".." in relative_path.parts or relative_name.startswith("/"):
                raise DesktopReleaseError(f"compliance report output {output_name} is not safely relative")
            root = bundle_dir.resolve()
            candidate = root / relative_path
            if candidate.is_symlink():
                raise DesktopReleaseError(f"compliance report output {output_name} must not be a symlink")
            output_path = candidate.resolve()
            if output_path != root and root not in output_path.parents:
                raise DesktopReleaseError(f"compliance report output {output_name} escapes its bundle")
            if not output_path.is_file() or output_path.stat().st_size <= 0:
                raise DesktopReleaseError(f"compliance report output {output_name} is unavailable")
    return report


def verify_release_inputs(
    *,
    runtime_manifest: str | os.PathLike[str],
    runtime_public_key: str | os.PathLike[str],
    runtime_key_id: str,
    catalog_envelope: str | os.PathLike[str],
    catalog_public_key: str | os.PathLike[str],
    catalog_key_id: str,
    compliance_report: str | os.PathLike[str],
    compliance_bundle: str | os.PathLike[str] | None = None,
    expected_compliance: str = "pass",
    allow_development: bool = False,
    expected_app_version: str | None = None,
    client_version: str = DEFAULT_CLIENT_VERSION,
    api_version: str = DEFAULT_API_VERSION,
    windows_build: int = DEFAULT_WINDOWS_BUILD,
    capabilities: Sequence[str] = DEFAULT_CAPABILITIES,
    tauri_config: str | os.PathLike[str] | None = None,
    tauri_platform_config: str | os.PathLike[str] | Mapping[str, Any] | None = None,
    tauri_config_overlays: Sequence[str | os.PathLike[str] | Mapping[str, Any]] = (),
) -> ReleaseInputInspection:
    """Verify the signed runtime/catalog envelopes and compliance outcome."""

    if windows_build < 1:
        raise DesktopReleaseError("windows build must be positive")
    target = CompatibilityTarget(
        os="windows",
        arch="x86_64",
        windows_build=windows_build,
        client_version=client_version,
        api_version=api_version,
        gpu_vendor="nvidia",
        capabilities=frozenset(capabilities),
    )
    runtime = _verified_runtime(
        Path(runtime_manifest),
        Path(runtime_public_key),
        runtime_key_id,
        allow_development=allow_development,
        target=target,
    )
    catalog = _verified_catalog(
        Path(catalog_envelope),
        Path(catalog_public_key),
        catalog_key_id,
        allow_development=allow_development,
        client_version=client_version,
    )
    report = _verify_compliance_report(
        Path(compliance_report),
        expected_outcome=expected_compliance,
        bundle_dir=Path(compliance_bundle) if compliance_bundle is not None else None,
    )

    runtime_payload = runtime.payload
    catalog_payload = catalog.payload
    release = runtime_payload.get("release")
    if not isinstance(release, Mapping):
        raise DesktopReleaseError("verified runtime manifest has no release metadata")
    runtime_version = release.get("runtime_version")
    manifest_id = runtime_payload.get("manifest_id")
    catalog_id = catalog_payload.get("catalog_id")
    catalog_version = catalog_payload.get("catalog_version")
    if not all(isinstance(value, str) and value for value in (manifest_id, runtime_version, catalog_id, catalog_version)):
        raise DesktopReleaseError("verified release inputs have incomplete identity metadata")
    if expected_app_version is not None and release.get("app_version") != expected_app_version:
        raise DesktopReleaseError("runtime manifest app_version does not match the built desktop version")
    if tauri_config is not None:
        bundle = inspect_desktop_bundle_config(
            tauri_config,
            expected_version=str(release.get("app_version", expected_app_version or DEFAULT_VERSION)),
            platform_config=tauri_platform_config,
            config_overlays=tauri_config_overlays,
        )
        validate_webview2_manifest_binding(
            runtime_payload,
            tauri_install_mode=bundle.webview_install_mode,
            tauri_runtime_bundled=bundle.webview_runtime_bundled,
        )
    if not isinstance(runtime.envelope, Mapping) or not isinstance(catalog.envelope, Mapping):
        raise DesktopReleaseError("verified envelope metadata is malformed")
    report_runtime = report["runtime_manifest"]
    if not isinstance(report_runtime, Mapping):
        raise DesktopReleaseError("compliance report runtime_manifest metadata is malformed")
    try:
        envelope_digest = hashlib.sha256(Path(runtime_manifest).read_bytes()).hexdigest()
    except OSError as exc:
        raise DesktopReleaseError(f"cannot hash runtime manifest envelope: {exc}") from exc
    expected_runtime_report = {
        "envelope_sha256": envelope_digest,
        "key_id": runtime.envelope["key_id"],
        "manifest_id": manifest_id,
        "payload_sha256": runtime.envelope["payload_sha256"],
        "signature_verified": True,
    }
    for field, expected in expected_runtime_report.items():
        if report_runtime.get(field) != expected:
            raise DesktopReleaseError(f"compliance report runtime_manifest.{field} does not match the verified envelope")
    report_release = report.get("release")
    if not isinstance(report_release, Mapping):
        raise DesktopReleaseError("compliance report release metadata is malformed")
    if report_release.get("app_version") != release.get("app_version"):
        raise DesktopReleaseError("compliance report release app_version does not match the runtime manifest")
    return ReleaseInputInspection(
        runtime_manifest_id=manifest_id,
        runtime_manifest_version=runtime_version,
        runtime_manifest_key_id=str(runtime.envelope["key_id"]),
        catalog_id=catalog_id,
        catalog_version=catalog_version,
        catalog_key_id=str(catalog.envelope["key_id"]),
        compliance_outcome=str(report["outcome"]),
        compliance_schema=str(report["schema"]),
    )


def _add_target_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--client-version", default=DEFAULT_CLIENT_VERSION)
    parser.add_argument("--api-version", default=DEFAULT_API_VERSION)
    parser.add_argument("--windows-build", type=int, default=DEFAULT_WINDOWS_BUILD)
    parser.add_argument("--capability", action="append", dest="capabilities", default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    package_parser = subparsers.add_parser("verify-package", help="verify a built x64 NSIS bundle")
    package_parser.add_argument("--bundle-root", required=True, type=Path)
    package_parser.add_argument("--version", default=DEFAULT_VERSION)
    package_parser.add_argument("--package-root", type=Path, help="extracted install root to scan for forbidden payloads")

    installer_parser = subparsers.add_parser("verify-installer", help="verify one NSIS installer")
    installer_parser.add_argument("--installer", required=True, type=Path)
    installer_parser.add_argument("--version", default=DEFAULT_VERSION)
    installer_parser.add_argument("--package-root", type=Path, help="extracted install root to scan for forbidden payloads")

    stage_parser = subparsers.add_parser("stage-installer", help="copy the final installer to its inventory path")
    stage_parser.add_argument("--installer", required=True, type=Path)
    stage_parser.add_argument("--inventory", required=True, type=Path)
    stage_parser.add_argument("--artifact-root", required=True, type=Path)
    stage_parser.add_argument("--version", default=DEFAULT_VERSION)

    preflight_parser = subparsers.add_parser(
        "preflight",
        help="verify the deterministic Tauri/NSIS packaging contract before building",
    )
    preflight_parser.add_argument("--config", required=True, type=Path)
    preflight_parser.add_argument("--package-json", type=Path)
    preflight_parser.add_argument("--lockfile", type=Path)
    preflight_parser.add_argument("--version", default=DEFAULT_VERSION)
    preflight_parser.add_argument(
        "--runtime-manifest",
        type=Path,
        help="runtime-manifest payload or envelope to bind to the Tauri WebView2 mode",
    )
    preflight_parser.add_argument(
        "--development",
        action="store_true",
        help="allow checked-in example fixtures when validating the preflight manifest",
    )
    preflight_parser.add_argument(
        "--config-overlay",
        action="append",
        default=[],
        type=Path,
        help="Tauri CLI --config overlay path; may be repeated in merge order",
    )

    inputs_parser = subparsers.add_parser("verify-inputs", help="verify signed release inputs and compliance outcome")
    inputs_parser.add_argument("--runtime-manifest", required=True, type=Path)
    inputs_parser.add_argument("--runtime-public-key", required=True, type=Path)
    inputs_parser.add_argument("--runtime-key-id", required=True)
    inputs_parser.add_argument("--catalog-envelope", required=True, type=Path)
    inputs_parser.add_argument("--catalog-public-key", required=True, type=Path)
    inputs_parser.add_argument("--catalog-key-id", required=True)
    inputs_parser.add_argument("--compliance-report", required=True, type=Path)
    inputs_parser.add_argument("--compliance-dir", type=Path, help="generated compliance bundle directory")
    inputs_parser.add_argument(
        "--tauri-config",
        type=Path,
        default=Path("src-tauri/tauri.conf.json"),
        help="checked-in Tauri config whose WebView2 mode must match the verified runtime manifest",
    )
    inputs_parser.add_argument(
        "--tauri-config-overlay",
        action="append",
        default=[],
        type=Path,
        help="Tauri CLI --config overlay path; may be repeated in merge order",
    )
    inputs_parser.add_argument("--app-version", help="desktop version expected in the runtime manifest")
    inputs_parser.add_argument("--expect-compliance", choices=("pass", "blocked"), default="pass")
    inputs_parser.add_argument("--development", action="store_true", help="allow checked-in example fixtures")
    _add_target_arguments(inputs_parser)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "verify-package":
            installer = find_nsis_installer(args.bundle_root, expected_version=args.version)
            inspection = inspect_installer(
                installer,
                expected_version=args.version,
                package_root=args.package_root or args.bundle_root,
            )
            print(_canonical_json(asdict(inspection)).decode("ascii"))
            return 0
        if args.command == "verify-installer":
            inspection = inspect_installer(
                args.installer,
                expected_version=args.version,
                package_root=args.package_root,
            )
            print(_canonical_json(asdict(inspection)).decode("ascii"))
            return 0
        if args.command == "stage-installer":
            staged = stage_installer(
                args.installer,
                args.inventory,
                args.artifact_root,
                expected_version=args.version,
            )
            print(_canonical_json(asdict(staged)).decode("ascii"))
            return 0
        if args.command == "preflight":
            inspection = inspect_desktop_bundle_config(
                args.config,
                expected_version=args.version,
                package_json=args.package_json,
                lockfile=args.lockfile,
                runtime_manifest=args.runtime_manifest,
                allow_development=args.development,
                config_overlays=args.config_overlay,
            )
            print(_canonical_json(asdict(inspection)).decode("ascii"))
            return 0
        if args.command == "verify-inputs":
            inspection = verify_release_inputs(
                runtime_manifest=args.runtime_manifest,
                runtime_public_key=args.runtime_public_key,
                runtime_key_id=args.runtime_key_id,
                catalog_envelope=args.catalog_envelope,
                catalog_public_key=args.catalog_public_key,
                catalog_key_id=args.catalog_key_id,
                compliance_report=args.compliance_report,
                compliance_bundle=args.compliance_dir,
                expected_compliance=args.expect_compliance,
                allow_development=args.development,
                expected_app_version=args.app_version,
                client_version=args.client_version,
                api_version=args.api_version,
                windows_build=args.windows_build,
                capabilities=args.capabilities if args.capabilities is not None else DEFAULT_CAPABILITIES,
                tauri_config=args.tauri_config,
                tauri_config_overlays=args.tauri_config_overlay,
            )
            print(_canonical_json(asdict(inspection)).decode("ascii"))
            return 0
    except (DesktopReleaseError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
