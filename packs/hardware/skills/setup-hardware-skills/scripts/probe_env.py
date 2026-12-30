"""Read-only environment & repo state inspector plus idempotent config merge helpers.

Python 3.9+ stdlib-only. Used by the ``setup-hardware-skills`` skill to:
- Inspect KiCad design files, installed hardware and ``kicad-happy`` skills,
  local toolchain paths/versions, and existing repo configuration.
- Provide idempotent, non-destructive merge helpers for ``AGENTS.md``,
  ``docs/agents/hardware.md``, and ``.agents/hooks.json``.
"""

from __future__ import annotations

import argparse
import copy
import difflib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from kicad_hw import fab_presets, toolchain

SKILL_DIR = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = SKILL_DIR / "templates"
HOOK_TEMPLATES_DIR = TEMPLATES_DIR / "hooks"

HARDWARE_SKILLS: tuple[str, ...] = (
    "kicad-schematic-author",
    "kicad-pcb-layout",
    "analog-stage-verify",
    "eurorack-module",
    "kicad-visual-qa",
    "jlcpcb-release-pack",
    "extract-pdf-schematic",
    "describe-schematic-pdf",
    "eurorack-brutalist-panel",
    "kicad-silkscreen-markup",
)
SETUP_SKILL = "setup-hardware-skills"
KICAD_HAPPY_SKILLS: tuple[str, ...] = (
    "kicad",
    "emc",
    "spice",
    "bom",
    "jlcpcb",
    "lcsc",
    "pcbway",
    "datasheets",
)
HOOK_SCRIPT_MARKERS: tuple[str, ...] = (
    "block_pcb_text_patch.py",
    "visual_qa_gate.py",
)
GITIGNORE_HEADER = "# KiCad / hardware build artifacts"
RECOMMENDED_GITIGNORE_PATTERNS: tuple[str, ...] = (
    "*.lck",
    "*.kicad_prl",
    "*-backups/",
    "fp-info-cache",
    ".history/",
    "fab/",
    "analysis/**/*.cir",
    "analysis/**/*.log",
    "__pycache__/",
    "*.py[cod]",
    "datasheets/*.pdf",
)

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".agents",
        ".history",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".scratch",
        "__pycache__",
        "node_modules",
        "fab",
        "reference",
        "traces",
    }
)


def _should_skip_dir(name: str) -> bool:
    return name in _SKIP_DIRS or name.endswith("-backups") or name.startswith(".")


def _scan_design_files(root: Path) -> dict[str, Any]:
    kicad_pro: list[str] = []
    kicad_sch: list[str] = []
    kicad_pcb: list[str] = []
    script_dirs: set[str] = set()

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not _should_skip_dir(d))
        rel_dir = Path(dirpath).relative_to(root)

        if rel_dir.name == "scripts":
            script_dirs.add(rel_dir.as_posix())

        for fname in sorted(filenames):
            rel = (rel_dir / fname).as_posix() if rel_dir != Path(".") else fname
            if fname.endswith(".kicad_pro"):
                kicad_pro.append(rel)
            elif fname.endswith(".kicad_sch"):
                kicad_sch.append(rel)
            elif fname.endswith(".kicad_pcb"):
                kicad_pcb.append(rel)

    # Determine single-board vs multi-board layout by distinct non-panel stems / dirs
    board_keys: set[tuple[str, str]] = set()
    for path_str in (*kicad_pro, *kicad_pcb, *kicad_sch):
        p = Path(path_str)
        stem = p.stem
        if stem.endswith("-panel"):
            continue
        board_keys.add((p.parent.as_posix(), stem))

    if not board_keys:
        layout_type = "none"
    elif len(board_keys) == 1:
        layout_type = "single-board"
    else:
        layout_type = "multi-board"

    boards = [{"dir": bdir, "stem": bstem} for bdir, bstem in sorted(board_keys)]

    return {
        "kicad_pro": sorted(kicad_pro),
        "kicad_sch": sorted(kicad_sch),
        "kicad_pcb": sorted(kicad_pcb),
        "layout_type": layout_type,
        "boards": boards,
        "_script_dirs": sorted(script_dirs),
    }


