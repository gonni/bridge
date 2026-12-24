# Architecture

**English** · [한국어](architecture.ko.md)

```
browser ── https ── reverse proxy ── 127.0.0.1:8198  Bridge server (server/app.py, ThreadingHTTPServer)
                                        │
                                        ├─ REST + server-sent events (state, streaming output, permission requests)
                                        ├─ WebSocket (web terminal, pty)
                                        │
                 per session            │
     ┌──────────────────────────────────┴──────────┐
     │ tmux -L bridge  ·  session b-<id>           │
     │   holder.py ── claude -p (stream-json) ─────┼──→ Anthropic  or  local gateway → vLLM
     │      ⇅ files in ~/bridge-data/runs/<id>.<t>/│
     └─────────────────────────────────────────────┘
                                        │
                                        ├─ ~/.claude/projects/*.jsonl   transcripts (read only by Bridge)
                                        ├─ GPU box: queue API + status API
                                        └─ local model: /v1/chat/completions (task map, summaries), /metrics (usage)
```

## Design choices

**Claude Code is the engine, Bridge is the cockpit.** A session is `claude -p --input-format stream-json
--output-format stream-json --permission-prompt-tool stdio`. Bridge sends user messages as JSON lines and renders what
comes back: text deltas, tool calls, results, permission requests. It does not reimplement the agent, so new CLI
capabilities — models, effort levels, slash commands, MCP servers, skills — arrive on their own. The model list and
each model's supported effort levels are taken from the CLI's `initialize` response.

**Transcripts are not copied.** History is read from Claude Code's own `~/.claude/projects/<folder>/<session>.jsonl`.
A conversation started in Bridge can be continued in the terminal (`claude --resume`) or the desktop app and vice
versa, and "resume" can list every conversation in a folder, wherever it began. Token usage, the links tab, summaries
and the task map all read the same files incrementally (they remember byte offsets).

**The local model is a backend, not a second code path.** A local session is the same CLI with
`ANTHROPIC_BASE_URL`, the auth token and every model alias pointed at your gateway. Everything else — tools,
permissions, resume — behaves identically. With several local models, each session picks one.

**Codex is attached through one adapter.** `server/codexshim.py` runs `codex exec --json` per turn and re-emits its
events in Claude Code's stream-json shape, so the server and the UI handle it on the same path without knowing what is
running. The engine, model and effort lists are built in one place, `server/engines.py`.

**Standard library only.** `http.server`, `threading`, `pty`, `subprocess`, `json`. The web UI is hand-written ES
modules. Nothing to build, nothing to `pip install`; deployment is `rsync`.

## Sessions that survive the server

The CLI process is not a child of the server. Each one is started by `server/holder.py` inside a tmux session on a
private socket (`tmux -L bridge`), and the two sides talk through files in a run folder:

| File | Writer | Content |
| --- | --- | --- |
| `spec.json` | server | arguments, working directory, environment |
| `in.jsonl` | server | lines for the CLI's stdin; `{"type": "bridge_close"}` closes it |
| `out.jsonl` | holder | the CLI's stdout, verbatim |
| `pid.json`, `rc` | holder | process ids; exit code once everything is flushed |
| `bridge.json` | server | how far the server has processed `out.jsonl` |

When the server stops — crash, `SIGKILL`, redeploy, launchd restart — the turn simply continues. On start-up the
server finds live run folders, silently replays `out.jsonl` from the beginning to rebuild in-memory state (running
turn, partial text, unanswered permission cards), then resumes normal processing after the recorded offset so nothing
is counted twice. A permission request raised while the server was down is still waiting when it returns.

Consequences:

- `./deploy_mac.sh restart` is safe at any time, including from a session that is editing Bridge itself. Inside a
  session or web terminal it only drops a `restart.request` file; the server restarts itself through launchd.
- The holder ignores `SIGHUP` and holds `caffeinate -i` while a turn runs, so the Mac does not sleep mid-turn even if
  the server is down.
- Not covered: reboot or logout (the next message resumes the conversation with `--resume`), and the web terminal and
  side chats, which are children of the server.
- Look inside with `tmux -L bridge ls` and `tmux -L bridge attach -t <name>`.

Quiet processes are stopped after the idle timeout (default 30 minutes); the conversation stays and the next message
starts a new process with `--resume`.

## Permission modes

Tool permission requests arrive on stdio as control messages and are shown as cards; the answer goes back the same way.
Modes map to the CLI's permission modes, plus one Bridge adds:

