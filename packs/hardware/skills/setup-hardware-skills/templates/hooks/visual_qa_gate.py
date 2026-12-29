from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import time

DESIGN_EXTS = (".kicad_sch", ".kicad_pcb")
INSPECT_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".pdf", ".svg")
SKIP_DIRS = {
    ".git",
    ".agents",
    ".scratch",
    ".history",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "fab",
    "_raw",
    "dist",
    "build",
}
MAX_SCAN_DEPTH = 5

PATH_ARG_KEYS = (
    "Path",
    "path",
    "TargetFile",
    "targetFile",
    "file_path",
    "filePath",
    "AbsolutePath",
    "absolutePath",
)
CMD_ARG_KEYS = ("CommandLine", "commandLine", "command", "cmd")

CONTINUE_REASON = (
    "Modified KiCad design files have not been rendered and visually inspected. "
    "Run kicad-visual-qa (or sch_check.py / pcb_check.py) and inspect the "
    "rendered output with read_file before finishing."
)

_NON_VISUAL_SCH_EXPORTS = {"netlist", "bom", "python-bom"}


def _parse_event(argv: list[str], payload: dict) -> str:
    for idx, tok in enumerate(argv):
        if tok == "--event" and idx + 1 < len(argv):
            return argv[idx + 1].strip().lower()
        if tok.startswith("--event="):
            return tok.split("=", 1)[1].strip().lower()
    hook_event = str(payload.get("hookEventName") or "").lower()
    if hook_event == "stop":
        return "stop"
    return "post-tool"


def _state_file_path(payload: dict) -> str:
    artifact_dir = payload.get("artifactDirectoryPath")
    if isinstance(artifact_dir, str) and artifact_dir.strip():
        return os.path.join(
            artifact_dir.strip(), "scratch", "visual_qa_gate_state.json"
        )
    conv_id = str(payload.get("conversationId") or "default")
    safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", conv_id)
    return os.path.join(tempfile.gettempdir(), f"visual_qa_gate_{safe_id}.json")


def _load_state(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data.setdefault("initialized", False)
            data.setdefault("baseline", {})
            data.setdefault("files", {})
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"initialized": False, "baseline": {}, "files": {}}