def _run_version_cmd(
    cmd: list[str], timeout: float = 10.0, *, first_line_only: bool = True
) -> str | None:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode == 0 and out:
            return out.splitlines()[0].strip() if first_line_only else out
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _probe_toolchain() -> tuple[
    dict[str, Any], list[dict[str, str]], list[dict[str, str]]
]:
    warnings: list[dict[str, str]] = []
    advisories: list[dict[str, str]] = []

    # 1. kicad-cli
    cli_path = toolchain.find_kicad_cli()
    cli_ver = _run_version_cmd([str(cli_path), "--version"]) if cli_path else None
    kicad_cli_info = {
        "available": cli_path is not None,
        "path": str(cli_path) if cli_path else None,
        "version": cli_ver,
    }
    if cli_path is None:
        warnings.append(
            {
                "tool": "kicad-cli",
                "message": "kicad-cli not found in KICAD_CLI, PATH, or /Applications/KiCad.",
                "remediation": "Install KiCad 10 or set KICAD_CLI to the kicad-cli executable path.",
            }
        )

    # 2. KICAD_PYTHON / pcbnew
    kpy_path = toolchain.find_kicad_python()
    kpy_ver: str | None = None
    has_pcbnew = False
    if kpy_path is not None:
        raw = _run_version_cmd(
            [
                str(kpy_path),
                "-c",
                "import sys, pcbnew; print(sys.version.split()[0], pcbnew.Version())",
            ]
        )
        if raw:
            kpy_ver = raw
            has_pcbnew = True
        else:
            kpy_ver = _run_version_cmd([str(kpy_path), "--version"])
    kicad_python_info = {
        "available": kpy_path is not None,
        "path": str(kpy_path) if kpy_path else None,
        "version": kpy_ver,
        "has_pcbnew": has_pcbnew,
    }
    if kpy_path is None or not has_pcbnew:
        warnings.append(
            {
                "tool": "KICAD_PYTHON",
                "message": "Python interpreter with KiCad pcbnew bindings not found.",
                "remediation": "Install KiCad 10 or set KICAD_PYTHON to KiCad's bundled python3.",
            }
        )

    # 3. ngspice
    ng_path = toolchain.find_ngspice()
    ng_ver: str | None = None
    if ng_path is not None:
        raw = _run_version_cmd([str(ng_path), "--version"], first_line_only=False)
        if raw:
            m = re.search(r"ngspice-\S+", raw, flags=re.IGNORECASE)
            if m:
                ng_ver = m.group(0)
            else:
                for line in raw.splitlines():
                    if "ngspice" in line.lower():
                        ng_ver = line.strip("* ").strip()
                        break
                if ng_ver is None:
                    ng_ver = raw.splitlines()[0].strip()
    ngspice_info = {
        "available": ng_path is not None,
        "path": str(ng_path) if ng_path else None,
        "version": ng_ver,
    }
    if ng_path is None:
        warnings.append(
            {
                "tool": "ngspice",
                "message": "ngspice not found in NGSPICE_PATH or PATH.",
                "remediation": "Install ngspice (e.g., `brew install ngspice`) or set NGSPICE_PATH.",
            }
        )

    # 4. Rasterizer
    rast = toolchain.find_rasterizer()
    rasterizer_info = {
        "available": rast is not None,
        "backend": rast,
    }
    if rast is None:
        warnings.append(
            {
                "tool": "rasterizer",
                "message": "No PDF-to-PNG rasterizer found (macOS sips or Linux pdftoppm + Pillow).",
                "remediation": "On Linux, install poppler-utils (pdftoppm) and Pillow (PIL).",
            }
        )

    # 5. Optional PDF extraction & v1.4 schema validation advisories (non-blocking)
    pdftotext_path = shutil.which("pdftotext")
    pdftotext_info = {
        "available": pdftotext_path is not None,
        "path": pdftotext_path,
        "optional": True,
    }
    has_pypdf = importlib.util.find_spec("pypdf") is not None
    pypdf_info = {
        "available": has_pypdf,
        "optional": True,
    }
    has_jsonschema = importlib.util.find_spec("jsonschema") is not None
    jsonschema_info = {
        "available": has_jsonschema,
        "optional": True,
    }
    if pdftotext_path is None and not has_pypdf:
        advisories.append(
            {
                "tool": "pdf_extraction",
                "message": "Neither pdftotext nor pypdf is installed (needed for datasheets PDF text extraction).",
                "remediation": "Install with `brew install poppler` or `pip install pypdf`.",
            }
        )
    if not has_jsonschema:
        advisories.append(
            {
                "tool": "jsonschema",
                "message": "Python module jsonschema is not installed (needed for datasheets v1.4 schema validation).",
                "remediation": "Install with `pip install jsonschema`.",
            }
        )

    return (
        {
            "kicad_cli": kicad_cli_info,
            "kicad_python": kicad_python_info,
            "ngspice": ngspice_info,
            "rasterizer": rasterizer_info,
            "pdftotext": pdftotext_info,
            "pypdf": pypdf_info,
            "jsonschema": jsonschema_info,
        },
        warnings,
        advisories,
    )