- **Review only** starts the CLI with `--permission-mode dontAsk`, `--disallowedTools Edit Write MultiEdit
  NotebookEdit` and an appended read-only instruction, and tags each message. Switching in or out restarts the idle
  process, because the deny list only applies at launch.
- **Safety-check auto-allow** (allow-all sessions only, setting `auto_allow_bypass`, on by default). Even with
  permissions bypassed, the CLI still asks about some commands as a safety check (`decision_reason_type: safetyCheck` —
  `rm` inside `bash -c '…'`, `rm` on `$(…)` or variable targets, writes to `.git`, and so on; allow rules cannot turn
  this off). Bridge (`runner._auto_allow`) answers every such tool permission request with "allow". Questions
  (AskUserQuestion) and plan approval still ask, and so does `rm` whose target is literally a root path — `/`, `~`,
  `$HOME`, `/Users[/name]`, `/Volumes/disk`, a system folder, or everything right under one (`/*`)
  (`saferm.catastrophic`). Each auto-allow is written to `logs/audit.log` and shown as a one-line note in the chat.
- **Safe-rm auto-allow** (only when the setting above is off, `auto_safe_rm`). Bridge answers a safety-check `rm` itself when `server/saferm.py` finds every `rm` target to be
  a literal path inside `/tmp` or the project folder — no variables, `$( )`, `~`, `..`, braces, top-level wildcards,
  `.git`, or symlinks leading outside; relative targets are refused when the command has an unknown `cd`, `source` or
  `eval`. Anything it cannot prove is asked as before, and the card shows why. Each auto-allow is written to
  `logs/audit.log` and shown as a one-line note in the chat. Turn it off in Settings.

## Scheduled messages — resume after the limit resets

A model inside a conversation can't wake itself up, so writing "continue when the limit resets" into a limited session
never restarted it. The Bridge server (`server/sched.py`) watches the clock instead. Schedules live in `schedule.json`
and survive a server restart.

- **When**: "when the limit resets" (Claude sessions only) or "at a set time". Create, edit, cancel or send now from
  "Scheduled message" in the session menu or the clock chip in the header. The full list is in the Claude limit
  popover in the bottom status bar.
- **Auto-resume** (setting `auto_resume`, on by default): when a Claude session's turn ends because of the limit —
  the CLI reported `rate_limit_event` `rejected` and the turn ended in error, or a limit error reply such as
  "You've hit your limit …" arrived — Bridge schedules "continue after the reset" for that session. It won't add one
  if a schedule is already waiting, and it stops after the resume hits the limit again 4 times in a row.
- **Detecting the reset**: expected time = the `resetsAt` reported when the limit hit → the `resetsAt` of the blocked
  window (5-hour or 7-day) → the 5-hour window. After that time + 45 s it sends one word to Haiku (`runner.probe_rate`)
  to see whether Claude really answers; if another session already got an "allowed" value after that time, it skips the
  check. If still blocked it waits for the new reset time; if the check fails it retries after 2, 5, 10, 15 minutes.
- **Sending**: the same path as the Send button (`app.deliver` — unarchive, @session references, review-only tag,
  deep/ultra). If the session is busy or waiting on a permission/question, it sends after that; sessions waking at
  once are spaced 3 s apart. Each send triggers an app push and an `sched` line in `logs/audit.log`.

## Side chat, deep and ultra

All three use the same trick: `claude -p --resume <session> --fork-session --no-session-persistence` with read-only
tools. The fork sees the whole conversation, shares its prompt cache, and leaves nothing behind.

- **Side chat** answers a question while the main turn keeps running.
- **Ultra** (local model) runs three forks with different stances first, then appends their drafts to your message so
  the main session can compare and act.
- **Deep** (local model) sends one automatic review message after the turn ends.

## Task map

`server/tasks.py` holds the board: nodes in a tree, edges between siblings, status aggregated from leaves, and an
operation log that makes every change undoable. All edits — UI, text pane, prompt bar, `tb`, automation — are batches
of the same operations (`add`, `update`, `log`, `link`, `edge`, `move`, `remove`).

`server/tasksync.py` runs the automation on a single worker thread so the local model, shared with coding sessions,
is never hit in parallel: placing new conversations, syncing after turns (debounced 45 s, rate-limited per node),
drafting graphs, and translating prompt-bar instructions. Model output is applied operation by operation on a copy
first; invalid operations are dropped rather than failing the batch.

## Today's progress

`server/digest.py`. The point is to read as little as possible.