def _save_state(path: str, state: dict) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{time.time_ns()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2, sort_keys=True)
        os.replace(tmp_path, path)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _lock_file(state_path: str):
    parent = os.path.dirname(state_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    lock_path = f"{state_path}.lock"
    fh = open(lock_path, "a+", encoding="utf-8")  # noqa: SIM115
    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    return fh


def _unlock_file(fh) -> None:
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _file_fingerprint(path: str) -> dict | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {
        "mtimeNs": st.st_mtime_ns,
        "size": st.st_size,
        "sha256": _sha256_file(path),
    }


def _extract_tool_call(payload: dict) -> tuple[str, dict]:
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        name = str(tool_call.get("name") or "")
        args = tool_call.get("args")
        return name.lower(), args if isinstance(args, dict) else {}
    name = str(payload.get("toolName") or "")
    args = payload.get("args")
    return name.lower(), args if isinstance(args, dict) else {}


def _extract_first_str(args: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _resolve_path(raw_path: str, cwd: str) -> str:
    if os.path.isabs(raw_path):
        return os.path.realpath(raw_path)
    base = cwd if cwd else os.getcwd()
    return os.path.realpath(os.path.join(base, raw_path))


def _workspace_roots(payload: dict) -> list[str]:
    roots: list[str] = []
    ws = payload.get("workspacePaths")
    if isinstance(ws, list):
        for item in ws:
            if isinstance(item, str) and item.strip() and os.path.isdir(item):
                norm = os.path.realpath(item)
                if norm not in roots:
                    roots.append(norm)
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip() and os.path.isdir(cwd):
        norm = os.path.realpath(cwd)
        if norm not in roots:
            roots.append(norm)
    return roots


def _mark_dirty(state: dict, abs_path: str, now: float, fp: dict | None) -> None:
    files = state["files"]
    files[abs_path] = {
        "mtimeNs": fp["mtimeNs"] if fp else None,
        "sha256": fp["sha256"] if fp else None,
        "status": "dirty",
        "dirtyAt": now,
        "renderedAt": None,
        "inspectedAt": None,
    }
    if fp is not None:
        state["baseline"][abs_path] = fp


def _should_skip_dir(name: str) -> bool:
    return name in SKIP_DIRS or name.endswith("-backups")


def _scan_workspace(state: dict, payload: dict, now: float) -> None:
    roots = _workspace_roots(payload)
    baseline = state["baseline"]
    initialized = bool(state.get("initialized"))
    seen_paths: set[str] = set()

    for root in roots:
        root_depth = root.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root):
            depth = dirpath.rstrip(os.sep).count(os.sep) - root_depth
            if depth >= MAX_SCAN_DEPTH:
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if not _should_skip_dir(d)]

            for fname in filenames:
                low = fname.lower()
                if not low.endswith(DESIGN_EXTS):
                    continue
                fpath = os.path.realpath(os.path.join(dirpath, fname))
                try:
                    st = os.stat(fpath)
                except OSError:
                    continue
                seen_paths.add(fpath)

                prev = baseline.get(fpath)
                if not initialized:
                    baseline[fpath] = {
                        "mtimeNs": st.st_mtime_ns,
                        "size": st.st_size,
                        "sha256": _sha256_file(fpath),
                    }
                    continue

                if prev is None:
                    fp = {
                        "mtimeNs": st.st_mtime_ns,
                        "size": st.st_size,
                        "sha256": _sha256_file(fpath),
                    }
                    _mark_dirty(state, fpath, now, fp)
                elif (
                    prev.get("mtimeNs") != st.st_mtime_ns
                    or prev.get("size") != st.st_size
                ):
                    digest = _sha256_file(fpath)
                    fp = {
                        "mtimeNs": st.st_mtime_ns,
                        "size": st.st_size,
                        "sha256": digest,
                    }
                    if digest != prev.get("sha256"):
                        _mark_dirty(state, fpath, now, fp)
                    else:
                        baseline[fpath] = fp

    if roots:
        for tracked_path in list(baseline.keys()):
            if tracked_path not in seen_paths and not os.path.exists(tracked_path):
                baseline.pop(tracked_path, None)
        for tracked_path in list(state["files"].keys()):
            if tracked_path not in seen_paths and not os.path.exists(tracked_path):
                state["files"].pop(tracked_path, None)

    state["initialized"] = True


def _classify_render_command(cmd: str) -> tuple[set[str], set[str]]:
    """Return ``(all_matched_exts, nonzero_tolerant_exts)`` for a shell command."""
    matched: set[str] = set()
    nonzero_ok: set[str] = set()
    low = cmd.lower()

    # kicad-cli sch export <format> (excluding non-visual netlist/bom exports)
    sch_export = re.search(r"\bkicad-cli\s+sch\s+export(?:\s+([a-z0-9_-]+))?", low)
    if sch_export:
        fmt = sch_export.group(1) or ""
        if fmt not in _NON_VISUAL_SCH_EXPORTS:
            matched.add(".kicad_sch")

    # kicad-cli pcb render / kicad-cli pcb export svg|pdf
    if re.search(r"\bkicad-cli\s+pcb\s+render\b", low):
        matched.add(".kicad_pcb")
    if re.search(r"\bkicad-cli\s+pcb\s+export\s+(?:svg|pdf)\b", low):
        matched.add(".kicad_pcb")

    # Inner-loop check & panel scripts (still emit renders on non-zero lint/ERC/DRC exit)
    if re.search(r"\bsch_check\.py\b", low):
        matched.add(".kicad_sch")
        nonzero_ok.add(".kicad_sch")
    if re.search(r"\bpcb_check\.py\b", low):
        matched.add(".kicad_pcb")
        nonzero_ok.add(".kicad_pcb")
    if re.search(r"\bgen_panel\.py\b", low):
        matched.add(".kicad_pcb")
        nonzero_ok.add(".kicad_pcb")

    # visual_qa.py
    if re.search(r"\bvisual_qa\.py\b", low):
        has_sch = ".kicad_sch" in low or bool(
            re.search(r"\bvisual_qa\.py\s+sch\b", low)
        )
        has_pcb = ".kicad_pcb" in low or bool(
            re.search(r"\bvisual_qa\.py\s+pcb\b", low)
        )
        if has_sch:
            matched.add(".kicad_sch")
            nonzero_ok.add(".kicad_sch")
        if has_pcb:
            matched.add(".kicad_pcb")
            nonzero_ok.add(".kicad_pcb")
        if not has_sch and not has_pcb:
            matched.update(DESIGN_EXTS)
            nonzero_ok.update(DESIGN_EXTS)

    return matched, nonzero_ok