def detect_install_mode(
    skills_root: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> str:
    """Classify how the hardware skill pack is installed.

    Returns one of:
    - ``"plugin"``: under ``.../plugins/.../skills``
    - ``"global"``: under ``~/.gemini/config/skills``, ``~/.agents/skills``, or ``~/.claude/skills``
    - ``"repo-local"``: under ``<repo>/.agents/skills`` or ``<repo>/.claude/skills``
    - ``"dev"``: running directly from a source checkout (none of the above)
    """
    resolved = (
        Path(skills_root).resolve()
        if skills_root is not None
        else SKILL_DIR.parent.resolve()
    )
    parts = resolved.parts

    # Plugin install: .../plugins/<plugin-name>/skills
    if "plugins" in parts and parts[-1] == "skills":
        plugin_idx = len(parts) - 1 - parts[::-1].index("plugins")
        if plugin_idx < len(parts) - 1:
            return "plugin"

    # Global install: ~/.gemini/config/skills, ~/.agents/skills, ~/.claude/skills
    home = Path.home().resolve()
    global_roots = {
        (home / ".gemini" / "config" / "skills").resolve(),
        (home / ".agents" / "skills").resolve(),
        (home / ".claude" / "skills").resolve(),
    }
    if resolved in global_roots:
        return "global"

    # Repo-local install: <repo>/.agents/skills or <repo>/.claude/skills
    if repo_root is not None:
        r = Path(repo_root).resolve()
        if resolved in {
            (r / ".agents" / "skills").resolve(),
            (r / ".claude" / "skills").resolve(),
        }:
            return "repo-local"
    if (
        len(parts) >= 2
        and parts[-1] == "skills"
        and parts[-2] in (".agents", ".claude")
    ):
        return "repo-local"

    return "dev"


def _probe_skills(root: Path) -> dict[str, Any]:
    def _find_valid_skill(name: str) -> Path | None:
        skill_dir = toolchain.find_skill_dir(name, repo_root=root)
        if skill_dir is not None and (skill_dir / "SKILL.md").is_file():
            return skill_dir
        return None

    hardware = {name: _find_valid_skill(name) is not None for name in HARDWARE_SKILLS}
    setup_present = _find_valid_skill(SETUP_SKILL) is not None
    kicad_happy: dict[str, bool] = {}
    kh_roots: list[str] = []
    seen_kh_roots: set[str] = set()
    for name in KICAD_HAPPY_SKILLS:
        sdir = _find_valid_skill(name)
        kicad_happy[name] = sdir is not None
        if sdir is not None:
            parent_str = str(sdir.parent.resolve())
            if parent_str not in seen_kh_roots:
                seen_kh_roots.add(parent_str)
                kh_roots.append(parent_str)

    return {
        "hardware": hardware,
        "setup": setup_present,
        "kicad_happy": kicad_happy,
        "kicad_happy_roots": kh_roots,
        "missing_hardware": [k for k, v in hardware.items() if not v],
        "missing_kicad_happy": [k for k, v in kicad_happy.items() if not v],
    }


def _parse_hardware_md(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {
            "exists": False,
            "path": "docs/agents/hardware.md",
            "profile": None,
            "fab_preset": None,
            "scripts_dir": None,
            "has_project_notes": False,
        }
    text = path.read_text(encoding="utf-8")
    m_profile = re.search(r"\*\*Domain profile:\*\*\s*`([^`]+)`", text)
    m_preset = re.search(r"\*\*Default Fab Preset:\*\*\s*`([^`]+)`", text)
    m_scripts = re.search(r"\*\*Design script directory:\*\*\s*`([^`]+)`", text)
    has_notes = extract_project_notes(text) is not None
    return {
        "exists": True,
        "path": "docs/agents/hardware.md",
        "profile": m_profile.group(1).strip() if m_profile else None,
        "fab_preset": m_preset.group(1).strip() if m_preset else None,
        "scripts_dir": m_scripts.group(1).strip() if m_scripts else None,
        "has_project_notes": has_notes,
    }


def _contains_hook_marker(obj: Any, marker: str) -> bool:
    if isinstance(obj, str):
        return marker in obj
    if isinstance(obj, list):
        return any(_contains_hook_marker(item, marker) for item in obj)
    if isinstance(obj, dict):
        return any(_contains_hook_marker(val, marker) for val in obj.values())
    return False


def _probe_hooks_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {
            "exists": False,
            "path": ".agents/hooks.json",
            "valid_json": False,
            "block_pcb_text_patch_enabled": False,
            "visual_qa_gate_enabled": False,
            "both_enabled": False,
            "unrelated_hook_keys": [],
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        valid = isinstance(data, dict)
    except (OSError, json.JSONDecodeError):
        data = {}
        valid = False

    block_on = (
        _contains_hook_marker(data, "block_pcb_text_patch.py") if valid else False
    )
    qa_on = _contains_hook_marker(data, "visual_qa_gate.py") if valid else False
    unrelated = []
    if valid:
        for key, val in data.items():
            if not any(_contains_hook_marker(val, m) for m in HOOK_SCRIPT_MARKERS):
                unrelated.append(key)

    return {
        "exists": True,
        "path": ".agents/hooks.json",
        "valid_json": valid,
        "block_pcb_text_patch_enabled": block_on,
        "visual_qa_gate_enabled": qa_on,
        "both_enabled": block_on and qa_on,
        "unrelated_hook_keys": sorted(unrelated),
    }


def _existing_gitignore_entries(text: str) -> set[str]:
    entries: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            entries.add(stripped)
    return entries


def _probe_gitignore(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {
            "exists": False,
            "path": ".gitignore",
            "missing_patterns": list(RECOMMENDED_GITIGNORE_PATTERNS),
        }
    text = path.read_text(encoding="utf-8")
    present = _existing_gitignore_entries(text)
    missing = [pat for pat in RECOMMENDED_GITIGNORE_PATTERNS if pat not in present]
    return {
        "exists": True,
        "path": ".gitignore",
        "missing_patterns": missing,
    }


def probe_environment(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Run a read-only probe of the repository and local KiCad hardware toolchain."""
    if repo_root is not None:
        root = Path(repo_root).resolve()
    else:
        try:
            root = toolchain.find_repo_root()
        except FileNotFoundError:
            root = Path.cwd().resolve()

    design_raw = _scan_design_files(root)
    script_dirs = design_raw.pop("_script_dirs")
    skills = _probe_skills(root)
    tc_info, warnings, advisories = _probe_toolchain()

    agents_md_path = root / "AGENTS.md"
    agents_text = (
        agents_md_path.read_text(encoding="utf-8") if agents_md_path.is_file() else ""
    )
    agents_info = {
        "exists": agents_md_path.is_file(),
        "path": "AGENTS.md",
        "has_agent_skills_section": bool(
            re.search(r"^##\s+Agent skills\s*$", agents_text, flags=re.MULTILINE)
        ),
        "has_hardware_skills_section": bool(
            re.search(r"^##\s+Hardware skills\s*$", agents_text, flags=re.MULTILINE)
        ),
    }

    hardware_md_info = _parse_hardware_md(root / "docs" / "agents" / "hardware.md")
    hooks_info = _probe_hooks_json(root / ".agents" / "hooks.json")
    gitignore_info = _probe_gitignore(root / ".gitignore")
    kh_json_exists = (root / ".kicad-happy.json").is_file()
    glossary_exists = (root / "GLOSSARY.md").is_file()

    # Pre-filled defaults for interactive setup (existing config wins on re-run)
    default_profile = hardware_md_info["profile"] or "general-kicad"
    default_preset = hardware_md_info["fab_preset"] or "jlcpcb-2layer-std"
    if hardware_md_info["scripts_dir"]:
        default_scripts_dir = hardware_md_info["scripts_dir"]
    elif script_dirs:
        default_scripts_dir = script_dirs[0].rstrip("/") + "/"
    else:
        default_scripts_dir = "scripts/"
    default_hooks = hooks_info["both_enabled"] if hooks_info["exists"] else True

    install_mode = detect_install_mode(SKILL_DIR.parent, repo_root=root)
    kicad_hw_path = str(Path(toolchain.__file__).resolve().parent)

    return {
        "repo_root": str(root),
        "install_mode": install_mode,
        "kicad_hw": kicad_hw_path,
        "kicad_happy_roots": list(skills["kicad_happy_roots"]),
        "design_files": design_raw,
        "skills": skills,
        "toolchain": tc_info,
        "warnings": warnings,
        "advisories": advisories,
        "config": {
            "agents_md": agents_info,
            "hardware_md": hardware_md_info,
            "hooks_json": hooks_info,
            "gitignore": gitignore_info,
            "kicad_happy_json": {"exists": kh_json_exists, "path": ".kicad-happy.json"},
            "glossary_md": {"exists": glossary_exists, "path": "GLOSSARY.md"},
            "script_dirs": script_dirs,
            "suggested_defaults": {
                "profile": default_profile,
                "fab_preset": default_preset,
                "scripts_dir": default_scripts_dir,
                "enable_hooks": default_hooks,
                "seed_gitignore": bool(gitignore_info["missing_patterns"]),
                "offer_eurorack_emc_seed": (
                    default_profile == "eurorack"
                    and skills["kicad_happy"].get("emc", False)
                    and not kh_json_exists
                ),
            },
        },
    }


# ---------------------------------------------------------------------------
# Idempotent, non-destructive merge helpers
# ---------------------------------------------------------------------------


def _normalize_preset(fab_preset: str) -> str:
    try:
        return fab_presets.resolve_preset_id(fab_preset)
    except KeyError:
        return fab_preset.strip()


def format_agents_hardware_section(
    profile: str, fab_preset: str, scripts_dir: str
) -> str:
    """Format the compact ``## Hardware skills`` pointer section for root ``AGENTS.md``."""
    preset_id = _normalize_preset(fab_preset)
    label = "Eurorack" if profile.strip().lower() == "eurorack" else "General"
    return (
        "## Hardware skills\n\n"
        f"{label} KiCad repo (`Fab Preset`: `{preset_id}`, design scripts in `{scripts_dir}`). "
        "Read `docs/agents/hardware.md` before authoring or modifying schematics, PCBs, "
        "analog simulations, visual QA renders, or fab release packs.\n"
    )


def merge_agents_md(existing_text: str | None, hardware_section: str) -> str:
    """Insert or replace ONLY ``## Hardware skills`` in ``AGENTS.md``, preserving all other content."""
    section_clean = hardware_section.strip() + "\n"
    if not existing_text or not existing_text.strip():
        return section_clean

    pattern = re.compile(r"(?ms)^## Hardware skills[ \t]*\r?\n.*?(?=^## |\Z)")
    if pattern.search(existing_text):
        updated = pattern.sub(lambda _m: section_clean + "\n", existing_text, count=1)
        # Avoid trailing double blank lines at EOF
        return updated.rstrip("\n") + "\n"

    return existing_text.rstrip("\n") + "\n\n" + section_clean


def extract_project_notes(existing_text: str | None) -> str | None:
    """Extract an existing ``## Project notes`` section verbatim, or ``None`` if absent."""
    if not existing_text:
        return None
    m = re.search(
        r"(?ms)^## Project notes[ \t]*\r?\n.*?(?=^## |\Z)",
        existing_text,
    )
    if not m:
        return None
    return m.group(0).strip()


def render_hardware_md(
    profile: str,
    fab_preset: str,
    scripts_dir: str,
    existing_text: str | None = None,
    kicad_python_hint: str | None = None,
) -> str:
    """Render ``docs/agents/hardware.md`` from ``templates/hardware.md``, preserving ``## Project notes``."""
    prof = profile.strip().lower()
    if prof not in ("eurorack", "general-kicad"):
        raise ValueError(
            f"Unsupported profile {profile!r}; expected 'eurorack' or 'general-kicad'"
        )

    preset_id = _normalize_preset(fab_preset)
    template = (TEMPLATES_DIR / "hardware.md").read_text(encoding="utf-8")

    eurorack_row = (
        "\n| Eurorack mechanical, front panel, Doepfer power, `<20 kHz` EMC | `eurorack-module` |"
        if prof == "eurorack"
        else ""
    )
    kicad_py_line = (
        f"\n- **`KICAD_PYTHON` override:** `{kicad_python_hint}`"
        if kicad_python_hint
        else ""
    )

    notes = extract_project_notes(existing_text)
    notes_block = f"\n{notes}\n" if notes else ""

    rendered = (
        template.replace("{{PROFILE}}", prof)
        .replace("{{FAB_PRESET}}", preset_id)
        .replace("{{SCRIPTS_DIR}}", scripts_dir)
        .replace("{{EURORACK_ROW}}", eurorack_row)
        .replace("{{KICAD_PYTHON_LINE}}", kicad_py_line)
        .replace("{{PROJECT_NOTES_BLOCK}}", notes_block)
    )
    return rendered.rstrip("\n") + "\n"


def merge_hooks_json(
    existing_data: dict[str, Any] | None, *, enable: bool = True
) -> dict[str, Any]:
    """Merge, update, or remove ONLY the two hardware hook entries in ``.agents/hooks.json``."""
    template_hooks: dict[str, Any] = json.loads(
        (TEMPLATES_DIR / "hooks.json").read_text(encoding="utf-8")
    )
    result: dict[str, Any] = (
        copy.deepcopy(existing_data) if isinstance(existing_data, dict) else {}
    )

    # Remove any top-level entries that match our two hook scripts
    keys_to_remove = [
        k
        for k, v in result.items()
        if any(_contains_hook_marker(v, marker) for marker in HOOK_SCRIPT_MARKERS)
    ]
    for key in keys_to_remove:
        result.pop(key, None)

    if enable:
        for key, val in template_hooks.items():
            result[key] = copy.deepcopy(val)

    return result


def merge_gitignore(
    existing_text: str | None,
    patterns: Sequence[str] | None = None,
) -> str:
    """Idempotently append missing KiCad/hardware ignore patterns to ``.gitignore``.

    Preserves all existing user lines and comments verbatim, appending only
    missing patterns under ``# KiCad / hardware build artifacts``.
    """
    target_patterns = (
        list(RECOMMENDED_GITIGNORE_PATTERNS)
        if patterns is None
        else [p.strip() for p in patterns if p and p.strip()]
    )
    if not existing_text or not existing_text.strip():
        if not target_patterns:
            return ""
        # Deduplicate while preserving order
        seen: set[str] = set()
        unique = [p for p in target_patterns if not (p in seen or seen.add(p))]
        return GITIGNORE_HEADER + "\n" + "\n".join(unique) + "\n"

    present = _existing_gitignore_entries(existing_text)
    seen = set(present)
    missing: list[str] = []
    for pat in target_patterns:
        if pat not in seen:
            seen.add(pat)
            missing.append(pat)

    if not missing:
        return existing_text

    base = existing_text.rstrip("\n")
    return base + "\n\n" + GITIGNORE_HEADER + "\n" + "\n".join(missing) + "\n"


def merge_kicad_happy_emc_json(existing_data: dict[str, Any] | None) -> dict[str, Any]:
    """Idempotently merge the Eurorack pure-analog 2L EMC suppressions into ``.kicad-happy.json``."""
    tpl_path = (
        SKILL_DIR.parent
        / "eurorack-module"
        / "references"
        / "eurorack-analog-2l.kicad-happy.json"
    )
    tpl: dict[str, Any] = json.loads(tpl_path.read_text(encoding="utf-8"))
    if not isinstance(existing_data, dict):
        return tpl

    result = copy.deepcopy(existing_data)
    result.setdefault("version", tpl.get("version", 1))
    if "preferred_suppliers" not in result and "preferred_suppliers" in tpl:
        result["preferred_suppliers"] = copy.deepcopy(tpl["preferred_suppliers"])

    # Merge analysis.power_rails.voltage_overrides without clobbering existing entries
    tpl_vo = tpl.get("analysis", {}).get("power_rails", {}).get("voltage_overrides", {})
    if tpl_vo:
        analysis = result.setdefault("analysis", {})
        if isinstance(analysis, dict):
            pr = analysis.setdefault("power_rails", {})
            if isinstance(pr, dict):
                vo = pr.setdefault("voltage_overrides", {})
                if isinstance(vo, dict):
                    for k, v in tpl_vo.items():
                        vo.setdefault(k, v)

    # Merge suppressions by rule_id
    existing_sups = result.get("suppressions")
    if not isinstance(existing_sups, list):
        existing_sups = []
        result["suppressions"] = existing_sups
    seen_ids = {
        str(item.get("rule_id", "")) for item in existing_sups if isinstance(item, dict)
    }
    for sup in tpl.get("suppressions", []):
        if isinstance(sup, dict) and str(sup.get("rule_id", "")) not in seen_ids:
            existing_sups.append(copy.deepcopy(sup))
            seen_ids.add(str(sup.get("rule_id", "")))
    return result


def _resolve_repo_root(repo_root: Path | str | None) -> Path:
    if repo_root is not None:
        return Path(repo_root).resolve()
    try:
        return toolchain.find_repo_root()
    except FileNotFoundError:
        return Path.cwd().resolve()


def build_setup_plan(
    repo_root: Path | str | None = None,
    *,
    profile: str = "eurorack",
    fab_preset: str = "jlcpcb-2layer-std",
    scripts_dir: str = "scripts/",
    enable_hooks: bool = True,
    include_gitignore: bool = True,
    seed_emc: bool = False,
    kicad_python_hint: str | None = None,
) -> tuple[Path, list[dict[str, Any]]]:
    """Compute candidate setup file contents and unified diffs without writing any files."""
    root = _resolve_repo_root(repo_root)
    eff_kpy = kicad_python_hint
    if eff_kpy is None:
        tc_info, _, _ = _probe_toolchain()
        kpy_info = tc_info.get("kicad_python", {})
        if kpy_info.get("available") and kpy_info.get("path"):
            eff_kpy = str(kpy_info["path"])

    targets: list[tuple[str, str]] = []

    # 1. AGENTS.md
    agents_path = root / "AGENTS.md"
    agents_old = (
        agents_path.read_text(encoding="utf-8") if agents_path.is_file() else None
    )
    agents_new = merge_agents_md(
        agents_old, format_agents_hardware_section(profile, fab_preset, scripts_dir)
    )
    targets.append(("AGENTS.md", agents_new))

    # 2. docs/agents/hardware.md
    hw_path = root / "docs" / "agents" / "hardware.md"
    hw_old = hw_path.read_text(encoding="utf-8") if hw_path.is_file() else None
    hw_new = render_hardware_md(
        profile,
        fab_preset,
        scripts_dir,
        existing_text=hw_old,
        kicad_python_hint=eff_kpy,
    )
    targets.append(("docs/agents/hardware.md", hw_new))

    # 3. .agents/hooks.json (plus materialized .agents/hooks/*.py when enabled)
    hooks_path = root / ".agents" / "hooks.json"
    hooks_old_data: dict[str, Any] | None = None
    if hooks_path.is_file():
        try:
            parsed = json.loads(hooks_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                hooks_old_data = parsed
        except (OSError, json.JSONDecodeError):
            hooks_old_data = None
    hooks_new_data = merge_hooks_json(hooks_old_data, enable=enable_hooks)
    hooks_new = json.dumps(hooks_new_data, indent=2) + "\n"
    targets.append((".agents/hooks.json", hooks_new))
    if enable_hooks:
        for script_name in HOOK_SCRIPT_MARKERS:
            src = HOOK_TEMPLATES_DIR / script_name
            if src.is_file():
                targets.append(
                    (f".agents/hooks/{script_name}", src.read_text(encoding="utf-8"))
                )

    # 4. .gitignore (unless --no-gitignore)
    if include_gitignore:
        gi_path = root / ".gitignore"
        gi_old = gi_path.read_text(encoding="utf-8") if gi_path.is_file() else None
        gi_new = merge_gitignore(gi_old)
        targets.append((".gitignore", gi_new))

    # 5. Optional .kicad-happy.json EMC seed (--seed-emc)
    if seed_emc:
        kh_path = root / ".kicad-happy.json"
        kh_old_data: dict[str, Any] | None = None
        if kh_path.is_file():
            try:
                parsed = json.loads(kh_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    kh_old_data = parsed
            except (OSError, json.JSONDecodeError):
                kh_old_data = None
        kh_new = json.dumps(merge_kicad_happy_emc_json(kh_old_data), indent=2) + "\n"
        targets.append((".kicad-happy.json", kh_new))

    plan: list[dict[str, Any]] = []
    for rel_path, new_text in targets:
        abs_path = root / rel_path
        existed = abs_path.is_file()
        old_text = abs_path.read_text(encoding="utf-8") if existed else ""
        if existed and old_text == new_text:
            action = "unchanged"
            diff_text = ""
        else:
            action = "updated" if existed else "written"
            diff_lines = list(
                difflib.unified_diff(
                    old_text.splitlines(keepends=True),
                    new_text.splitlines(keepends=True),
                    fromfile=f"a/{rel_path}" if existed else "/dev/null",
                    tofile=f"b/{rel_path}",
                )
            )
            diff_text = "".join(diff_lines)
        plan.append(
            {
                "path": rel_path,
                "abs_path": abs_path,
                "action": action,
                "diff": diff_text,
                "new_text": new_text,
            }
        )
    return root, plan


def preview_setup(
    repo_root: Path | str | None = None,
    *,
    profile: str = "eurorack",
    fab_preset: str = "jlcpcb-2layer-std",
    scripts_dir: str = "scripts/",
    enable_hooks: bool = True,
    include_gitignore: bool = True,
    seed_emc: bool = False,
    kicad_python_hint: str | None = None,
) -> dict[str, Any]:
    """Preview setup changes as unified diffs without writing any files."""
    root, plan = build_setup_plan(
        repo_root,
        profile=profile,
        fab_preset=fab_preset,
        scripts_dir=scripts_dir,
        enable_hooks=enable_hooks,
        include_gitignore=include_gitignore,
        seed_emc=seed_emc,
        kicad_python_hint=kicad_python_hint,
    )
    return {
        "mode": "preview",
        "repo_root": str(root),
        "files": [
            {"path": item["path"], "action": item["action"], "diff": item["diff"]}
            for item in plan
        ],
        "changed_count": sum(1 for item in plan if item["action"] != "unchanged"),
    }


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def apply_setup(
    repo_root: Path | str | None = None,
    *,
    profile: str = "eurorack",
    fab_preset: str = "jlcpcb-2layer-std",
    scripts_dir: str = "scripts/",
    enable_hooks: bool = True,
    include_gitignore: bool = True,
    seed_emc: bool = False,
    kicad_python_hint: str | None = None,
) -> dict[str, Any]:
    """Apply idempotent setup merges atomically and return written/updated/unchanged paths."""
    root, plan = build_setup_plan(
        repo_root,
        profile=profile,
        fab_preset=fab_preset,
        scripts_dir=scripts_dir,
        enable_hooks=enable_hooks,
        include_gitignore=include_gitignore,
        seed_emc=seed_emc,
        kicad_python_hint=kicad_python_hint,
    )
    written: list[str] = []
    updated: list[str] = []
    unchanged: list[str] = []
    for item in plan:
        action = item["action"]
        if action == "unchanged":
            unchanged.append(item["path"])
        else:
            _atomic_write_text(item["abs_path"], item["new_text"])
            if action == "written":
                written.append(item["path"])
            else:
                updated.append(item["path"])
    return {
        "mode": "apply",
        "repo_root": str(root),
        "written": written,
        "updated": updated,
        "unchanged": unchanged,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Environment probe and idempotent setup CLI for setup-hardware-skills."
    )
    parser.add_argument(
        "--repo-root",
        "--root",
        dest="repo_root",
        default=None,
        help="Repository root directory to inspect or configure (defaults to auto-detected repo root).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--preview-setup",
        action="store_true",
        help="Read-only preview of setup merges as unified diffs (writes zero files).",
    )
    mode_group.add_argument(
        "--apply-setup",
        "--apply",
        dest="apply_setup",
        action="store_true",
        help="Apply idempotent setup merges atomically to the workspace.",
    )
    parser.add_argument(
        "--profile",
        choices=("eurorack", "general-kicad"),
        default="eurorack",
        help="Hardware domain profile for --preview-setup / --apply-setup (default: eurorack).",
    )
    parser.add_argument(
        "--fab-preset",
        default="jlcpcb-2layer-std",
        help="Default Fab Preset ID (default: jlcpcb-2layer-std).",
    )
    parser.add_argument(
        "--scripts-dir",
        default="scripts/",
        help="Design script directory relative to repo root (default: scripts/).",
    )
    parser.add_argument(
        "--disable-hooks",
        action="store_true",
        help="Disable hardware workflow hooks in .agents/hooks.json.",
    )
    parser.add_argument(
        "--no-gitignore",
        action="store_true",
        help="Skip .gitignore merge.",
    )
    parser.add_argument(
        "--seed-emc",
        action="store_true",
        help="Write/merge .kicad-happy.json pure-analog EMC suppressions.",
    )
    parser.add_argument(
        "--kicad-python-hint",
        default=None,
        help="Optional KICAD_PYTHON path override (auto-detected from toolchain when omitted).",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output with 2-space indentation.",
    )
    args = parser.parse_args(argv)

    if args.preview_setup:
        result = preview_setup(
            args.repo_root,
            profile=args.profile,
            fab_preset=args.fab_preset,
            scripts_dir=args.scripts_dir,
            enable_hooks=not args.disable_hooks,
            include_gitignore=not args.no_gitignore,
            seed_emc=args.seed_emc,
            kicad_python_hint=args.kicad_python_hint,
        )
        if args.pretty:
            print(json.dumps(result, indent=2))
        else:
            diffs = [f["diff"] for f in result["files"] if f["diff"]]
            if diffs:
                print("\n".join(d.rstrip("\n") for d in diffs))
            else:
                print("No changes (all setup files already up to date).")
        return 0

    if args.apply_setup:
        result = apply_setup(
            args.repo_root,
            profile=args.profile,
            fab_preset=args.fab_preset,
            scripts_dir=args.scripts_dir,
            enable_hooks=not args.disable_hooks,
            include_gitignore=not args.no_gitignore,
            seed_emc=args.seed_emc,
            kicad_python_hint=args.kicad_python_hint,
        )
        if args.pretty:
            print(json.dumps(result, indent=2))
        else:
            print(
                f"Setup applied ({result['repo_root']}): "
                f"written={result['written']}, updated={result['updated']}, unchanged={result['unchanged']}"
            )
        return 0

    report = probe_environment(args.repo_root)
    indent = 2 if args.pretty else None
    print(json.dumps(report, indent=indent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