- **Transcript index** (`digest/index.json`): per file, only where each human message starts and when, plus the time
  and end offset of the last message. Growing files are read from where we stopped, so "did it move in this range?"
  and "is there anything new since the last analysis?" are answered without a model.
- **Session state** (`digest/sessions/<id>.json`): the model's structured state (topic, goal, status, now, decisions,
  next, issues) and a read-up-to offset. A refresh sends "previous state + the conversation since then" only. Finished
  items come back as *newly* finished and are appended with a timestamp, so rephrasings don't pile up. A session seen
  for the first time gets the in-range conversation plus a short lead-in (recent earlier prompts, the tail of the last
  reply before the range, the flow summary if one exists). Widening the range past what was read re-reads that session.
- **Overview** (`digest/overall.json`): ranks the sessions from their states alone; skipped when its input hash is unchanged.
- Engine: `auto` tries the local model (checks `/v1/models` within 4 s) and falls back to Claude. Claude is called
  through the Messages API first, over stdlib HTTP (auth = the `BRIDGE_ANTHROPIC_KEY` key file, else
  `ant auth print-credentials --access-token`; structured-output JSON schema, cached system prompt,
  `fallbacks: "default"`). On failure the rest of the run goes to `claude -p --tools "" --setting-sources ""
  --no-session-persistence` (subscription, ~600 tokens of overhead) and the reason is recorded. Credit, auth and
  permission failures are remembered for 30 minutes; overload and network failures only affect the current run.
  Low credit arrives as a 400 `invalid_request_error`, not a 402. The refresh triggered by opening the page
  uses `qwen` only, so Claude is never billed behind your back. Up to four sessions are analysed in parallel.
- Live badges (open permission/question cards, working, stopped) are attached from the running sessions when served.


## Work persona

`server/persona.py`, data in `persona/{sessions/<id>.json, model.json}`. Inference is local-model only (no Claude
fallback) and runs in three stages.

- **Extraction (no model):** from the new part of each transcript: position, time, length and shape of every human
  message (question, quoting, attachment, list …), the time from the assistant going quiet to the next message,
  question cards (`AskUserQuestion`: options, which one was marked recommended, the pick, time to answer), interrupts
  and tool rejections. Assistant lines are not parsed in full — only timestamp and model are taken. Automatic notices
  (`<task-notification>` etc.) and conversations launched by programs (`sdk-*`, unless they are Bridge sessions) are
  left out; messages copied into a resumed session are attributed to the session that had them first (same time and
  length). Transcripts are deleted after about 30 days, so what is extracted is kept in the session record.
- **Per-session observation:** each human message is numbered and sent with the tail of the preceding reply and any
  question cards in between. The model returns an act per message, decisions (situation, pick, alternatives, stated
  reason, the general criterion), corrections (what the assistant did, what was wanted, kind, rule), standing rules,
  scores on eight trait axes (−2…+2, omitted without evidence), style notes and a session summary. A read-up-to index
  per session means only new messages are sent, with the earlier part as a summary.
- **Clustering:** observations not yet clustered are sent 70 at a time as "principles so far + new observations" and
  come back assigned to a principle (new principles and reworded statements included). Above 30 principles the
  overlapping ones are merged. Evidence counts, session counts and date ranges are computed by code, not by the model.
  Finally numbers, traits, principles, examples and weekly summaries produce the portrait, the decision flow and the
  automation candidates (skipped when the input hash is unchanged).
- The statistics shown (`stats`) are recomputed from the session records on every view. Analysis only runs from the
  "분석" button; six sessions are read in parallel.

## MCP servers

The source of truth is Claude Code's config (`~/.claude.json` user/local scope, `<project>/.mcp.json`); sessions start
without `--strict-mcp-config` and inherit it. `mcpman.py` reads the files directly but writes through
`claude mcp add-json <name> -` (config on stdin) and `claude mcp remove`, because running sessions write the same file.
The CLI refuses stdin input when it sees the in-session markers (`CLAUDE*`), so it is called with the cleaned login
environment. On edit, the page's keep marker (`__bridge_keep__`) restores the stored secret; a failed save puts the old
config back. Connection tests are made by the server itself: Streamable HTTP (JSON or SSE replies, `Mcp-Session-Id` and
`MCP-Protocol-Version` carried over) and stdio (non-JSON noise skipped, timeout, stderr tail in the error); `${VAR}` and
`${VAR:-default}` expand with the same environment sessions get. The time of the last change marks earlier Claude Code
processes as stale; applying stops idle ones and the rest after their turn (`relaunch`).