def _load_sibling_manifest(abs_artifact: str) -> dict | None:
    manifest_path = os.path.join(os.path.dirname(abs_artifact), "manifest.json")
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _manifest_entry_for_artifact(
    manifest: dict | None, abs_artifact: str
) -> dict | None:
    if not manifest:
        return None
    images = manifest.get("images")
    if not isinstance(images, list):
        return None
    art_norm = os.path.realpath(abs_artifact)
    art_base = os.path.basename(art_norm).lower()
    for img in images:
        if not isinstance(img, dict):
            continue
        img_path = img.get("path")
        if isinstance(img_path, str):
            norm_img = os.path.realpath(img_path)
            if norm_img == art_norm or os.path.basename(norm_img).lower() == art_base:
                return img
        img_name = img.get("name")
        if isinstance(img_name, str) and f"{img_name.lower()}.png" == art_base:
            return img
    return None


def _is_valid_inspection_artifact(
    ext: str, abs_artifact: str, manifest: dict | None
) -> bool:
    name_low = os.path.basename(abs_artifact).lower()
    art_ext = os.path.splitext(name_low)[1]

    if ext == ".kicad_sch":
        if art_ext != ".png":
            return False
        if name_low in ("full_sheet.png", "full.png"):
            return False
        if name_low.startswith(("2d_", "3d_", "zoom_")):
            return False
        if manifest:
            if str(manifest.get("mode") or "").lower() == "pcb":
                return False
            img = _manifest_entry_for_artifact(manifest, abs_artifact)
            if img is not None and str(img.get("kind") or "").lower() == "full_sheet":
                return False
        return True

    if ext == ".kicad_pcb":
        if art_ext not in INSPECT_EXTS:
            return False
        if manifest and str(manifest.get("mode") or "").lower() == "sch":
            return False
        return not name_low.startswith(
            ("stage_", "dense_", "tile_", "ref_", "region_", "full_sheet")
        )

    return False


def _format_stop_reason(blocking: list[tuple[str, str]]) -> str:
    items: list[str] = []
    for path, status in blocking:
        name = os.path.basename(path)
        low = name.lower()
        if low.endswith(".kicad_sch"):
            if status == "rendered":
                items.append(
                    f"{name} (rendered — inspect a zoomed crop PNG, not full_sheet.png or PDF)"
                )
            else:
                items.append(
                    f"{name} ({status} — run sch_check.py or visual_qa.py sch and inspect a zoomed crop PNG)"
                )
        else:
            if status == "rendered":
                items.append(
                    f"{name} (rendered — inspect a fresh render with read_file)"
                )
            else:
                items.append(f"{name} ({status})")
    return (
        "Modified KiCad design files require Visual QA before finishing: "
        + "; ".join(items)
        + "."
    )


