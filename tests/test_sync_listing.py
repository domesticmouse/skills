"""Unit tests for skills/teach-code/scripts/sync_listing.py."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "teach-code" / "scripts" / "sync_listing.py"


class SyncListingTests(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_check_and_write_sync_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lessons = root / "lessons"
            app = root / "apps" / "0001-intro" / "src"
            lessons.mkdir(parents=True)
            app.mkdir(parents=True)

            source = app / "main.rs"
            source.write_text(
                'fn main() {\n    println!("hello");\n}\n', encoding="utf-8"
            )

            lesson = lessons / "0001-intro.md"
            lesson.write_text(
                "# Lesson 1\n\n"
                "### Complete `src/main.rs` Listing\n\n"
                "```rust\n"
                "fn main() {}\n"
                "```\n",
                encoding="utf-8",
            )

            # Check fails when out of sync
            res_mismatch = self._run("--root", str(root), "--check")
            self.assertEqual(res_mismatch.returncode, 1)
            self.assertIn("[MISMATCH]", res_mismatch.stderr)

            # Write updates the lesson listing
            res_write = self._run("--root", str(root), "--write")
            self.assertEqual(res_write.returncode, 0, res_write.stderr)
            self.assertIn("[UPDATED]", res_write.stdout)
            self.assertIn('println!("hello");', lesson.read_text(encoding="utf-8"))

            # Subsequent check passes
            res_ok = self._run("--root", str(root), "--check")
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            self.assertIn("[OK]", res_ok.stdout)

    def test_source_without_lesson_rejected(self) -> None:
        res = self._run("--source", "main.py")
        self.assertEqual(res.returncode, 2)


if __name__ == "__main__":
    unittest.main()