## List upkeep, conversation references, HTML preview

- **Automatic titles** (`server/tidy.py`): only sessions whose `title_by` is `auto` are retitled by the local model — once
  after the first turn, then when four more turns have accumulated and 15 minutes have passed. Renaming in the UI sets
  `user` and the title is left alone. If the model is down the pass backs off for 10 minutes.
- **Automatic archive**: a conversation neither opened (`seen`) nor updated for `auto_archive_days` just gets `archived`
  set. The transcript file is not moved (moving to another disk is a separate action in the session menu). Pinned,
  running, alive and unread sessions are skipped. Opening it from search or ⌘K, or sending a message, brings it back;
  opening it from the Archive view only reads it.
- **Conversation references** (`server/sessref.py`): `@세션(title · first 8 of id)` and `@세션전체(…)` markers in the prompt
  are expanded on send into a `<bridge-session-refs>` block appended to the text: the stored summary (or the first
  request plus a tail excerpt), or the full text up to 80,000 characters, plus the transcript path. The UI strips the
  block and shows a chip; summaries, titles and the progress digest skip it when they read transcripts.
- **HTML preview** (`server/preview.py`): the UI gets a key for a folder and opens `/p/<key>/<path>` in an iframe or a
  new tab. The key, not the login cookie, is the permission (unguessable, read-only for that folder, six hours, gone on
  restart), and responses carry `sandbox` without allow-same-origin so page scripts cannot reach Bridge's cookie or
  API. Dot files are never served.

## Remote work: dev-server relay, file links, app push, query summaries, 5-hour usage

