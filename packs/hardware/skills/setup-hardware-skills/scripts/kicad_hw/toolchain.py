"""Local KiCad 10 toolchain discovery and subprocess helpers.

Python 3.9+ stdlib-only. Locates repo root, skill script directories, ``kicad-cli``,
``KICAD_PYTHON`` (with ``pcbnew``), ``ngspice``, installed ``kicad-happy`` scripts,
and the image rasterizer (``sips`` on macOS, ``pdftoppm`` + ``PIL`` on Linux).
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

MACOS_KICAD_CLI = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
MACOS_KICAD_PYTHON = Path(
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3"
)
# Skills parent directory hosting ``setup-hardware-skills/scripts/kicad_hw``.
SKILLS_ROOT = Path(__file__).resolve().parents[3]

_BENIGN_STDERR_PATTERNS = (
    re.compile(
        r"Error:\s+Directory\s+'.*Preferences/kicad.*'\s+couldn't be created\s+\(error 17: File exists\)"
    ),
    re.compile(r"^Fontconfig warning:"),
)


class ToolchainError(RuntimeError):
    """Raised when a required hardware toolchain binary is missing or fails."""


@dataclass(frozen=True)
class CommandResult:
    """Result of invoking an external toolchain subprocess."""

    returncode: int
    stdout: str
    stderr: str
    raw_stderr: str
    cmd: list[str]


def strip_benign_kicad_stderr(stderr: str) -> str:
    """Remove benign macOS wx preference and Fontconfig warning lines from stderr."""
    if not stderr:
        return ""
    kept: list[str] = []
    for line in stderr.splitlines():
        if any(pat.search(line) for pat in _BENIGN_STDERR_PATTERNS):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def find_repo_root(start: Path | str | None = None) -> Path:
    """Walk upward from *start* (default CWD) to locate a repo root (``.git`` or skills dir)."""
    cur = Path(start).resolve() if start is not None else Path.cwd().resolve()
    if cur.is_file():
        cur = cur.parent

    for candidate in (cur, *cur.parents):
        if (
            (candidate / ".git").exists()
            or (candidate / ".agents" / "skills").is_dir()
            or (candidate / ".claude" / "skills").is_dir()
            or (candidate / ".agents" / "plugins").is_dir()
            or (candidate / ".agents" / "lib").is_dir()
        ):
            return candidate
    raise FileNotFoundError(
        f"Could not locate repo root (.git or skills dir) walking upward from {cur}"
    )


def _iter_plugin_skill_dirs(plugins_dir: Path) -> list[Path]:
    """Return sorted ``<plugins_dir>/*/skills`` directories that exist."""
    if not plugins_dir.is_dir():
        return []
    return sorted(p for p in plugins_dir.glob("*/skills") if p.is_dir())


def _candidate_skill_roots(repo_root: Path | str | None = None) -> list[Path]:
    """Return ordered candidate skills parent directories.

    Priority order:
    1. ``KICAD_HW_SKILLS_DIRS`` environment variable (``os.pathsep``-delimited)
    2. ``<repo>/.agents/skills``, ``<repo>/.claude/skills``, ``<repo>/.agents/plugins/*/skills``
    3. Sibling ``SKILLS_ROOT`` (``Path(__file__).resolve().parents[3]``)
    4. ``~/.gemini/config/skills``, ``~/.gemini/config/plugins/*/skills``
    5. ``~/.agents/skills``, ``~/.claude/skills``
    """
    roots: list[Path] = []

    # 1. Explicit env override
    env_dirs = os.environ.get("KICAD_HW_SKILLS_DIRS", "")
    if env_dirs:
        for raw in env_dirs.split(os.pathsep):
            entry = raw.strip()
            if entry:
                roots.append(Path(entry).expanduser())

    # 2. Repo-local skills and repo-local plugins
    resolved_repo: Path | None = None
    if repo_root is not None:
        resolved_repo = Path(repo_root).resolve()
    else:
        try:
            resolved_repo = find_repo_root()
        except FileNotFoundError:
            resolved_repo = None
    if resolved_repo is not None:
        roots.extend(
            (resolved_repo / ".agents" / "skills", resolved_repo / ".claude" / "skills")
        )
        roots.extend(_iter_plugin_skill_dirs(resolved_repo / ".agents" / "plugins"))

    # 3. Sibling SKILLS_ROOT
    roots.append(SKILLS_ROOT)

    # 4. Global Antigravity / Gemini config skills and plugins
    home = Path.home()
    roots.append(home / ".gemini" / "config" / "skills")
    roots.extend(_iter_plugin_skill_dirs(home / ".gemini" / "config" / "plugins"))

    # 5. Global skills.sh / Claude skills
    roots.extend((home / ".agents" / "skills", home / ".claude" / "skills"))

    seen: set[Path] = set()
    unique: list[Path] = []
    for d in roots:
        try:
            key = d.resolve()
        except OSError:
            key = d
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def find_skill_dir(
    skill_name: str, *, repo_root: Path | str | None = None
) -> Path | None:
    """Locate an installed skill directory across project-local, sibling, and global roots."""
    for skills_root in _candidate_skill_roots(repo_root):
        cand = skills_root / skill_name
        if cand.is_dir():
            return cand
    return None


