from __future__ import annotations

import contextlib
import io
import json
import pathlib
import sys
import unittest
import urllib.error
from email.message import Message
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT_DIR = ROOT / "skills/rename-tab/scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import rename_tab

SAMPLE_ENV = {
    "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:43210",
    "ANTIGRAVITY_CSRF_TOKEN": "secret-csrf-token-value",
    "ANTIGRAVITY_CONVERSATION_ID": "conv-1234",
}


def _make_http_error(code: int, reason: str, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="http://127.0.0.1:43210/product.v1.ConversationService/UpdateConversation",
        code=code,
        msg=reason,
        hdrs=Message(),
        fp=io.BytesIO(body),
    )


class RenameTabTests(unittest.TestCase):
    def _run_main(
        self,
        argv: list[str],
        env: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        use_env = SAMPLE_ENV if env is None else env
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = rename_tab.main(argv, env=use_env)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_happy_path_request_and_output(self) -> None:
        captured: dict[str, object] = {}

        def fake_urlopen(request: object, timeout: float = 0.0) -> io.BytesIO:
            captured["request"] = request
            captured["timeout"] = timeout
            return io.BytesIO(
                json.dumps(
                    {
                        "id": "conv-1234",
                        "annotations": {"title": "Refactor Auth Middleware"},
                    }
                ).encode("utf-8")
            )

        with mock.patch.object(
            rename_tab.urllib.request, "urlopen", side_effect=fake_urlopen
        ):
            code, out, err = self._run_main(["Refactor", "Auth", "Middleware"])

        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(out.strip(), "Renamed conv-1234 -> Refactor Auth Middleware")
        self.assertEqual(captured["timeout"], rename_tab.DEFAULT_TIMEOUT_SECONDS)

        req = captured["request"]
        self.assertEqual(
            req.full_url,
            "http://127.0.0.1:43210/product.v1.ConversationService/UpdateConversation",
        )
        self.assertEqual(req.get_method(), "POST")
        headers = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(headers["connect-protocol-version"], "1")
        self.assertEqual(headers["x-antigravity-csrf-token"], "secret-csrf-token-value")
        self.assertEqual(
            json.loads(req.data.decode("utf-8")),
            {
                "conversationId": "conv-1234",
                "annotations": {"title": "Refactor Auth Middleware"},
            },
        )

    def test_special_characters_unicode_and_leading_dash(self) -> None:
        titles = [
            "Fix $PATH & 'Quotes'",
            "Unicode — Café Setup 🚀",
            "-Leading Dash Title",
        ]
        for title in titles:
            with self.subTest(title=title):

                def fake_urlopen(
                    request: object, timeout: float = 0.0, expected: str = title
                ) -> io.BytesIO:
                    payload = json.loads(request.data.decode("utf-8"))
                    self.assertEqual(payload["annotations"]["title"], expected)
                    return io.BytesIO(
                        json.dumps({"annotations": {"title": expected}}).encode("utf-8")
                    )

                with mock.patch.object(
                    rename_tab.urllib.request, "urlopen", side_effect=fake_urlopen
                ):
                    code, out, err = self._run_main(["--", title])

                self.assertEqual(code, 0)
                self.assertEqual(err, "")
                self.assertEqual(out.strip(), f"Renamed conv-1234 -> {title}")

    def test_help_flags_do_not_call_urlopen(self) -> None:
        for flag in ("-h", "--help"):
            with (
                self.subTest(flag=flag),
                mock.patch.object(rename_tab.urllib.request, "urlopen") as urlopen_mock,
            ):
                code, out, err = self._run_main([flag])
                self.assertEqual(code, 0)
                self.assertIn("Usage:", out)
                self.assertEqual(err, "")
                urlopen_mock.assert_not_called()

    def test_invalid_titles_return_exit_2_without_network(self) -> None:
        invalid_argvs = [
            [],
            ["--"],
            ["   "],
            ["\t"],
            ["Line one\nLine two"],
            ["Line one\rLine two"],
        ]
        for argv in invalid_argvs:
            with (
                self.subTest(argv=argv),
                mock.patch.object(rename_tab.urllib.request, "urlopen") as urlopen_mock,
            ):
                code, out, err = self._run_main(argv)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err.strip())
                urlopen_mock.assert_not_called()

    def test_missing_required_env_vars_return_exit_1(self) -> None:
        for missing_key in rename_tab.REQUIRED_ENV_VARS:
            env = dict(SAMPLE_ENV)
            env.pop(missing_key)
            with (
                self.subTest(missing=missing_key),
                mock.patch.object(rename_tab.urllib.request, "urlopen") as urlopen_mock,
            ):
                code, out, err = self._run_main(["Valid Title"], env=env)
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertIn(missing_key, err)
                urlopen_mock.assert_not_called()

    def test_http_403_plain_text_proxy_error_without_leaking_token(self) -> None:
        err_exc = _make_http_error(403, "Forbidden", b"Port 43210 not allowed for HTTP")
        with mock.patch.object(
            rename_tab.urllib.request, "urlopen", side_effect=err_exc
        ):
            code, out, err = self._run_main(["Valid Title"])

        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("HTTP 403", err)
        self.assertIn("Port 43210 not allowed for HTTP", err)
        self.assertNotIn("secret-csrf-token-value", err)

    def test_http_404_connect_json_error(self) -> None:
        err_exc = _make_http_error(
            404,
            "Not Found",
            json.dumps({"code": "not_found", "message": "missing"}).encode("utf-8"),
        )
        with mock.patch.object(
            rename_tab.urllib.request, "urlopen", side_effect=err_exc
        ):
            code, out, err = self._run_main(["Valid Title"])

        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("HTTP 404", err)
        self.assertIn("not_found", err)
        self.assertIn("missing", err)
        self.assertNotIn("secret-csrf-token-value", err)

    def test_url_error_surfaces_failed_to_connect(self) -> None:
        with mock.patch.object(
            rename_tab.urllib.request,
            "urlopen",
            side_effect=urllib.error.URLError("Connection refused"),
        ):
            code, out, err = self._run_main(["Valid Title"])

        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("failed to connect", err)
        self.assertNotIn("secret-csrf-token-value", err)

    def test_bad_json_and_title_mismatch_return_exit_1(self) -> None:
        bad_bodies = [
            b"not json",
            b"[]",
            b'{"annotations": null}',
            b'{"annotations": {"title": "Different Title"}}',
            b'{"code": "internal", "message": "boom"}',
        ]
        for body in bad_bodies:
            with (
                self.subTest(body=body),
                mock.patch.object(
                    rename_tab.urllib.request,
                    "urlopen",
                    return_value=io.BytesIO(body),
                ),
            ):
                code, out, err = self._run_main(["Valid Title"])
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertTrue(err.strip())
                self.assertNotIn("secret-csrf-token-value", err)


if __name__ == "__main__":
    unittest.main()