- **Dev-server relay** (`server/relay.py`): `/api/relay-token?port=N` returns a key and `/l/<key>/<path>` is proxied to
  `127.0.0.1:N` (any method; bodies without a length are re-chunked; WebSocket upgrades are piped through). The key is the
  permission (unguessable, six hours, extended on use, memory only). Pages that request absolute paths (`/src/main.ts`)
  hit Bridge's own URL space, so relayed responses carry `Referrer-Policy: same-origin` and those requests are recognised
  by their Referer (`/l/<key>/…`) — Bridge's own UI never sends a Referer (no-referrer), so nothing collides. A Referer
  without a key (a font requested by CSS loaded from an absolute path) falls back to the `bridge_relay` cookie, and a
  top-level navigation is redirected under `/l/<key>/`. Upstream localhost `Location` headers are rewritten, cookies whose
  names start with `bridge` are not passed either way, and `X-Frame-Options` is dropped. It runs **same-origin** (a
  sandbox would drop the Referer and break the app's cookies and storage) — scripts on that page can call Bridge's API in
  a logged-in browser, so relay only your own dev servers. The port list comes from `lsof` (ports ≥ 1024 listening on
  loopback or all addresses, system processes skipped).
- **Single-file links** (`server/preview.py` `grant_file`): `/p/<key>/<file name>` (`?dl=1` to download). Other files in
  the folder do not open; the link lasts the chosen time (1 h, 6 h, 1 day, 7 days) and is kept in `DATA/filelinks.json`
  (0600) so it survives a restart. HTML is sandboxed as in the preview.
- **Files outside projects**: `project=fs` in the file API is the root `/` (the whole Mac — the same reach a logged-in
  user already has through the terminal). From this root an HTML preview key covers only the file's folder.
- **Folder zip and uploads**: `GET /api/files/zip` (skips `files.SKIP_DIRS` unless `all=1`; 50,000 files / 4 GB cap; built
  in `DATA/tmp`, sent, deleted) and `POST /api/files/put?path=&name=` (streamed to `.bridge-part`, then renamed; `name` may
  include subfolders; 409 if it exists unless `overwrite=1`).
- **App push** (`server/push.py`, `web/sw.js`): standard Web Push with a VAPID ES256 signature done in the standard
  library (P-256). The push is **empty** — it only wakes the device, and the service worker fetches the text from
  `/api/push/pull?ep=<endpoint>`, so conversation titles never pass through the push service and no payload encryption is
  needed. Sent on session `done` / `ask` / `error`, skipped while a tab is visible (ping `v=1`, 40 s). Subscriptions that
  return 404/410 are dropped. Keys and subscriptions live in `DATA/push/` (0600).
- **Decision helper** (`server/decide.py`, `web/js/decide.js`): the background model turns the last answer (the text after
  the last user request and the last tool call) into a gist, things to consider, things to do yourself and
  multiple-choice questions, shown in a separate window. That summary never enters the conversation; it is only cached
  by content hash in `DATA/decide.json` (300 entries). Only the message built from the user's choices is sent to the
  session as an ordinary message. Opened from the header button or `/decide`.
- **Query summaries** (`server/qsum.py`): a long prompt is reduced by the local model to a title plus 1–6 points, cached by
  content hash in `DATA/qsum.json` (2,000 entries).
- **5-hour usage** (`server/window.py`): the window starts at `five_hour.resetsAt − 5 h`. Transcripts (main and subagent)
  changed since then are read from the window start, found by binary search, and only appended bytes are read later.
  Weight = (input + cache write × 1.25 + cache read × 0.1 + output × 5) × model factor (Haiku 0.2, Sonnet 0.6); non-Claude
  models are skipped. It is an estimate for ranking and share, refreshed every two minutes.

## Interface language

- **Browser.** Korean is the source text. `web/js/i18n.js` exports `t(ko, …args)` (looks the Korean string up in the
  English dictionary, `{0}` placeholders), `tn(n, ko, one, many)` for plurals and `L(ko, en)` for short words whose English
  depends on context. Dictionaries live per module in `web/js/lang/en/<module>.js` and are merged by `lang/en/index.js`.
  The language comes from `<html data-lang>`, which the server fills in from the `lang` setting; changing it reloads the page.
- **Server.** `server/i18n.py`: `tr()` translates error and notification text through `server/i18n_en.py` (`{}` matches any
  fragment, fragments are translated recursively, results are memoised). It is applied to JSON `error` fields, SSE event
  text, session activity and exit reasons, the GPU verdict and the persona chart labels. Things the browser compares carry
  a language-neutral `why` code instead of relying on the text.
- **Local model.** In English mode every local-model call gets a language rule appended to both the system prompt and the
  user message, so titles, summaries, task-map edits and progress reports come back in English. Prompts themselves stay in
  Korean.
- `tools/i18n_check.mjs` flags Korean literals that are not wrapped, missing dictionary keys, placeholder mismatches and
  Hangul left in English values. Lines that must stay Korean (text sent to the model, patterns that parse server text)
  carry `// i18n-ok`.

## GPU panel

The browser may be anywhere, so the server polls the GPU box's two APIs itself (2-second cache), merges them into one
payload with a one-line verdict, and samples utilisation every 10 seconds into a one-hour ring for the timeline.
Approve and cancel are proxied to the queue API. See [gpu-api.md](gpu-api.md).

## Source map

```
server/
  app.py         HTTP routes, SSE hub, static files, auth checks
  runner.py      session lifecycle, CLI protocol, permission flow, model list, self-restart
  holder.py      keeps one CLI process alive inside tmux (stand-alone, stdlib only)
  transcript.py  reads Claude Code transcripts          usage.py   token accounting
  store.py       state.json (projects, sessions, settings)   auth.py   password, tokens, one-time links
  files.py  term.py  links.py  archive.py               files/git, pty terminal, URL list, archiving
  btw.py  deep.py  sumup.py  kofix.py                   side chat, deep/ultra, flow summary, Korean clean-up
  digest.py                                             today's progress (per-session state, decisions, next steps)
  persona.py                                            work persona (extraction, per-session observation, principles, portrait)
  saferm.py                                             decides whether an rm the CLI asks about is safe to auto-allow
  tidy.py  sessref.py  preview.py                       auto titles and archive, conversation references, HTML preview, file links
  sched.py                                              scheduled messages (detect limit reset → message a session)
  relay.py  push.py  qsum.py  window.py                 dev-server relay, app push, query summaries, 5-hour usage
  decide.py                                             decision helper (last answer → multiple choice)
  mcpman.py                                             MCP servers: read Claude Code config, edit via the CLI, connection test
  tasks.py  tasksync.py  taskapi.py  taskconv.py        task map board, automation, API, transcript reader
  gpu2.py  qwenuse.py                                   GPU box client, local-model daily usage
  i18n.py  i18n_en.py                                   interface language, server-message dictionary
  config.py                                             settings
web/             index.html, js/ (ES modules), css/, vendor/ (xterm, marked, highlight.js, DOMPurify)
bin/             bridge (admin CLI), tb (task map CLI)
tools/           mock_gpu.py (`--lang en` for English job text), i18n_check.mjs
tests/           end-to-end tests that start their own server
```