def find_skill_script(
    skill_name: str, script_name: str, *, repo_root: Path | str | None = None
) -> Path | None:
    """Locate ``<skill>/scripts/<script_name>`` across project-local, sibling, and global roots."""
    for skills_root in _candidate_skill_roots(repo_root):
        target = skills_root / skill_name / "scripts" / script_name
        if target.is_file():
            return target
    return None


def add_skill_scripts(
    *skill_names: str, repo_root: Path | str | None = None
) -> list[Path]:
    """Append ``<skill>/scripts`` to ``sys.path`` for each installed skill."""
    added: list[Path] = []
    for name in skill_names:
        skill_dir = find_skill_dir(name, repo_root=repo_root)
        if skill_dir is None:
            continue
        scripts_dir = skill_dir / "scripts"
        if scripts_dir.is_dir():
            scripts_str = str(scripts_dir)
            if scripts_str not in sys.path:
                sys.path.insert(0, scripts_str)
            added.append(scripts_dir)
    return added


def find_kicad_cli() -> Path | None:
    """Locate ``kicad-cli`` via ``KICAD_CLI``, ``PATH``, or the macOS KiCad bundle."""
    env_cli = os.environ.get("KICAD_CLI")
    if env_cli:
        p = Path(env_cli)
        if p.is_file() and os.access(p, os.X_OK):
            return p

    which_cli = shutil.which("kicad-cli")
    if which_cli:
        return Path(which_cli)

    if MACOS_KICAD_CLI.is_file() and os.access(MACOS_KICAD_CLI, os.X_OK):
        return MACOS_KICAD_CLI
    return None


def run_kicad_cli(
    args: Sequence[str],
    *,
    cwd: Path | str | None = None,
    check: bool = False,
    timeout: float | None = 120.0,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    """Run ``kicad-cli`` with stdout/stderr separated and benign wx warnings filtered."""
    cli = find_kicad_cli()
    if cli is None:
        raise ToolchainError(
            "kicad-cli not found in KICAD_CLI, PATH, or /Applications/KiCad"
        )

    cmd = [str(cli), *[str(a) for a in args]]
    proc_env = dict(os.environ)
    if env:
        proc_env.update(env)

    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=proc_env,
        check=False,
    )
    cleaned_stderr = strip_benign_kicad_stderr(proc.stderr)
    result = CommandResult(
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=cleaned_stderr,
        raw_stderr=proc.stderr,
        cmd=cmd,
    )
    if check and proc.returncode != 0:
        detail = cleaned_stderr or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise ToolchainError(f"kicad-cli failed ({proc.returncode}): {detail}")
    return result


