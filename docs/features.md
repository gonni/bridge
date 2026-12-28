# Feature guide

**English** · [한국어](features.ko.md)

In screen order. All screenshots show a made-up demo project.

- [Sessions and models](#sessions-and-models)
- [Tools next to the conversation](#tools-next-to-the-conversation)
- [Scheduled messages · auto-resume](#scheduled-messages--auto-resume)
- [Organizing projects](#organizing-projects)
- [Plans · persona review](#plans--persona-review)
- [Task map](#task-map)
- [At a glance — Today's progress](#at-a-glance--todays-progress)
- [Work persona](#work-persona)
- [GPU · usage](#gpu--usage)
- [Working remotely](#working-remotely)
- [MCP servers](#mcp-servers)
- [Helper model](#helper-model)
- [Language](#language)

---

## Sessions and models

![Composer with model, permission and effort selectors](images/en/composer.png)

Four buttons in the composer:

| Button | What you pick |
| --- | --- |
| Engine | Claude · local model · Codex |
| Model | The Claude list comes from the CLI, so new models appear on their own |
| Permission mode | Allow all · auto-accept edits · ask every time · plan first · review only · auto |
| Effort | Only the levels the model accepts |

**Permission cards** — with "ask every time", each tool call waits for you in a card.

![A permission request card for a shell command](images/en/permission.png)

- **Review only**: reading and searching work, edit tools are refused. Works with every engine.
- **Allow all**: Bridge also approves the CLI's separate safety checks (`rm` inside `bash -c` and the like).
  Only an `rm` that deletes a root path such as `/` · `~` · `/Users` is asked. You can turn this off in Settings.

**Only in local-model sessions** — a model on your own box costs nothing to call again:

- **Deep**: runs one extra self-review turn after each turn.
- **Ultra**: runs three read-only branches (direct · critical · alternative) first, and the main session merges them.
- **Clean up Korean**: rewrites stray CJK/Kana words that quantised models leak into Korean.

![A session running on the local Qwen4 model](images/en/qwen-session.png)

---

## Tools next to the conversation

| | |
| --- | --- |
| ![Terminal](images/en/terminal.png) | **Terminal** — a real shell in the project folder. Opens as a dock under the conversation (Ctrl+`). Extra key row for phones. |
| ![Changed files](images/en/git-diff.png) | **Changed files** — git status · history · diffs. |
| ![Files](images/en/files.png) | **Files** — browse · preview · drop into the prompt with `@`. HTML opens as the rendered page (reloads on change). |
| ![Side chat](images/en/btw.png) | **Side chat** — ask a question without stopping the running turn. Leaves nothing in the transcript. |
| ![Links](images/en/links.png) | **Links** — every URL from the conversation, in order. Tokens in addresses are masked. |
| ![Flow summary](images/en/summary.png) | **Flow summary · handoff** — sums a long session up into overview · decisions · rules · open items, and starts a new session with only what you pick. |

**Decision helper** — header button or `/decide`. Turns the last answer into the gist · things to weigh · multiple-choice questions in a separate window.
The summary stays out of the conversation; only your choices are sent to the session.

**Also**

- `@` picks another conversation and attaches its summary or full text as reference.
- The "query" strip above the conversation shows a long prompt as key points ("Full" for the original).
- Attach files by drag · paste · button. Images go inline, documents are passed by path.
- Messages sent while the model is working queue up and go in order. `/command` · `@file` completion.
- Claude Code conversations started in the terminal or desktop app open with "Resume".

---

## Scheduled messages · auto-resume

A model inside a conversation can't wake itself up, so the Bridge server watches the clock instead.

- **Auto-resume** (on by default): when a turn stops at the Claude limit, Bridge sends "continue" to that session once the limit resets.
- **Scheduled messages**: in the session menu, set the text and when to send it (after the limit resets / at a set time).
- Waiting schedules show as a clock chip in the header and a clock mark in the sidebar. The full list is in the Claude limit popover in the bottom status bar.
- Bridge sends one word first to confirm the limit really reset. If the session is busy, it sends after the turn.
- Each send triggers an app push. Schedules survive a server restart.

**Persona chooses** (off by default): when the resumed work needs a choice, your work persona makes it and the work continues.

- Turn it on in Settings (default for new schedules), in the schedule dialog, or with "Persona chooses" on the schedule bar under the chat. It needs a persona analysis and a local model, and is not available for Codex sessions.
- Before each choice the code is **committed to the current branch** and a restore point is made. The chat shows what was chosen and why.
- Choices that cannot be undone (deploy · push · sending things out) are left for you, with a notification.

**Restore points**: from "Go back to before the choice" in the chat or "Restore points" in the session menu, review the files that will change, then restore the conversation and code together or separately. "Save this point" makes one by hand, and a restore can be undone. Anything outside the working folder (a deploy, a message sent) does not come back.

---

## Organizing projects

**Groups** — group projects into categories in the sidebar. Switch between "all in one list" and "by group".
Drag to reorder.

**Project window** — click a project name in the sidebar.

| Tab | Contents |
| --- | --- |
| Plans | HTML plans in this project ([read · review](#plans--persona-review)) + other planning docs such as Markdown |
| To-dos | Your own list + open task-map items linked to this project |
| Planned · Notes | What comes next, free notes |
| Created docs | Files the model wrote in this project's conversations |
| URLs | Pinned URLs + public URLs from conversations + Bridge file links |
| Usage | Token usage for this project |

**List upkeep**

- **Session dot**: working red · needs an answer orange · done green.
- **Automatic titles**: titles are rewritten to match the conversation. A title you set yourself is left alone.
- **Auto-archive**: conversations not opened for a few days (default 3) move to the Archive view. Open one and it comes back.
- **Session archive**: moves old sessions to another disk (checksum verified).
- **Name for this Bridge**: when you run Bridge on several Macs, a name next to the logo and in the tab title tells them apart.
- Pin · rename · move · search (⌘K) · project and session notes · light/dark theme.

![Dark theme](images/en/dark.png)

---

## Plans · persona review

Click a project name in the sidebar: the first tab, "Plans", lists the HTML plans in that folder by title. They are split into "Plans | Reports & reviews | Other HTML", and copies with the same title are merged. Each row shows the conversation that made it and its review result.

Click one to open the plan on the left and the review column on the right. When the file changes it reloads and keeps your place.

| Reviewer | Point of view |
| --- | --- |
| My persona | Your principles from the [work persona](#work-persona). Local model only |
| First-time user · Developer · Business & operations · Designer · Skeptic | Built-in roles |
| Create your own | A person you describe. Available in every project |

- Each reviewer gives a verdict (go ahead · fix first · rethink), what to keep, and comments with a suggested fix.
- Comments are checked against the plan once more. Ones that misread it, or that it already covers, are removed with the reason.
- Click a comment's quote to jump to that spot in the plan. Click highlighted text in the plan to jump to its comment.
- Pick comments and press "Add to conversation" to put them into the input box of the conversation that made the plan, or a new one. You press send.
- Only text is read: not what's inside images, and not pages that draw their text with scripts.

---

## Task map

![Task map overview: one card per topic](images/en/tasks-overview.png)

One card per topic: progress · step strip · blocked steps · next steps · number of linked conversations.

![A topic graph with its text view and prompt bar](images/en/tasks-graph.png)

- **Graph**: steps form a tree. Arrow = "after", siblings without arrows = parallel. Status rolls up from the leaves.
- **Text pane**: edit the same graph as Markdown · JSON. Applying makes one undoable batch.
- **Prompt bar**: give instructions in plain language, like "mark build check done, add a press release after launch".
- **Update from conversations**: pick a project folder and the conversations to read; the work actually done there is laid out on the graph with its current status. After that only what is new gets added. Conversations you leave out are not read.
- **Automation**: decides which step a new conversation belongs to, and syncs status and log when a turn ends. Everything can be undone, or switched to "propose only".
- **`tb` command line**: `tb next` · `tb show` · `tb add` · `tb set` — agents and scripts use the same board.

![Step details](images/en/tasks-node.png)

---

## At a glance — Today's progress

With several sessions running it is easy to miss which one is waiting for you. The sidebar's "At a glance" lays it out per session.

- **Where it stands** · **what you need to decide (with the options)** · **what is left** · **what got done today**
- A ranked **look at these first** list across sessions
- Open permission/question cards and "working" badges are added live.
- Only new conversation is sent to the model, so sessions with nothing new cost nothing.
- Local model by default. Pick "Claude" to use the Messages API, then `claude -p` on your subscription. The automatic refresh on opening the page only uses the local model.
- Ranges: today · 24 h · 3 days.

---

## Work persona

Sidebar "Persona". Reads all your conversations so far and sums up **how you work**. Local model only.

- **Charts**: eight trait axes (delegate ↔ control, speed ↔ polish …) · weekday/hour activity · what your messages do (instruct · correct · ask · decide) · time to reply · how often you take the recommended option, and more. Every chart has a table view.
- **Written by the model**: archetype · how you think through a choice · principles backed by evidence · automation candidates (safe to delegate / propose then confirm / decide myself).
- Automation candidates are for review only; Bridge does not act on them yet.
- Extracted numbers are stored separately, so the long-term picture survives after old transcripts are deleted.

---

## GPU · usage

<img src="images/en/gpu-panel.png" width="400" align="right" alt="GPU panel">

The **GPU panel** answers "can I start something heavy right now?"

- One-line verdict: free · busy · queued · waiting for approval
- Per-GPU utilisation · power · VRAM (resident model · jobs · others)
- RAM (usually what runs out first)
- Job queue with **approve · stop · remove · log** buttons
- One-hour timeline, recent jobs

GPU data comes from `nvidia-smi` over SSH or from the [GPU box API](gpu-api.md).

<br clear="right">

**Bottom status bar** — latency · per-GPU core/VRAM · Claude 5-hour and 7-day limits · local-model tokens today · sessions working/waiting/done.

**Energy bar** (status bar) — based on 50 min of work and a 10 min break; a 10 min break restores about 90%. More than 8 min in Bridge without a request or any input counts as a break. Only the time of input is recorded. The instance name follows the same color: green → purple → red.
If a local model is down it shows here; hover to see which features are paused meanwhile.

| | |
| --- | --- |
| ![Claude limits](images/en/limits.png) | **Plan limits** — the Claude 5-hour and 7-day windows with reset times. Which projects and conversations used the current 5-hour window, ranked by share. |
| ![Token usage](images/en/usage.png) | **Token usage** — session context size, input/output/cache totals per project and model. |

Local-model usage shows tokens · calls · cache hit ratio · an "if this were a paid API" cost estimate · an hourly histogram.
If you use Codex, its usage limit is shown too.

---

## Working remotely

| | |
| --- | --- |
| ![Dev server relay](images/en/devserver.png) | **Dev server relay** — relays a server on the Mac such as `localhost:5173` under a `/l/<key>/` address so it opens on a phone (6 hours). |
| ![Connection status](images/en/network.png) | **Connection status** — round-trip time every 5 s. Through Cloudflare it is split into "your side" and "home side". |

- **File links**: a no-login address for one file (1 hour to 7 days, revocable) to open on another device.
- **Entire Mac**: the Files tab also opens files outside projects. Download a folder as zip, upload by drag and drop.
- **App push**: turn it on in Settings to get notified when a session finishes or waits for you, even with the browser closed (on iPhone, from the app added to the home screen).
- **Keeps going**: sessions survive server restarts, and turns keep running when your connection drops.

![Chat, session list, task map and GPU panel on a phone](images/en/mobile.png)

---

## MCP servers

Sidebar "MCP". Bridge reads and edits Claude Code's own config, so it uses the same servers as `claude` in the terminal.

- **Add · edit · remove**: HTTP · SSE · stdio. Scope: all projects / this project only / shared (`.mcp.json`).
- **Secrets**: only the last 4 characters are shown. Leave one blank on edit to keep it.
- **Connection test**: check server name · tool list · instructions, even before saving.
- **Apply**: sessions started before a change are restarted with "Apply now". The conversation continues.
- **Presets**: list servers in `~/bridge-data/mcp_presets.json` to add them with just a key.

---

## Helper model

Titles · task map · At a glance · summaries · query strip · persona · decision helper · plan review · Korean clean-up are done by the "helper model".

- Pick one per feature under **Settings › Background model — per feature**: active local model · only when a given local model is up · Claude · off.
- With several local models (swapped on one GPU) it follows whichever is up.
- While its model is down a feature pauses, and resumes on its own when the model is back.
- **Automatic updates off**: stops all automatic work at once; use each screen's button when you need it.
- Korean clean-up, the decision helper's persona answers and plan reviews by "My persona" use the local model only.

---

## Language

Pick English or Korean under **Settings › Language** (shared by all your devices). The default is `BRIDGE_LANG`.
Server notices and errors, and the titles · summaries · progress reports the local model writes, follow the same language.

![Settings](images/en/settings.png)
