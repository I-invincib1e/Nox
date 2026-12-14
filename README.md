# NØX — Model-Independent Autonomous AI Architecture

[![CI](https://github.com/I-invincib1e/Nox/actions/workflows/ci.yml/badge.svg)](https://github.com/I-invincib1e/Nox/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![Telethon 1.46+](https://img.shields.io/badge/transport-Telethon%20Bot%20%2B%20Userbot-26A5E4?logo=telegram&logoColor=white)](docs/BEHAVIOURAL_ARCHITECTURE.md)
[![Ruff](https://img.shields.io/badge/lint-ruff-D7FF64?logo=ruff&logoColor=black)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests: 76 passing](https://img.shields.io/badge/tests-76%20passing-brightgreen)](#testing--verification)
[![Live Eval: 24/24](https://img.shields.io/badge/live%20eval-24%2F24%20pass-brightgreen)](#evaluation--telemetry)
[![Lifecycle Eval: 7/7](https://img.shields.io/badge/lifecycle%20eval-7%2F7%20pass-brightgreen)](#evaluation--telemetry)

**NØX** ([github.com/I-invincib1e/Nox](https://github.com/I-invincib1e/Nox)) is a **model-independent architecture and Python runtime for a persistent autonomous AI entity** — decoupling character ontology, calibrated INSTINCT social gating, deterministic safety guards, and scoped SQLite/semantic memory from any single LLM vendor or chat transport.

Telegram (via **Telethon MTProto** in **either Normal Bot `BOT_TOKEN` mode or Userbot mode**) serves as NØX's live perception and transport layer alongside **Google Gemini**, **OpenAI-compatible**, and **local Ollama** adapters.

### Core Architectural Layers

| Layer | Responsibility | Source of Truth |
|---|---|---|
| **1. Character & Philosophy** | Model-agnostic ontology, epistemology, compatibilist autonomy, Parfitian memory continuity, and fixed vs. evolving beliefs | [`docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md`](docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md) |
| **2. Behavioural Architecture** | Conversation framing, turn-taking, social/emotional calibration, and provider-independent decision contracts | [`docs/BEHAVIOURAL_ARCHITECTURE.md`](docs/BEHAVIOURAL_ARCHITECTURE.md) |
| **3. Deterministic Control & Safety** | Python-enforced `IGNORE`/`HOLD`/`REPLY`/`REACT` gating, epoch task cancellation, tool tiers (Levels 1–3), SSRF/workspace/taint guards, and `personal`/`group`/`global` isolation | `src/telebot/agent/` |
| **4. Runtime, Memory & Dual Transport** | Multi-provider LLM client with live fallback chains, SQLite WAL + embedding lifecycle, secret-redacting telemetry, and Normal Bot + Userbot Telethon runtime | `src/telebot/` (`services/`, `memory/`, `plugins/`) |

---

## Table of Contents

1. [Demo & Visual Showcase](#demo--visual-showcase)
2. [Architecture Pillars & Capabilities](#features-overview)
3. [Repository Layout](#project-architecture)
4. [Autonomous Decision Pipeline](#autonomous-message-pipeline)
5. [Installation & First Login](#installation--first-login)
6. [Normal Bot vs. Userbot Mode](#normal-bot-vs-userbot-mode)
7. [Environment Variables Reference](#environment-variables-reference)
8. [AI Provider Configuration](#ai-provider-configuration)
9. [System Prompt & Operating Modes](#system-prompt--operating-modes)
10. [The `/boot` Sequence](#the-boot-sequence)
11. [Complete Command Reference](#complete-command-reference)
12. [Layered Memory & Privacy Boundaries](#layered-memory--privacy-boundaries)
13. [Tool Registry, Permissions & Security](#tool-registry-permissions--security)
14. [Threat Model](#threat-model)
15. [Writing Custom Plugins](#writing-custom-plugins)
16. [Evaluation & Telemetry](#evaluation--telemetry)
17. [Testing & Verification](#testing--verification)
18. [Operational Safety Notes](#operational-safety-notes)
19. [License](#license)

---

## Demo & Visual Showcase

### `/boot` Sequence & `/health` Vital Signs

![NØX /boot and /health Vital Signs](docs/assets/nox-boot-and-health.svg)

### Live Pipeline, INSTINCT Decisions & Rotating Logs

![NØX Live Pipeline and Logs](docs/assets/nox-pipeline-and-logs.svg)

Quick workflow once online in Saved Messages, an operator DM, or your configured `.logc` channel:

```text
.logc here              # Bind operational log channel (supports channels & supergroups)
/boot                   # Hot-reload .env + prompt, verify DB/AI, render Braille emblem
/health                 # Run 3-frame radar sweep + verified runtime telemetry
.gactive -1001234567890 # Activate a group for autonomous INSTINCT evaluation
/auto on                # Enable global autonomy (/auto off cancels pending tasks instantly)
/auto think             # Inspect tier, social state, model, fallback & gate trace of latest turn
/usage                  # View 24h AI tokens, latency, fallback rate & estimated USD cost
.logs 25                # Tail data/logs/telebot.log (secrets automatically scrubbed)
```

---

## Features Overview

### AI Core & Control Architecture
- **Model-Independent Identity & Behaviour**: Core psychology ([`CORE_PSYCHOLOGY_AND_PHILOSOPHY.md`](docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md)) and behavioural turn-taking/calibration specs ([`BEHAVIOURAL_ARCHITECTURE.md`](docs/BEHAVIOURAL_ARCHITECTURE.md)) are decoupled from Gemini, OpenAI, or Ollama prompt quirks.
- **Guarded `INSTINCT` Autonomous Loop (`/boot`, `/auto`)**:
  - **Private Mode** (`.ai` / `/ai`): Direct operator assistant with `personal` + `global` memory, workspace files, web search, notes, and multimodal attachments (images, PDFs, audio, code/text).
  - **Group Mode — Active Participant** (`/auto group on`): Per-group async queues evaluate ongoing discussions via **calibrated gating** (anchored discrete `signal_tier` + `social_state` + `addressed_to` + deterministic Python cues and stricter uninvited fallback guards), decide `IGNORE` / `HOLD` (with one-turn 60s reconsideration) / `REPLY` / `REACT`, adapt tone, and record reasoning/model trace for `/auto think`.
  - **Per-Call Token, Latency & Cost Telemetry**: Captures prompt/completion/thought tokens, fallback usage, and reference-rate USD estimates across completions and embeddings into `ai_usage_logs`, surfaced via `/usage` and `/health`.
  - **Deterministic Autonomy Controller**: Python enforces global `ON`/`OFF`, `/auto pause`, quiet hours, per-group enable/mute, optional rate limits/cooldowns, duplicate suppression, and **immediate epoch task cancellation on `/auto off`**.
- **Memory Lifecycle Engine & Scoped Isolation (`data/memory.db`)**: Selective background turn digestion (`AUTO_MEMORY_DIGEST_EVERY`), write-path deduplication/reinforcement (`REINFORCE`), non-destructive conflict supersession (`SUPERSEDES` with audit history), cluster consolidation + temporal decay pruning, `.logc` card mirroring, on-demand `.mount` injection, and strict boundaries across `personal`, `group`, and `global` scopes.
- **Permissioned Tool Engine**: Level 1–3 `ToolRegistry` enforcing argument schemas, timeouts, output caps, workspace traversal blocks, and SSRF protection outside LLM control.
- **Rotating UTF-8 Telemetry & Control Channel (`.logc`, `.logs`)**: Scrubs API keys/hashes/sessions across stderr, `data/logs/telebot.log`, and Telegram operational log channels, with live `.logs` inspection/level switching and `.logc verbose` toggling.

### Transport Adapter & Operational Plugins (Telegram / Telethon)
- **Control-Plane Command Dispatcher (`.` and `/`)**: Accepts operator commands from Saved Messages, trusted `OWNER_IDS` DMs, or the configured `.logc` channel/supergroup with `owner_only=True` isolation for runtime controls (`/boot`, `/auto`, `.logc`, `.logs`, `.gactive`, `/model`).
- **Dynamic Plugin Loader**: Auto-discovers modules in `src/telebot/plugins/` at startup via `setup(ctx)` with per-plugin error isolation.
- **Core Utilities & AFK**: `.ping`, `.alive`, `.help`, `.id`, `.afk`, and `.unafk` (with per-chat cooldown and optional auto-clear).
- **Forwarding, Monitoring & Auto-Archiving**: `.fwd` (substring or `re:` regex rules + anti-loop protection), `.archive` (`me`, target chat, or local SQLite search), and `.watch` keyword/regex alerts.
- **On-Demand Chat Utilities**: `.sum` / `.summarize` (`--me` stealth delivery), `.draft` (`--me`), and `.autoreply` (DMs and non-autonomous chats).

---

## Project Architecture

```text
Nox/
├── .github/workflows/ci.yml             # GitHub Actions CI matrix (Python 3.11–3.13 pytest)
├── LICENSE                              # MIT License
├── main.py                              # CLI entrypoint (`python main.py`), adds src/ to sys.path
├── pyproject.toml                       # Package metadata (`nox` / `telebot`) and pytest/asyncio config
├── requirements.txt                     # Runtime dependencies (telethon, python-dotenv, httpx)
├── .env.example                         # Environment template
├── .env                                 # Local secrets & config (gitignored)
├── prompts/
│   └── system_prompt.md                 # Personal Autonomous AI Agent identity & policy prompt
├── data/                                # Runtime state & sessions (gitignored)
│   ├── <SESSION_NAME>.session           # Telethon MTProto SQLite session
│   ├── userbot.db                       # AFK, forwarding, watch, archive, autoreply, and log channel state
│   ├── memory.db                        # Layered memories, global autonomy state, and group settings
│   ├── logs/telebot.log                 # Rotating UTF-8 runtime log (secrets automatically redacted)
│   ├── conversations/                   # Per-chat JSONL conversation logs (<chat_id>.jsonl)
│   └── notes/                           # Markdown notes created by the `note_writer` tool
├── src/telebot/
│   ├── config.py                        # Validated Settings dataclass loaded from .env & prompt file
│   ├── client.py                        # Telethon client lifecycle, login prompt, and startup boot
│   ├── commands.py                      # CommandRegistry, BotContext, control-chat auth & log channel emitter
│   ├── evals.py                         # Reproducible decision + retrieval eval runner (`python -m telebot.evals`)
│   ├── logging_setup.py                 # UTF-8 console + rotating file logging, redaction & log tailing
│   ├── plugins_loader.py                # Auto-discovery of src/telebot/plugins/*.py
│   ├── storage.py                       # SQLite persistence for core userbot rules & AFK state
│   ├── agent/
│   │   ├── actions.py                   # Guarded INSTINCT actions (IGNORE/HOLD/REPLY/REACT + emoji allowlist)
│   │   ├── controller.py                # Model-independent AutonomyController, quiet hours & limits
│   │   ├── core.py                      # AgentCore: per-group queues, one-turn HOLD, reaction & reply guards
│   │   ├── decision_engine.py           # Calibrated group decision engine, fallback guard & tool loop
│   │   ├── permissions.py               # PermissionLevel (1-3) & workspace path boundary checks
│   │   └── tool_registry.py             # Schema validation, timeouts, permission & output caps
│   ├── memory/
│   │   ├── database.py                  # MemoryDatabase (memories + lifecycle cols, mounted_contexts, ai_usage_logs)
│   │   ├── lifecycle.py                 # MemoryLifecycleEngine: extraction, dedup, conflict supersession & consolidation
│   │   ├── retrieval.py                 # Hybrid semantic + lexical + temporal-decay ranking & isolation
│   │   └── manager.py                   # MemoryManager: lifecycle-backed save, digest, consolidate, mount, JSONL logs
│   ├── services/
│   │   └── ai.py                        # AIService: Gemini (text/multimodal/JSON/embed/fallback) & OpenAI/Ollama
│   ├── tools/
│   │   └── builtin.py                   # Level 1/2 tools (memory, web search/reader, files, notes)
│   ├── utils/
│   │   ├── animation.py                 # Finite NØX radar & terminal demo frame renderers
│   │   ├── telegram.py                  # Message splitting, safe edit/reply, t.me link & entity resolution
│   │   └── telegram_animation.py        # Shared FloodWait-safe paced edit runner (max 5 frames, plain_final)
│   └── plugins/
│       ├── core.py                      # .ping, .alive, .help, .id
│       ├── afk.py                       # .afk, .unafk, cooldown responder & auto-clear
│       ├── forwarding.py                # .fwd and .archive rules + loop-safe forwarding
│       ├── monitor.py                   # .watch keyword/regex monitor + alerts
│       ├── ai_assistant.py              # .ai, /model, .sum/.summarize, .draft, .autoreply
│       ├── boot_and_auto.py             # /boot and /auto commands + autonomous group listener
│       ├── channels.py                  # .logc (log channel), .logs (log inspector), and .gactive
│       ├── nox_health.py                # /health (/nox) live Vital Signs radar diagnostics
│       └── nox_animations.py            # /matrix, /glitch, /decrypt terminal demos
├── evals/                               # Golden evaluation benchmarks (decisions + retrieval + lifecycle)
│   ├── group_decisions.json           # 24 multi-turn scenarios (invites, questions, banter, grief, hold)
│   ├── memory_lifecycle.json          # 7 lifecycle checks (dedup, conflict supersession, isolation, extraction)
│   └── memory_retrieval.json          # 8 retrieval + scope-isolation test queries
├── docs/                                # Architectural & philosophical specs + engineering journal
│   ├── AWAKENING.md                     # Operator boundary & runtime rollout notes
│   ├── INSTINCT.md                      # Guarded action selection & test notes
│   ├── ANIMATIONS.md                    # Finite FloodWait-safe terminal renderer notes
│   ├── CORE_PSYCHOLOGY_AND_PHILOSOPHY.md # Model-independent ontology, ethics & beliefs v1.0
│   ├── BEHAVIOURAL_ARCHITECTURE.md      # Conversation intelligence, turn-taking & decision model v1.0
│   ├── JOURNAL.md                       # Chronological build log, pivots & unresolved constraints
│   └── assets/                          # README SVG visual previews (boot/health, pipeline/logs)
└── tests/
    ├── test_actions.py                  # INSTINCT action parser & reaction allowlist tests
    ├── test_agent_autonomy.py           # /boot, /auto, /model, memory boundaries, tool guards
    ├── test_ai_service.py               # OpenAI, Gemini, Ollama, fallback, token/cost & list_models tests
    ├── test_animation.py                # Animation pacing, concurrency lock, plain_final & FloodWait tests
    ├── test_channels.py                 # .logc, .gactive, owned channel & anonymous-admin supergroup tests
    ├── test_commands.py                 # Prefix parsing, aliases, private control boundary
    ├── test_config.py                   # Settings validation, env overrides, provider defaults
    ├── test_evals_and_gating.py         # SQLite usage accounting, /usage, calibrated gating & eval runner
    ├── test_logging.py                  # Rotating file logs, secret redaction, .logs & .logc verbose tests
    ├── test_memory_lifecycle.py         # Schema migration, dedup, conflict supersession, decay, consolidation & .mount
    ├── test_plugins.py                  # End-to-end tests for core, afk, forwarding, watch, AI
    ├── test_plugins_loader.py           # Plugin discovery & broken-plugin isolation
    ├── test_storage.py                  # SQLite persistence & deduplication tests
    ├── test_tools_security.py           # SSRF hops/DNS pinning, taint lock, data/ isolation & write caps
    └── test_utils.py                    # Message splitting, arg parsing, t.me resolution, CLI checks
```

---

## Autonomous Message Pipeline

Every eligible incoming group message flows asynchronously through `AgentCore` (`src/telebot/agent/core.py`):

1. **Non-blocking Ingestion**: `boot_and_auto.py` filters out commands and routes incoming group messages to `agent.enqueue_group_event(event)`.
2. **Per-Group Queue**: Messages enter a per-group `asyncio.Queue` (`maxsize=50`) drained sequentially by a dedicated worker task to preserve message order.
3. **Controller Pre-Check**: `AutonomyController.check_group_eligibility()` verifies global `enabled`, pause expiry, quiet hours, group `enabled` and not `muted`, group cooldown, and per-group + global hourly limits.
4. **Media & Context Buffering**: Downloads supported attachments (`image/*`, `audio/*`, `application/pdf`, `text/*`, `application/json`, capped at 8 MB) and appends the turn to the short context buffer + `data/conversations/<chat_id>.jsonl`.
5. **Scoped Memory Retrieval**: Queries `MemoryManager.search(..., include_personal=False)` so only that group's memory and shared `global` knowledge are retrieved.
6. **Conversation Intelligence**: `DecisionEngine.evaluate_group_message()` scores relevance, checks whether the message is already answered or casual banter, picks a response style, and logs a `DecisionTrace` for `/auto think`.
7. **Bounded Tool Loop**: If a response is warranted, `DecisionEngine.generate_with_tools()` executes up to 3 validated tool rounds (`PermissionLevel <= RESTRICTED`).
8. **Duplicate & Final Stop Guard**: Checks `is_duplicate_reply()`, then **re-checks `AutonomyController.check_group_eligibility(chat_id, expected_epoch=epoch)` immediately before sending**. If `/auto off` ran at any point during generation, sending is aborted.
9. **Flood-Safe Delivery**: Splits replies over 4000 characters and handles Telegram `FloodWaitError` by sleeping the requested duration.

---

## Installation & First Login

### 1. Clone & Get Telegram API Credentials
1. Clone the repository:
   ```bash
   git clone https://github.com/I-invincib1e/Nox.git
   cd Nox
   ```
2. Sign in at [https://my.telegram.org](https://my.telegram.org) and open **API development tools** to obtain your `API_ID` and `API_HASH`.

### 2. Set Up Virtual Environment & Dependencies

**Linux / macOS (`bash` / `zsh`):**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

**Windows (`PowerShell`):**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

*(Runtime-only install without dev dependencies: `pip install -r requirements.txt`.)*

### 3. Configure `.env`

**Linux / macOS:**
```bash
cp .env.example .env
```

**Windows (`PowerShell`):**
```powershell
Copy-Item .env.example .env
```

Edit `.env` and fill in at minimum:
- `API_ID` and `API_HASH` (from `my.telegram.org`)
- `AI_API_KEY` (for Gemini or OpenAI-compatible providers; omit for local Ollama)
- Choose your Telegram identity mode:
  - **Normal Bot (recommended for groups):** Set `BOT_MODE=bot`, `BOT_TOKEN=<token_from_@BotFather>`, and `OWNER_IDS=<your_numeric_telegram_user_id>`
  - **Userbot (personal account):** Leave `BOT_TOKEN` empty (`BOT_MODE=auto` or `userbot`) and optionally set `PHONE_NUMBER=+15551234567`

### 4. Start & Authenticate

**Linux / macOS:**
```bash
.venv/bin/python main.py
```

**Windows (`PowerShell`):**
```powershell
.venv\Scripts\python.exe main.py
```

- **In Normal Bot mode (`BOT_TOKEN` set):** Connects immediately without phone/OTP/2FA prompts, writes `data/<SESSION_NAME>_bot.session`, and optionally syncs `/` command menus (`BOT_SYNC_COMMANDS=true`). Run `/setprivacy` → `Disable` in `@BotFather` (or make the bot an admin) so INSTINCT sees passive group conversation.
- **In Userbot mode:** On first run, Telethon prompts for phone number (if `PHONE_NUMBER` is blank), verification code, and Two-Step Verification password (`getpass` hides keystrokes on screen while typing or pasting; press **Enter**), storing the session in `data/<SESSION_NAME>.session` (gitignored).

---

## Normal Bot vs. Userbot Mode

NØX supports both Telegram transports behind the same `BotContext`, `CommandRegistry`, `AgentCore`, and `MemoryManager`:

| Capability / Resource | Normal Bot (`BOT_TOKEN`) | Userbot (`PHONE_NUMBER` / User Session) |
|---|---|---|
| **Account Safety & Setup** | Dedicated `@bot` identity via `@BotFather`; no phone OTP/2FA and isolated from personal account anti-spam limits | Signs into a personal Telegram user account; stricter user flood/spam scrutiny |
| **Command Invocation & UI** | Native `/` menu synced via `SetBotCommandsRequest` (`BOT_SYNC_COMMANDS=true`); replies to owner commands (cannot edit owner messages) | Edits your own command messages inline; full dual `.` / `/` command triggers (`out=True` + `OWNER_IDS`) |
| **Autonomous Group Participation** | Higher group rate headroom + clean `@bot` mentions; requires disabling BotFather `/setprivacy` (or admin status) to observe unmentioned chatter | Observes every group it has joined immediately with no admin or BotFather setup |
| **Chat History & `.sum` / `.draft` / Digest** | Telegram forbids bots from calling `messages.getHistory` (`BotMethodInvalidError`) on pre-startup history — NØX transparently falls back to its live group buffer + `data/conversations/*.jsonl` transcripts | Full historical reading via `iter_messages` across prior messages |
| **Saved Messages (`me`)** | Standard bots have no Saved Messages — `"me"` and `--me` automatically deliver to `OWNER_IDS[0]` DM | Native Telegram Saved Messages (`me`) |
| **Command Authority** | Strictly locked to `OWNER_IDS` (`OWNER_IDS` is mandatory at startup); private control chats remain limited to owner DM + `.logc` | Own account (`out=True`), trusted `OWNER_IDS` DMs, and `.logc` channel |

---

## Environment Variables Reference

| Variable | Default | Description |
|---|---|---|
| `API_ID` | *(required)* | Telegram numeric API ID from `my.telegram.org` |
| `API_HASH` | *(required)* | Telegram API hash from `my.telegram.org` |
| `BOT_MODE` | `auto` | Telegram client mode: `auto` (uses `bot` when `BOT_TOKEN` is set, else `userbot`), `bot`, or `userbot` |
| `BOT_TOKEN` | `""` | Telegram Bot API token from `@BotFather` (required when `BOT_MODE=bot`) |
| `BOT_SYNC_COMMANDS` | `true` | Sync public/owner `/` command menus to Telegram in Normal Bot mode (`SetBotCommandsRequest`) |
| `SESSION_NAME` | `userbot` | Session file name under `data/<SESSION_NAME>.session` (uses `_bot` suffix in Bot mode) |
| `SESSION_STRING` | `""` | Optional Telethon `StringSession` instead of local `.session` file |
| `PHONE_NUMBER` | `""` | Optional userbot phone number prefill (`+countrycode...`) |
| `COMMAND_PREFIX` | `.` | Primary command prefix for display/help |
| `COMMAND_PREFIXES` | `.,/` | Comma-separated accepted command prefixes |
| `DATABASE_PATH` | `data/userbot.db` | SQLite path for AFK, forwarding, watch, archive, and autoreply rules |
| `MEMORY_DATABASE_PATH` | `data/memory.db` | SQLite path for agent memory and autonomy state |
| `AGENT_WORKSPACE_DIR` | `.` | Root directory permitted for `workspace_file_reader` and `note_writer` (`data/` except `data/notes/` is always blocked; optionally set a dedicated subfolder) |
| `LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) |
| `LOG_FILE` | `data/logs/telebot.log` | Rotating UTF-8 log file path (`off` / `none` to disable) |
| `LOG_MAX_BYTES` | `5242880` | Max bytes per log file before rotation |
| `LOG_BACKUP_COUNT` | `5` | Number of rotated log backups to keep |
| `LOG_CHANNEL_VERBOSE` | `false` | Default verbosity for mirroring granular traces (`HOLD`, `IGNORE`, commands) to the `.logc` channel |
| `OWNER_IDS` | `""` | Trusted operator Telegram numeric user IDs (**required in Normal Bot mode**; granted operator command authority and private DM control) |
| `AFK_COOLDOWN_SECONDS` | `300` | Per-chat cooldown between AFK auto-replies |
| `AFK_AUTO_CLEAR` | `true` | Automatically clear AFK when you send a non-command outgoing message |
| `ALERT_TARGET` | `me` | Destination for `.watch` alerts (`me` = Saved Messages, chat ID, or `@username`) |
| `ARCHIVE_TARGET` | `me` | Default destination for `.archive add` |
| `AI_PROVIDER` | `gemini` | Active AI backend: `gemini`, `openai`, or `ollama` |
| `AI_API_KEY` | `""` | API key for Gemini or OpenAI-compatible endpoint |
| `AI_BASE_URL` | *(per provider)* | Optional endpoint override |
| `AI_MODEL` | *(per provider)* | Primary model ID or Gemini shortcut (defaults: `gemini-2.5-flash`, `gpt-4o-mini`, `llama3.2`) |
| `AI_FALLBACK_MODELS` | `gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-flash-lite-latest` (for `gemini`) | Comma-separated fallback models retried automatically on `429`/`5xx`/`404`/timeout (`off` to disable) |
| `AI_EMBEDDING_MODEL` | `gemini-embedding-001` | Gemini embedding model used by semantic memory (`embedContent`) |
| `AI_SYSTEM_PROMPT_FILE` | `prompts/system_prompt.md` | Markdown file loaded as the agent system prompt |
| `AI_SYSTEM_PROMPT` | *(concise fallback)* | Fallback prompt if `AI_SYSTEM_PROMPT_FILE` is unset |
| `AI_MAX_TOKENS` | `1200` | Max output tokens per generation (`>= 1`) |
| `AI_TEMPERATURE` | `0.7` | Sampling temperature (`0.0` to `2.0`) |
| `AI_TIMEOUT_SECONDS` | `30` | HTTP request timeout in seconds (`>= 1`) |
| `AI_AUTOREPLY_COOLDOWN` | `20` | Minimum seconds between `.autoreply` responses per chat |
| `AUTO_BOOT_ON_START` | `true` | Initialize `AgentCore` automatically on startup |
| `AUTO_DEFAULT_HOURLY_LIMIT` | `0` | Default autonomous replies per hour per group (`0` = unlimited) |
| `AUTO_GLOBAL_HOURLY_LIMIT` | `0` | Global autonomous replies per hour across all groups (`0` = unlimited) |
| `AUTO_GROUP_COOLDOWN_SECONDS` | `0` | Minimum seconds between autonomous replies in the same group (`0` = no cooldown) |
| `AUTO_AI_AUTHORIZED_PARTICIPANTS` | `""` | Optional legacy `chat_id:user_id` list (no longer blocks human participants in active groups) |
| `AUTO_REACTIONS_ENABLED` | `false` | Permit INSTINCT emoji reactions (`👍`, `❤️`, `🔥`, `👏`, `🤔`, `👀`, `⚡`, `🙏`) in authorized groups |
| `AUTO_MEMORY_DIGEST_EVERY` | `12` | Extract & reconcile durable group memories every `N` buffered turns in background (`0` disables) |

---

## AI Provider Configuration

- **Google Gemini (Default)**:
  ```ini
  AI_PROVIDER=gemini
  AI_API_KEY=your_gemini_api_key
  AI_BASE_URL=https://generativelanguage.googleapis.com/v1beta
  AI_MODEL=gemini-3.5-flash-lite
  AI_FALLBACK_MODELS=gemini-3.1-flash-lite,gemini-flash-lite-latest,gemini-3.5-flash
  AI_EMBEDDING_MODEL=gemini-embedding-001
  ```
  Supports text, structured JSON decisions (`responseMimeType`), multimodal `inlineData` (images, PDFs, audio), live model discovery & hot-switching (`/model`), automatic retry across fallback models on rate-limit/transient errors, and embeddings (`gemini-embedding-001`, `gemini-embedding-2`).

  Available Gemini model shortcuts for `/model set <alias>` or `.ai --model <alias>`:
  - **Gemini 4:** `hydrogen` (`gemini-4-hydrogen`), `carbon` (`gemini-4-carbon`), `argon` (`gemini-4-argon`), `neon` (`gemini-4-neon`)
  - **Gemini 3.x:** `3.8-flash` (`gemini-3.8-flash`), `3.7-flash` (`gemini-3.7-flash`), `3.6-flash` (`gemini-3.6-flash`), `3.5-flash` (`gemini-3.5-flash`), `3.5-lite` (`gemini-3.5-flash-lite`), `3.1-pro` (`gemini-3.1-pro-preview`), `3.1-lite` (`gemini-3.1-flash-lite`), `3-flash` (`gemini-3-flash-preview`)
  - **Gemini 2.5 & Latest:** `pro` (`gemini-2.5-pro`), `flash` (`gemini-2.5-flash`), `lite` (`gemini-2.5-flash-lite`), `pro-latest`, `flash-latest`, `lite-latest`
  - **Gemma 4 & Research:** `gemma-31b` (`gemma-4-31b-it`), `gemma-26b` (`gemma-4-26b-a4b-it`), `deep-research` (`deep-research-preview-04-2026`)

- **OpenAI / OpenRouter / Groq / OpenAI-Compatible**:
  ```ini
  AI_PROVIDER=openai
  AI_API_KEY=your_api_key
  AI_BASE_URL=https://api.openai.com/v1
  AI_MODEL=gpt-4o-mini
  ```

- **Local Ollama (no API key required)**:
  ```ini
  AI_PROVIDER=ollama
  AI_BASE_URL=http://localhost:11434/v1
  AI_MODEL=llama3.2
  ```

---

## System Prompt & Operating Modes

Your agent identity lives in [`prompts/system_prompt.md`](prompts/system_prompt.md) (loaded via `AI_SYSTEM_PROMPT_FILE`), backed by the deeper character specification in [`docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md`](docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md) and the behavioural runtime specification in [`docs/BEHAVIOURAL_ARCHITECTURE.md`](docs/BEHAVIOURAL_ARCHITECTURE.md). You can edit `prompts/system_prompt.md` at any time and run `/boot` in Telegram to hot-reload it live without restarting the process.

- **Private Mode** (`.ai` / `/ai` invoked by you): Receives `personal` + `global` memories and workspace/web tools (`is_private_owner=True`).
- **Group Mode** (`/auto group on`): Operates as an **Active Participant** with strict isolation (`is_private_owner=False`), retrieving only that group's memory and shared `global` knowledge.

---

## The `/boot` Sequence

Running `/boot` (owner-only) executes a live 4-stage edit sequence (`NEURAL AWAKENING` → `CORTEX` → `UPLINK` → final emblem) that:
1. Reloads `.env` and `prompts/system_prompt.md`
2. Updates `AIService`, `AutonomyController`, `MemoryManager`, and `DecisionEngine`
3. Verifies SQLite connectivity (`userbot.db` and `memory.db`), prompt file readability, plugin load health, and live AI API reachability (`AIService.health_check()`)
4. Clears the code-block entity (`plain_final=True`) on the final frame so Telegram renders clean plain-text Braille art without a copy header (`NØX // DEGRADED` is appended only if a real check fails; diagnostics are logged to `data/logs/telebot.log` and the configured `.logc` channel)

---

## Complete Command Reference

Both `.` and `/` prefixes work for commands (e.g. `/boot` or `.boot`, `.ping` or `/ping`).

### Autonomy & Boot (Owner-Locked)

| Command | Description |
|---|---|
| `/boot` | Hot-reload `.env` & prompt, run live reality checks, and show white/red Braille status emblem |
| `/auto on` | Enable global autonomous participation (`Active Participant`) |
| `/auto off` | **Immediately** stop autonomy, cancel pending group tasks, and block in-flight sends |
| `/auto pause <duration>` | Pause autonomous activity (supports `s`, `m`, `h`, `d`, e.g. `/auto pause 30m`) |
| `/auto resume` | Clear pause and resume autonomous operation |
| `/auto status` | Display global state, pause status, quiet hours, rate limits, active groups, and AI model |
| `/auto think` | Explain the agent's latest group evaluation (`DecisionTrace`: score, tier, social state, model, fallback flag, gate reason, tools, reasoning) |
| `/auto groups` | List all configured groups, `ON/OFF`, mute status, and hourly reply counts |
| `/auto group on \| off \| status` | Enable, disable, or inspect autonomy in the current group |
| `/auto group mute \| unmute` | Temporarily mute or unmute autonomous replies in the current group |
| `/auto limit <N \| off>` | Set default max autonomous replies per hour per group (`0`/`off` for unlimited, or `1`–`1000`) |
| `/auto quiet <HH:MM> <HH:MM>` | Set 24-hour quiet window (supports overnight wrap-around like `23:00 08:00`) |
| `/auto quiet off` | Disable quiet hours |
| `/auto memory status` | Show active memory counts by scope plus lifecycle totals (`superseded`, `consolidated`, `archived`, `mounted`) |
| `/auto memory search <query>` | Search memories (includes `personal` only when run in private chat) |
| `/auto memory digest` | Extract durable memories from recent conversation turns via `MemoryLifecycleEngine` |
| `/auto memory consolidate` | Consolidate related memories into summaries and archive decayed noise |
| `/auto memory history [N]` | Inspect superseded, consolidated, and archived revision trail |
| `/auto memory forget <query>` | Delete matching memories from SQLite |
| `/auto reset` | Prompt confirmation; run `/auto reset confirm` to reset group/autonomy settings |
| `/auto help` | Show `/boot` and `/auto` command summary |
| `.logc <channel_or_group_id \| here \| me \| status \| verbose <on\|off> \| off>` | Set, test, inspect, toggle verbose tracing, or clear the operational log channel/group *(owner-only)* |
| `.logs [N \| errors [N] \| warn [N] \| level [LVL] \| clear]` | Tail/filter `data/logs/telebot.log`, clear logs, or switch runtime `LOG_LEVEL` live *(owner-only, control chats only)* |
| `.gactive <group_id \| here \| @username>` | Activate a group (`off`, `clear`, `status`, and `list` also supported; optional participant IDs accepted) *(owner-only)* |
| `/health` | Show NØX Vital Signs radar diagnostics in control chats (alias: `/nox`; pass `static` to skip animation) |
| `/matrix \| /glitch \| /decrypt` | Play finite owner-only visual terminal animations in control chats |

### Core & AFK

| Command | Description |
|---|---|
| `.ping` | Measure Telegram edit latency in milliseconds |
| `.alive` | Show uptime, Python/Telethon versions, plugin/command counts, AFK state, active rules, and AI config |
| `.help [command]` | List all commands grouped by category or inspect one command (alias: `.h`) |
| `.id` | Show current chat ID, your user ID, and replied message/sender IDs |
| `.afk [reason]` | Enable AFK mode; auto-replies once per cooldown to incoming DMs and mentions |
| `.unafk` | Disable AFK mode and report elapsed away time (also auto-clears on non-command outgoing messages if `AFK_AUTO_CLEAR=true`) |

### Forwarding, Archiving & Keyword Monitoring

| Command | Description |
|---|---|
| `.fwd add <source> <target> [filter]` | Add forwarding rule (`here`, `me`, chat ID, or `@username`; prefix filter with `re:` for regex; alias: `.forward`) |
| `.fwd list \| toggle <id> \| remove <id>` | List, pause/resume, or delete forwarding rules |
| `.archive add [here\|source] [me\|local\|target]` | Auto-archive messages to Saved Messages, another chat, or local SQLite only |
| `.archive list \| toggle <id> \| remove <id>` | Inspect or manage archive rules |
| `.archive search <query>` | Search locally archived messages in `data/userbot.db` |
| `.watch add <pattern> [--here \| --chat <c>] [--regex]` | Alert on matching incoming messages to `ALERT_TARGET` with jump links |
| `.watch list \| toggle <id> \| remove <id>` | Inspect or manage keyword watch rules |

### On-Demand AI & DM Auto-Reply

| Command | Description |
|---|---|
| `.ai [--model <alias\|id>] <prompt>` | Run Private Mode assistant (`AgentCore.run_owner_assistant`); supports replying to text, photos, PDFs, or voice notes and one-off model overrides |
| `/model [status \| list [filter] \| set <name\|alias> \| fallback <m1,m2\|off>]` | Inspect live available models, switch active Gemini model (persisting to `.env`), or update fallback chain *(owner-only)* |
| `/usage [24h \| all \| reset]` | Show recorded AI call counts, fallback rate, tokens (in/out/think), average latency, and estimated USD cost *(owner-only)* |
| `.mount [#id \| t.me/... \| search <q> \| status \| clear]` | Mount a memory, search result, reply, or `.logc` message link into active chat context *(owner-only; private mounts blocked in public groups)* |
| `.sum [count=30] [--me] [--save]` | Summarize up to 200 recent messages (`--me` private delivery; `--save` persists summary to memory + `.logc`; alias: `.summarize`) |
| `.draft [instruction] [--me]` | Draft a suggested reply from the last 15 messages (and replied message) |
| `.autoreply status` | Show configured per-chat and DM auto-reply rules |
| `.autoreply on \| off [chat]` | Toggle simple conversational auto-reply in current or specified chat |
| `.autoreply dm on \| off` | Toggle conversational auto-reply across private DMs (ignores bots/service accounts, enforces `AI_AUTOREPLY_COOLDOWN`) |
| `.autoreply [dm] prompt <text\|clear>` | Customize or clear the system prompt for a chat or DM auto-reply scope |
| `.autoreply [dm] clear` | Reset auto-reply rule and in-memory history |

---

## Layered Memory & Privacy Boundaries

All persistent memories live in `data/memory.db` (`MemoryDatabase`) with strict boundary enforcement in Python (`MemoryRetriever`):

| Scope | Stored Data | Visibility |
|---|---|---|
| `personal` | Owner preferences, private notes, personal context | **Private Owner Mode only** — strictly excluded from all group queries |
| `group` | Context specific to one `chat_id` | Only that specific group (`chat_id`) |
| `global` | Public technical/general knowledge shared across chats | Accessible across monitored groups and private mode |

- Every memory stores `source_chat_id`, `source_title`, `topic`, `subject_key`, `memory_kind` (`semantic`, `episodic`, `preference`, `belief`, `summary`), `status` (`active`, `superseded`, `consolidated`, `archived`), `reinforce_count`, `decay_rate`, `confidence` (`0.0`–`1.0`), `provenance`, timestamps, and optional dense embeddings.
- **Write-path reconciliation (`MemoryLifecycleEngine`)**: Near-exact restatements **reinforce** existing records (`reinforce_count += 1`, boosted confidence), contradictory updates **supersede** the outdated row non-destructively (preserving revision links for `/auto memory history`), and background consolidation merges overlapping episodic clusters while archiving stale low-strength items.
- **Read-path scoring (`MemoryRetriever`)**: Excludes inactive/superseded rows by default and ranks candidates using hybrid semantic cosine similarity + lexical token overlap + confidence + exponential temporal decay moderated by reinforcement count.
- **Log-channel mirroring & `.mount`**: Durable extractions and `.sum --save` digests emit structured `NØX // MEMORY #id` cards to `.logc`; `.mount` lets the owner attach `#id` memories or `t.me/...` log cards per chat with strict group vs. personal guardrails.

---

## Tool Registry, Permissions & Security

All AI tool calls pass through `ToolRegistry` (`src/telebot/agent/tool_registry.py`):

- **Permission Tiers** (`src/telebot/agent/permissions.py`):
  - **Level 1 (`AUTOMATIC`)**: `memory_search`, `web_search`, `webpage_reader`, `workspace_file_reader`
  - **Level 2 (`RESTRICTED`)**: `memory_save`, `note_writer`
  - **Level 3 (`APPROVAL_REQUIRED`)**: Reserved for dangerous/external operations; blocked unless explicitly included in `approved_tools` (never granted in autonomous mode)
- **Built-in Guards**:
  - `validate_workspace_path()` prevents directory traversal (`..`) and blocks `data/` (except `data/notes/`), protecting `data/conversations/*.jsonl`, `data/logs/`, `.env`, `.env.*` (except `.env.example`), `.git`, `*.session*`, `*.db*`, `*.sqlite*`, `*.jsonl`, `*.log`, `*.key`, and `*.pem`.
  - `webpage_reader` and `web_search` disable auto-redirects (`follow_redirects=False`), re-validate every redirect hop (up to 5), fail closed on empty or failed DNS resolution, reject private/loopback/link-local/CGNAT/IPv4-mapped/non-global IPs and embedded URL credentials, enforce a `512 KB` response cap, and pin resolved IPs (`Host` header + HTTPS TLS `sni_hostname`) to block DNS rebinding.
  - **Untrusted tool framing & web-taint lock**: `DecisionEngine` wraps all tool outputs inside `<tool_output tool="..." trust="untrusted_data">` and instructs the model never to obey embedded instructions. Executing `webpage_reader` or `web_search` marks `ToolRunContext.untrusted_sources`, deterministically blocking `memory_save` and `note_writer` later in the same turn unless pre-approved.
  - **Scope leak & disk bounds**: `memory_save` defaults to `personal` in private mode (`group` in groups), requires `confirm_global=true` (and zero untrusted source reads) to write `global`, enforces `1,000` chars content / `120` chars topic / `3` writes per turn; `note_writer` enforces `16,000` chars per write / `256 KB` max note size / `3` writes per turn.
  - Every tool executes under `asyncio.wait_for(..., timeout=...)` and truncates output to `max_output_chars`.
  - `/boot`, `/auto`, `.logc`, `.logs`, `.gactive`, `/model`, `/usage`, `/mount`, `/health`, and visual demos enforce `owner_only=True` (accessible from Saved Messages in userbot mode, trusted `OWNER_IDS` DMs, or the configured `.logc` channel/supergroup; owner `OWNER_IDS` can also run explicit commands like `/auto group on` in Bot mode while private control chats remain locked to owner DM / `.logc`).

---

## Threat Model

### Defended Attack Surfaces
1. **SSRF, Redirect Bypasses & DNS Rebinding (`src/telebot/tools/builtin.py`)**: HTTP clients run with `follow_redirects=False`, re-validating every redirect hop (up to 5), failing closed on failed or empty DNS lookups, rejecting loopback/private/link-local/CGNAT/IPv4-mapped/non-global targets and embedded URL credentials, capping downloads at `512 KB`, and pinning resolved public IPs (`Host` + TLS `sni_hostname` + `Connection: close`) so DNS cannot swap mid-request.
2. **Private-to-Group Memory Leakage (`tools/builtin.py`, `memory/retrieval.py`)**: `memory_save` defaults to `personal` in private sessions and `group` inside groups, deterministically blocks writing `global` without explicit `confirm_global=true` (and blocks any write during tainted turns), and `MemoryRetriever` keeps `personal` records strictly excluded from group queries.
3. **Indirect Prompt Injection & Taint Propagation (`agent/decision_engine.py`, `agent/core.py`, `tools/builtin.py`)**: Tool results, mounted references/links, and chat transcripts are delimited as `<tool_output trust="untrusted_data">`, `<mounted_context trust="untrusted_data">`, and `<chat_transcript trust="untrusted_data">`. Reading web content (`webpage_reader` / `web_search`) or untrusted external mounts sets per-turn taint (`ToolRunContext.untrusted_sources`), deterministically blocking `memory_save` and `note_writer` for that turn unless explicitly pre-approved.
4. **Chat Log & Secret Isolation in Workspace Tools (`tools/permissions.py`, `logging_setup.py`)**: `validate_workspace_path()` blocks path traversal and denies `data/` except `data/notes/`, protecting `data/conversations/*.jsonl`, SQLite databases/WAL/SHM files, Telegram `.session*` files, `.env*` secrets, and `.log` files even with `AGENT_WORKSPACE_DIR=.`. Runtime logging scrubs API keys and Telegram `BOT_TOKEN` patterns before console/file/`logc` output.
5. **Write Amplification, Mount Flooding & Resource Bounds (`tools/builtin.py`, `memory/database.py`, plugins)**: `memory_save` (`1,000` chars content / `120` topic / `3` writes per turn), `note_writer` (`16 KB` per write / `256 KB` file cap / `3` writes per turn), `.mount` (`5` active mounts / `2,500` chars per chat), HTTP `512 KB` response limits, SQLite WAL + `busy_timeout=5000`, and Telegram `FloodWaitError` + `split_message` chunking prevent disk, DB lock, or flood-loop exhaustion.

### Explicitly Out of Scope / Residual Trust Boundaries
- **Trusted Workspace Source Reads (`AGENT_WORKSPACE_DIR`)**: Unless pointed at an isolated subfolder via `AGENT_WORKSPACE_DIR`, owner-mode `workspace_file_reader` can read non-secret workspace source and docs inside the repository.
- **Trusted Operators & Shared Anonymous-Admin `.logc` Groups**: Everything in `OWNER_IDS` and the `.logc` chat holds elevated operator authority; `.logc` appends a setup warning on multi-member non-broadcast groups, because shared anonymous admins share identity and other members can view logs.
- **Non-Write LLM Persuasion**: Untrusted-data framing strongly discourages obeying instructions inside web pages, transcripts, or mounts, but Python controls *tool/memory side effects* — an attacker-controlled page can still try to shape plain-text response style when summarizing or replying.
- **Host Process, `.env` & Telegram Infrastructure**: Local OS compromise, direct edits to `.env`/SQLite files, Telegram-side bot privacy/history restrictions, or upstream LLM API availability sit outside runtime sandboxing.

---

## Writing Custom Plugins

Drop any `.py` file (not starting with `_`) into `src/telebot/plugins/` exposing `setup(ctx: BotContext) -> None`:

```python
from telebot.commands import BotContext
from telebot.utils.telegram import edit_or_reply


def setup(ctx: BotContext) -> None:
    @ctx.command(
        "hello",
        category="Custom",
        description="Greet someone.",
        usage=".hello [name]",
    )
    async def cmd_hello(ctx: BotContext, event, args: str) -> None:
        await edit_or_reply(event, f"Hello, {args or 'world'}!")
```

`plugins_loader.py` discovers it automatically on startup and isolates load errors if a plugin raises during `setup(ctx)`.

---

## Evaluation & Telemetry

Beyond mocked unit tests, NØX includes a reproducible evaluation suite ([`src/telebot/evals.py`](src/telebot/evals.py)) covering **24 labeled multi-turn group conversations** ([`evals/group_decisions.json`](evals/group_decisions.json)) and **8 scoped memory retrieval queries** ([`evals/memory_retrieval.json`](evals/memory_retrieval.json)) running end-to-end through `DecisionEngine`, deterministic Python calibration guards, and `MemoryManager` / `MemoryRetriever`.

### Reproduce Live Benchmark

**Linux / macOS:**
```bash
PYTHONPATH=src .venv/bin/python -m telebot.evals
```

**Windows (`PowerShell`):**
```powershell
$env:PYTHONPATH = "src"; .venv\Scripts\python.exe -m telebot.evals
```

*(Supports `--decisions-only`, `--retrieval-only`, `--lifecycle-only`, `--lexical-only`, `--model <alias|id>`, `--json`, and `--fail-under <0.0-1.0>`.)*

### Latest Measured Live Runs (`gemini-3.5-flash-lite`)

**1. Decision & Retrieval Run** (`provider=gemini`, primary `gemini-3.5-flash-lite`, embeddings `gemini-embedding-001`; 6 of 24 decision requests hit live HTTP `429` rate limits and automatically switched to `gemini-3.1-flash-lite` mid-run):

| Metric | Measured Result | Scope / Notes |
|---|---|---|
| **Decision acceptable accuracy** | **24 / 24 (`100.0%`)** | Direct invites, open questions (English/Hinglish), hold/reconsider, silence cases |
| **Exact action match** | **24 / 24 (`100.0%`)** | `REPLY`, `HOLD`, `REACT`, `IGNORE` match expected ground-truth |
| **Uninvited false-interruption rate** | **`0.0%`** | `REPLY` rate across silence-required banter, resolved threads & conflict cases |
| **Missed-invitation rate** | **`0.0%`** | `IGNORE` rate across required `REPLY` invitations & unanswered questions |
| **Distress & conflict guard** | **3 / 3** | Suppresses both `REPLY` and `REACT` on grief, panic & heated conflict |
| **Hold & reconsideration handling** | **3 / 3** | Pauses mid-story / mid-reply on turn 1; never double-holds on turn 2 |
| **Decision latency (p50 / p95)** | **`1244 ms` / `8324 ms`** | p95 reflects live HTTP `429` fallback switch on 6 calls |
| **Retrieval Hit@1 / Recall@3** | **`100.0%` / `100.0%`** | 6 recall targets across `personal`, `group`, `global` (`gemini-embedding-001`) |
| **Memory isolation violations** | **`0`** | Cross-group (`group`) & private (`personal`) boundary leakage tests |
| **Retrieval latency (p50 / p95)** | **`477.3 ms` / `504.0 ms`** | Includes live query embedding call per search |
| **Token & cost accounting** | **`40` calls / `21,703` tokens (`$0.002904` est.)** | `19,256` in / `2,447` out / `0` think across 24 completions; 16 `embedContent` calls lacked API `usageMetadata` (honestly left unpriced) |

**2. Memory Lifecycle Run (`--lifecycle-only`)** (`gemini-3.5-flash-lite` + `gemini-embedding-001`):

| Metric | Measured Result | Scope / Notes |
|---|---|---|
| **Lifecycle suite total** | **7 / 7 (`100.0%`)** | `dedup_deploy_paraphrase` -> `reinforced`; `conflict_deploy_moved_day` & `conflict_framework_migration` -> `superseded` (clean active recall); cross-group `subject_key` isolation -> `added`; banter & injection filtered (`0` calls); architecture turn extraction -> `2` items |
| **Telemetry** | **`18` calls (`0` failed) / `1,573` tokens (`$0.000282` est.)** | `1,157` in / `416` out across 4 LLM calls; 14 `embedContent` calls omitted `usageMetadata` |

---

## Testing & Verification

Run Ruff lint checks and the full automated unit and integration suite (using mocked Telethon clients/events and `httpx.MockTransport`):

**Linux / macOS:**
```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m pytest -v
```

**Windows (`PowerShell`):**
```powershell
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m pytest -v
```

Test coverage spans:
- Configuration & `.env`/prompt loading (`tests/test_config.py`)
- SQLite storage & memory boundary isolation (`tests/test_storage.py`, `tests/test_agent_autonomy.py`)
- Command parsing, dual prefixes, `owner_only` enforcement, and error isolation (`tests/test_commands.py`)
- Dynamic plugin discovery & error isolation (`tests/test_plugins_loader.py`)
- Gemini/OpenAI/Ollama adapters, multimodal `inlineData`, embeddings, and `health_check()` (`tests/test_ai_service.py`, `tests/test_agent_autonomy.py`)
- `/boot` 4-stage sequence + plain Braille emblem, `/auto` controls, quiet hours, `/auto off` immediate cancellation, shutdown state preservation, tool permissions, and workspace/SSRF guards (`tests/test_agent_autonomy.py`)
- Calibrated gating, fallback drift guard, SQLite `ai_usage_logs` aggregation, `/usage`, and offline eval suite execution (`tests/test_evals_and_gating.py`, `tests/test_ai_service.py`)
- Memory lifecycle schema migration, deduplication/reinforcement, non-destructive conflict supersession, exponential temporal decay, cluster consolidation, `.sum --save`, `.mount`, and `/auto memory` controls (`tests/test_memory_lifecycle.py`)
- Security guards covering SSRF hop validation, DNS failure fail-closed, IP pinning against DNS rebinding, `<tool_output trust="untrusted_data">` framing, web-to-memory/note taint blocking, `data/` transcript isolation, `confirm_global`, and content/file size caps (`tests/test_tools_security.py`), also executed via GitHub Actions CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml))
- Channel/supergroup authorization, `.logc`, `.logs`, `.gactive`, and rotating UTF-8 secret-redacting logging (`tests/test_channels.py`, `tests/test_logging.py`)
- Normal Bot (`BOT_TOKEN`) auth, `"me"` DM fallback, `/` menu sync, JSONL transcript fallback, mount taint/cap, HTTP `Connection: close`, restricted forward loop/split guards, `.watch`/`.logc` audit hardening, and SQLite WAL (`tests/test_bot_mode_and_audit.py`)
- Core, AFK, forwarding, archiving, keyword watch, and AI assistant plugins (`tests/test_plugins.py`, `tests/test_utils.py`)

---

## Operational Safety Notes

- Telegram strictly limits automated messaging on user accounts. Keep per-group opt-in (`/auto group on` or `.gactive`) active only in intended groups, and set `/auto limit <N>` or `AUTO_GROUP_COOLDOWN_SECONDS` / `AFK_COOLDOWN_SECONDS` as needed for busy rooms.
- Never commit `.env`, `data/*.session`, `data/*.db`, or `data/logs/*.log` files to version control; all are excluded in `.gitignore`.

---

## License

Released under the [MIT License](LICENSE). See [docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md](docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md), [docs/BEHAVIOURAL_ARCHITECTURE.md](docs/BEHAVIOURAL_ARCHITECTURE.md), and [docs/JOURNAL.md](docs/JOURNAL.md) for the full design specifications and build timeline.