def _python_has_pcbnew(python_bin: Path) -> bool:
    try:
        if python_bin.resolve() == Path(sys.executable).resolve():
            return importlib.util.find_spec("pcbnew") is not None
    except OSError:
        pass
    try:
        proc = subprocess.run(
            [str(python_bin), "-c", "import pcbnew"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_kicad_python() -> Path | None:
    """Locate a Python interpreter with KiCad's ``pcbnew`` bindings.

    Resolution order:
    1. ``KICAD_PYTHON`` environment variable
    2. macOS KiCad bundle Python
    3. Current interpreter / system ``python3`` if ``import pcbnew`` succeeds
    """
    env_py = os.environ.get("KICAD_PYTHON")
    if env_py:
        p = Path(env_py)
        if p.is_file() and os.access(p, os.X_OK):
            return p

    if MACOS_KICAD_PYTHON.is_file() and os.access(MACOS_KICAD_PYTHON, os.X_OK):
        return MACOS_KICAD_PYTHON

    candidates: list[Path] = []
    if sys.executable:
        candidates.append(Path(sys.executable))
    which_py = shutil.which("python3")
    if which_py:
        p = Path(which_py)
        if p not in candidates:
            candidates.append(p)

    for cand in candidates:
        if cand.is_file() and _python_has_pcbnew(cand):
            return cand
    return None


def run_kicad_python(
    script: Path | str,
    args: Sequence[str] = (),
    *,
    cwd: Path | str | None = None,
    check: bool = False,
    timeout: float | None = 120.0,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    """Execute *script* under ``KICAD_PYTHON``."""
    kpy = find_kicad_python()
    if kpy is None:
        raise ToolchainError(
            "KICAD_PYTHON not found (set KICAD_PYTHON or install KiCad with pcbnew)"
        )

    cmd = [str(kpy), str(script), *[str(a) for a in args]]
    proc_env = dict(os.environ)
    if env:
        proc_env.update(env)

    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=proc_env,
        check=False,
    )
    cleaned_stderr = strip_benign_kicad_stderr(proc.stderr)
    result = CommandResult(
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=cleaned_stderr,
        raw_stderr=proc.stderr,
        cmd=cmd,
    )
    if check and proc.returncode != 0:
        detail = cleaned_stderr or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise ToolchainError(f"KICAD_PYTHON failed ({proc.returncode}): {detail}")
    return result


def find_kicad_happy_script(
    skill: str, script_name: str, *, repo_root: Path | str | None = None
) -> Path | None:
    """Locate an installed ``aklofas/kicad-happy`` script across local, sibling, and global roots."""
    return find_skill_script(skill, script_name, repo_root=repo_root)


def find_ngspice() -> Path | None:
    """Locate ``ngspice`` via ``NGSPICE_PATH`` or ``PATH``."""
    env_ng = os.environ.get("NGSPICE_PATH")
    if env_ng:
        p = Path(env_ng)
        if p.is_file() and os.access(p, os.X_OK):
            return p

    which_ng = shutil.which("ngspice")
    return Path(which_ng) if which_ng else None


def find_rasterizer() -> str | None:
    """Detect available PDF-to-PNG rasterizer: macOS ``sips`` first, then ``pdftoppm`` + ``PIL``."""
    if sys.platform == "darwin" and shutil.which("sips"):
        return "sips"
    if shutil.which("pdftoppm") and importlib.util.find_spec("PIL") is not None:
        return "pdftoppm+pil"
    return None


def default_out_dir(target_path: Path | str, namespace: str) -> Path:
    """Return a path-hash-namespaced default output directory under ``/tmp/<namespace>/``."""
    resolved = Path(target_path).resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
    return Path("/tmp") / namespace / f"{resolved.stem}-{digest}"


def prune_stale_renders(out_dir: Path) -> None:
    """Remove stale PNGs and ``manifest.json`` from an output directory before rendering."""
    if not out_dir.is_dir():
        return
    for stale in list(out_dir.glob("*.png")):
        try:
            stale.unlink()
        except OSError:
            pass
    manifest = out_dir / "manifest.json"
    if manifest.is_file():
        try:
            manifest.unlink()
        except OSError:
            pass
