---
name: rename-tab
description: >-
  Rename the current Antigravity conversation tab to a concise summary of the
  conversation. Use when the user invokes /rename-tab or asks to rename or
  title the current tab or conversation.
compatibility: >-
  Google Antigravity with ConversationService environment variables
  (ANTIGRAVITY_LS_ADDRESS, ANTIGRAVITY_CSRF_TOKEN, ANTIGRAVITY_CONVERSATION_ID)
  and Python 3.9+ (stdlib only)
---

# Rename Tab

Rename the active Antigravity conversation to a concise summary of what it covers.

## Steps

1. **Draft the title**: Summarize the conversation's main topic or outcome in 3–7 words (under 60 characters, title case, no surrounding quotes or trailing punctuation). If the user supplied an explicit title, use it verbatim instead. If the conversation has too little context yet to summarize, ask the user for a title rather than inventing a generic one.
2. **Update the conversation title**: Run the helper script [`scripts/rename_tab.py`](./scripts/rename_tab.py) from this skill's directory (for example `.agents/skills/rename-tab/scripts/rename_tab.py` in a workspace install):
   ```bash
   python3 <skill-dir>/scripts/rename_tab.py -- '<title>'
   ```
   Single-quote the title to avoid shell expansion of `$` or backticks in user-supplied titles (escaping any literal single quote as `'\''`). Run sandboxed first. If the sandbox blocks executing a globally installed script outside the workspace or blocks connecting to `localhost` (for example `failed to connect`, `HTTP 403`, or `Port ... not allowed for HTTP`), re-run the same command with `BypassSandbox: true`.
3. **Verify and report**: Confirm the command exits `0` and prints `Renamed <conversation-id> -> <title>`, then report the new title concisely.
