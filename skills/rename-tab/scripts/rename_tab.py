#!/usr/bin/env python3
"""Rename the active Antigravity conversation tab via ConversationService."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping

DEFAULT_TIMEOUT_SECONDS = 15.0
UPDATE_ENDPOINT_PATH = "/product.v1.ConversationService/UpdateConversation"
REQUIRED_ENV_VARS = (
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_CSRF_TOKEN",
    "ANTIGRAVITY_CONVERSATION_ID",
)
USAGE = "Usage: rename_tab.py [--] <title>"


def parse_title(argv: list[str]) -> str:
    """Parse and validate a single-line, non-empty conversation title."""
    args = argv[1:] if argv and argv[0] == "--" else argv
    if not args:
        raise ValueError(USAGE)

    raw_title = " ".join(args)
    if "\n" in raw_title or "\r" in raw_title:
        raise ValueError("Error: title must be a single line")

    title = raw_title.strip()
    if not title:
        raise ValueError("Error: title must not be empty")

    return title


def _format_http_error(exc: urllib.error.HTTPError) -> str:
    """Format an HTTPError, extracting Connect code/message when available."""
    body = ""
    try:
        body = exc.read().decode("utf-8", errors="replace")
    except OSError:
        body = ""

    try:
        parsed = json.loads(body) if body else None
    except json.JSONDecodeError:
        parsed = None

    if isinstance(parsed, dict) and ("code" in parsed or "message" in parsed):
        code = parsed.get("code")
        message = parsed.get("message")
        header = (
            f"Error: HTTP {exc.code} ({code})" if code else f"Error: HTTP {exc.code}"
        )
        return f"{header}: {message}" if message else header

    detail = body.strip() or str(exc.reason)
    return f"Error: HTTP {exc.code}: {detail}"


def rename_conversation(
    title: str,
    *,
    address: str,
    csrf_token: str,
    conversation_id: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    """Call UpdateConversation and verify the returned annotations.title."""
    url = f"http://{address}{UPDATE_ENDPOINT_PATH}"
    payload = json.dumps(
        {
            "conversationId": conversation_id,
            "annotations": {"title": title},
        }
    ).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf_token,
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_format_http_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Error: failed to connect to {address}: {exc.reason}"
        ) from exc
    except (TimeoutError, OSError) as exc:
        raise RuntimeError(f"Error: request failed: {exc}") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Error: invalid JSON response: {exc}\n{raw}") from exc

    if not isinstance(data, dict):
        raise TypeError(f"Error: unexpected JSON response (expected object)\n{raw}")

    annotations = data.get("annotations")
    actual_title = annotations.get("title") if isinstance(annotations, dict) else None
    if actual_title is None and "code" in data:
        raise RuntimeError(
            f"Error: RPC error ({data.get('code')}): {data.get('message', '')}\n{raw}"
        )

    if actual_title != title:
        raise RuntimeError(
            f"Error: title mismatch (expected {title!r}, got {actual_title!r})\n{raw}"
        )

    return actual_title


def main(
    argv: list[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """CLI entrypoint for renaming the active Antigravity conversation tab."""
    args = sys.argv[1:] if argv is None else argv
    if args in (["-h"], ["--help"]):
        print(USAGE)
        return 0

    try:
        title = parse_title(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    environ = os.environ if env is None else env
    missing_or_values: dict[str, str] = {}
    for var_name in REQUIRED_ENV_VARS:
        value = environ.get(var_name, "").strip()
        if not value:
            print(f"Error: {var_name} is not set", file=sys.stderr)
            return 1
        missing_or_values[var_name] = value

    conversation_id = missing_or_values["ANTIGRAVITY_CONVERSATION_ID"]
    try:
        actual_title = rename_conversation(
            title,
            address=missing_or_values["ANTIGRAVITY_LS_ADDRESS"],
            csrf_token=missing_or_values["ANTIGRAVITY_CSRF_TOKEN"],
            conversation_id=conversation_id,
        )
    except (RuntimeError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"Renamed {conversation_id} -> {actual_title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