def _handle_post_tool(payload: dict) -> dict:
    state_path = _state_file_path(payload)
    lock_fh = _lock_file(state_path)
    try:
        state = _load_state(state_path)
        now = time.time()

        # 1. Scan workspace to establish baseline or detect run_command modifications.
        _scan_workspace(state, payload, now)

        tool_name, args = _extract_tool_call(payload)
        cwd = str(payload.get("cwd") or "")
        has_error = bool(payload.get("error"))

        # 2. Direct edits to .kicad_sch / .kicad_pcb always mark the file dirty.
        if tool_name in ("write_file", "edit_file") and not has_error:
            raw_path = _extract_first_str(args, PATH_ARG_KEYS)
            if raw_path and raw_path.lower().endswith(DESIGN_EXTS):
                abs_path = _resolve_path(raw_path, cwd)
                _mark_dirty(state, abs_path, now, _file_fingerprint(abs_path))

        # 3. Render/check command transitions dirty -> rendered.
        elif tool_name == "run_command":
            cmd = _extract_first_str(args, CMD_ARG_KEYS)
            all_exts, nonzero_exts = _classify_render_command(cmd)
            render_exts = nonzero_exts if has_error else all_exts
            if render_exts:
                files = state["files"]
                cmd_low = cmd.lower()
                for ext in render_exts:
                    candidates = [
                        (p, entry)
                        for p, entry in files.items()
                        if p.lower().endswith(ext)
                        and entry.get("status") in ("dirty", "rendered")
                    ]
                    specific = [
                        (p, entry)
                        for p, entry in candidates
                        if os.path.basename(p).lower() in cmd_low
                    ]
                    targets = specific if specific else candidates
                    for _, entry in targets:
                        entry["status"] = "rendered"
                        entry["renderedAt"] = now

        # 4. Reading a visual artifact transitions matching dirty/rendered design files to inspected.
        elif tool_name in ("read_file", "view_file") and not has_error:
            raw_path = _extract_first_str(args, PATH_ARG_KEYS)
            if raw_path and raw_path.lower().endswith(INSPECT_EXTS):
                abs_artifact = _resolve_path(raw_path, cwd)
                try:
                    art_mtime: float | None = os.stat(abs_artifact).st_mtime
                except OSError:
                    art_mtime = None
                manifest = _load_sibling_manifest(abs_artifact)
                manifest_source = (
                    os.path.realpath(manifest["source"])
                    if manifest and isinstance(manifest.get("source"), str)
                    else ""
                )
                art_stem = os.path.splitext(os.path.basename(abs_artifact))[0].lower()
                art_dir = os.path.dirname(abs_artifact)
                art_parent = os.path.basename(art_dir).lower()

                files = state["files"]
                for ext in DESIGN_EXTS:
                    pending = [
                        (p, entry)
                        for p, entry in files.items()
                        if p.lower().endswith(ext)
                        and entry.get("status") in ("dirty", "rendered")
                    ]
                    if not pending:
                        continue
                    if not _is_valid_inspection_artifact(ext, abs_artifact, manifest):
                        continue

                    # Match by manifest source, stem/parent directory, or sole pending file of type.
                    targets: list[tuple[str, dict]] = []
                    if manifest_source:
                        targets = [
                            (p, entry)
                            for p, entry in pending
                            if p == manifest_source
                            or os.path.realpath(p) == os.path.realpath(manifest_source)
                        ]
                    if not targets:
                        for p, entry in pending:
                            design_stem = os.path.splitext(os.path.basename(p))[
                                0
                            ].lower()
                            if (
                                (design_stem and design_stem in art_stem)
                                or (design_stem and design_stem in art_parent)
                                or os.path.realpath(os.path.dirname(p)) == art_dir
                            ):
                                targets.append((p, entry))
                    if not targets and len(pending) == 1:
                        targets = pending

                    for _, entry in targets:
                        if art_mtime is not None:
                            dirty_at = (
                                float(entry["dirtyAt"])
                                if entry.get("dirtyAt") is not None
                                else 0.0
                            )
                            fresh = art_mtime >= (dirty_at - 1.0)
                        else:
                            fresh = (
                                entry.get("status") == "rendered"
                                and entry.get("renderedAt") is not None
                                and now >= float(entry["renderedAt"])
                            )
                        if fresh:
                            entry["status"] = "inspected"
                            entry["inspectedAt"] = now

        _save_state(state_path, state)
    finally:
        _unlock_file(lock_fh)
    return {}


def _handle_stop(payload: dict) -> dict:
    state_path = _state_file_path(payload)
    if not os.path.exists(state_path):
        return {}

    allow_immediate = bool(payload.get("continuationActive", False)) or str(
        payload.get("terminationReason") or ""
    ) in {"USER_CANCELED", "ERROR"}

    lock_fh = _lock_file(state_path)
    try:
        state = _load_state(state_path)
        files = state.get("files")
        if not isinstance(files, dict):
            files = {}
            state["files"] = files

        if allow_immediate:
            if files:
                state["files"] = {}
                _save_state(state_path, state)
            return {}

        if not files:
            return {}

        blocking: list[tuple[str, str]] = []
        for path, entry in sorted(files.items()):
            if isinstance(entry, dict) and entry.get("status") != "inspected":
                blocking.append((path, str(entry.get("status") or "dirty")))

        if blocking:
            return {"decision": "continue", "reason": _format_stop_reason(blocking)}

        # All pending files are inspected: clear pending queue while preserving baseline hashes.
        state["files"] = {}
        _save_state(state_path, state)
        return {}
    finally:
        _unlock_file(lock_fh)


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    event = _parse_event(sys.argv[1:], payload)
    if event == "stop":
        result = _handle_stop(payload)
    else:
        result = _handle_post_tool(payload)

    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
