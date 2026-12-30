"""Put ``setup-hardware-skills/scripts`` (hosting ``kicad_hw``) on ``sys.path``.

Import this module before importing ``kicad_hw``:

    import _hw_path  # noqa: F401
    from kicad_hw import sexp, toolchain
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_SKILLS_DIR = Path(__file__).resolve().parents[2]


def _find_repo_root() -> Path | None:
    cur = Path.cwd().resolve()
    for candidate in (cur, *cur.parents):
        if (
            (candidate / ".git").exists()
            or (candidate / ".agents" / "skills").is_dir()
            or (candidate / ".claude" / "skills").is_dir()
            or (candidate / ".agents" / "plugins").is_dir()
            or (candidate / ".agents" / "lib").is_dir()
        ):
            return candidate
    return None


def _iter_plugin_skill_dirs(plugins_dir: Path) -> list[Path]:
    if not plugins_dir.is_dir():
        return []
    return sorted(p for p in plugins_dir.glob("*/skills") if p.is_dir())


def _candidate_skill_roots() -> list[Path]:
    """Return ordered candidate skills parent directories (5-level discovery)."""
    roots: list[Path] = []

    # 1. Explicit env override (os.pathsep-delimited)
    env_dirs = os.environ.get("KICAD_HW_SKILLS_DIRS", "")
    if env_dirs:
        for raw in env_dirs.split(os.pathsep):
            entry = raw.strip()
            if entry:
                roots.append(Path(entry).expanduser())

    # 2. Repo-local skills and repo-local plugins
    repo_root = _find_repo_root()
    if repo_root is not None:
        roots.extend(
            (repo_root / ".agents" / "skills", repo_root / ".claude" / "skills")
        )
        roots.extend(_iter_plugin_skill_dirs(repo_root / ".agents" / "plugins"))

    # 3. Sibling SKILLS_ROOT
    roots.append(_SKILLS_DIR)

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


def ensure_kicad_hw_on_path() -> Path:
    """Locate ``kicad_hw`` across the 5-level discovery order and add to ``sys.path``."""
    for skills_root in _candidate_skill_roots():
        candidate = skills_root / "setup-hardware-skills" / "scripts"
        if (candidate / "kicad_hw").is_dir():
            cand_str = str(candidate)
            if cand_str not in sys.path:
                sys.path.insert(0, cand_str)
            return candidate
    raise ModuleNotFoundError(
        "Could not locate kicad_hw under setup-hardware-skills/scripts "
        f"(searched KICAD_HW_SKILLS_DIRS, repo-local, sibling {_SKILLS_DIR}, and global skill roots). "
        "Install the full hardware skill pack (including setup-hardware-skills)."
    )


ensure_kicad_hw_on_path()
