from __future__ import annotations

import json
import os
import re
import shlex
import sys

DENY_REASON = (
    "Direct text-patching of .kicad_pcb files is blocked to prevent "
    "geometry/UUID corruption. Use pcbnew via the kicad-pcb-layout skill "
    "(or edit and re-run your project's layout/routing generator script such "
    "as scripts/layout_pcb.py or scripts/route_pcb.py)."
)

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

_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_SEPARATORS = {";", "&&", "||", "|", "&", "\n"}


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


def _split_shell_commands(cmd: str) -> list[list[str]]:
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        chunks = re.split(r"&&|\|\||[;|\n]", cmd)
        return [c.split() for c in chunks if c.strip()]

    commands: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        if tok in _SEPARATORS:
            if current:
                commands.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        commands.append(current)
    return commands


def _is_in_place_pcb_patcher(tokens: list[str]) -> bool:
    idx = 0
    while idx < len(tokens) and (
        _ENV_ASSIGN_RE.match(tokens[idx]) or tokens[idx] in ("env", "command")
    ):
        idx += 1
    if idx >= len(tokens):
        return False

    exe = os.path.basename(tokens[idx]).lower()
    rest = tokens[idx + 1 :]
    if not any(".kicad_pcb" in tok.lower() for tok in rest):
        return False

    if exe in ("sed", "gsed"):
        for tok in rest:
            if tok == "--":
                break
            if tok == "--in-place" or tok.startswith("--in-place="):
                return True
            if tok.startswith("-") and not tok.startswith("--"):
                # Match -i, -i'', -i.bak, -Ei, -ri, etc.
                flags = tok[1:]
                if flags.startswith("i") or re.match(r"^[A-Za-z]*i", flags):
                    return True
        return False

    if exe in ("perl", "ruby"):
        skip_next = False
        for tok in rest:
            if skip_next:
                skip_next = False
                continue
            if tok == "--":
                break
            if not tok.startswith("-") or tok == "-":
                break
            if tok.startswith("--"):
                continue
            flags = tok[1:]
            # Stop checking flags after 'e' or 'E' (inline script follows).
            before_script = re.split(r"[eE]", flags, maxsplit=1)[0]
            if "i" in before_script:
                return True
            if flags.endswith(("e", "E")):
                skip_next = True
        return False

    if exe in ("awk", "gawk"):
        for i, tok in enumerate(rest):
            if tok == "--":
                break
            if tok == "-iinplace":
                return True
            if tok == "-i" and i + 1 < len(rest) and rest[i + 1] == "inplace":
                return True
        return False

    return False


def evaluate(payload: dict) -> dict:
    tool_name, args = _extract_tool_call(payload)

    if tool_name in ("edit_file", "write_file"):
        target = _extract_first_str(args, PATH_ARG_KEYS)
        if target.lower().endswith(".kicad_pcb"):
            return {"decision": "deny", "reason": DENY_REASON}
        return {}

    if tool_name == "run_command":
        cmd = _extract_first_str(args, CMD_ARG_KEYS)
        if ".kicad_pcb" not in cmd.lower():
            return {}
        for subcmd in _split_shell_commands(cmd):
            if _is_in_place_pcb_patcher(subcmd):
                return {"decision": "deny", "reason": DENY_REASON}
        return {}

    return {}


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    result = evaluate(payload)
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
