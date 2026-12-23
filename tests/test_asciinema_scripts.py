"""Unit tests for packs/asciinema/asciinema/scripts/{sanitize,trim}-cast.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "packs" / "asciinema" / "asciinema" / "scripts"
SANITIZE_SCRIPT = SCRIPTS_DIR / "sanitize-cast.py"
TRIM_SCRIPT = SCRIPTS_DIR / "trim-cast.py"


class SanitizeCastTests(unittest.TestCase):
    def test_strips_stdin_osc_env_and_redacts_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "in.cast"
            dst = root / "out.cast"
            lines = [
                json.dumps(
                    {
                        "version": 3,
                        "term": {"cols": 80, "rows": 24},
                        "env": {
                            "TERM": "xterm-256color",
                            "SHELL": "/bin/zsh",
                            "AWS_SECRET": "supersecret",
                        },
                    }
                ),
                json.dumps([0.1, "i", "secret_password\r"]),
                json.dumps(
                    [
                        0.2,
                        "o",
                        "\x1b]3008;user=alice;hostname=devbox\x07token=ghp_abc123\r\n",
                    ]
                ),
                json.dumps([1.0, "x", "0"]),
            ]
            src.write_text("\n".join(lines) + "\n", encoding="utf-8")

            res = subprocess.run(
                [
                    sys.executable,
                    str(SANITIZE_SCRIPT),
                    str(src),
                    str(dst),
                    "--redact",
                    "ghp_abc123=REDACTED",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            out_lines = dst.read_text(encoding="utf-8").splitlines()
            header = json.loads(out_lines[0])
            self.assertEqual(
                header["env"], {"TERM": "xterm-256color", "SHELL": "/bin/zsh"}
            )
            events = [json.loads(line) for line in out_lines[1:]]
            self.assertEqual([ev[1] for ev in events], ["o", "x"])
            self.assertEqual(events[0][2], "token=REDACTED\r\n")


class TrimCastTests(unittest.TestCase):
    def test_info_trim_and_to_v2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "demo.cast"
            dst = root / "trimmed.cast"
            lines = [
                json.dumps(
                    {
                        "version": 3,
                        "term": {"cols": 100, "rows": 30},
                        "idle_time_limit": 2.0,
                    }
                ),
                json.dumps([0.5, "o", "$ echo hi\r\n"]),
                json.dumps([0.5, "o", "hi\r\n"]),
                json.dumps([1.0, "o", "press ctrl+d again to exit\r\n"]),
                json.dumps([0.2, "x", "0"]),
            ]
            src.write_text("\n".join(lines) + "\n", encoding="utf-8")

            res_info = subprocess.run(
                [sys.executable, str(TRIM_SCRIPT), str(src), "--info"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_info.returncode, 0, res_info.stderr)
            self.assertIn("asciicast v3", res_info.stdout)

            res_trim = subprocess.run(
                [
                    sys.executable,
                    str(TRIM_SCRIPT),
                    str(src),
                    str(dst),
                    "--hold",
                    "2.5",
                    "--to-v2",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_trim.returncode, 0, res_trim.stderr)
            out_lines = dst.read_text(encoding="utf-8").splitlines()
            header = json.loads(out_lines[0])
            self.assertEqual(header["version"], 2)
            self.assertEqual(header["width"], 100)
            self.assertEqual(header["height"], 30)
            events = [json.loads(line) for line in out_lines[1:]]
            self.assertEqual(len(events), 3)
            self.assertEqual(events[-1], [3.5, "o", ""])


if __name__ == "__main__":
    unittest.main()
