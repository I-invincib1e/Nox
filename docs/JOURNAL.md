# NØX // Engineering & Evolution Journal

A chronological record of how **NØX** (`Telebot`) was built, the architectural turns taken along the way, live operational lessons, and the constraints or unbuilt goals we hit and could not yet achieve.

---

## Timeline of What We Built & Turns We Took

### Phase 1 — Modular Telethon Foundation (`2026-12-09 01:30 +05:30` · `2f549d8`)
- **What we built:** Initialized the core Python (`>=3.11`, verified on `3.14.0`) + Telethon userbot architecture across 44 files (`7,220` insertions):
  - Dynamic plugin discovery (`src/telebot/plugins_loader.py`) with isolated `setup(ctx)` hooks.
  - Dual-prefix command dispatcher (`.` and `/`) with `owner_only` boundaries (`src/telebot/commands.py`).
  - Core userbot utilities (`.ping`, `.alive`, `.help`, `.id`), AFK responder, auto-forwarding, local/remote archiving, keyword/regex `.watch` monitoring, and `.sum` / `.draft` / `.autoreply`.
  - Layered SQLite persistence (`data/userbot.db` for rules and `data/memory.db` for `personal`, `group`, and `global` memory) plus Level 1–3 permissioned tools (`ToolRegistry`) and per-group async `AgentCore` queues.
- **Why:** Keep all operational rules and privacy scopes enforced in Python outside the AI model rather than trusting prompt wording alone.

### Phase 2 — NØX Awakening & Trusted Control Boundary (`2026-12-09 01:39 +05:30` · `340785e`)
- **Turn taken:** Shifted the project from a generic userbot assistant into **NØX** — introducing `prompts/system_prompt.md`, `docs/AWAKENING.md`, `OWNER_IDS` direct-DM operator authority, and `/health` (`/nox`) live telemetry (`NØX // VITAL SIGNS`).
- **Privacy boundary:** Locked private AI assistant queries and system diagnostics to Saved Messages and verified operator DMs so personal context could never leak into public groups.

### Phase 3 — Guarded INSTINCT, Reactions & Paced Terminal Effects (`2026-12-09 01:47–09:11 +05:30` · `d42d2bf`, `ca71005`, `3e736fa`, `2aa2c79`)
- **What we built:**
  - Added `DecisionEngine` action selection (`IGNORE`, `HOLD`, `REPLY`, `REACT`) backed by strict Python validation (`src/telebot/agent/actions.py`) and an explicit reaction emoji allowlist.
  - Added a strict `AUTO_AI_AUTHORIZED_PARTICIPANTS` (`chat_id:user_id`) opt-in gate in `AgentCore` as an initial privacy precaution.
  - Built `AnimationPacer` (`src/telebot/utils/animation.py`, `telegram_animation.py`) enforcing a shared lock, `<= 5` frame cap, `>= 2s` edit intervals, and automatic `FloodWaitError` circuit breaking for `/boot`, `/health`, and visual demos (`/matrix`, `/glitch`, `/decrypt`).
  - Unified `/boot` around real measured system checks (`AI health_check`, SQLite pings, prompt file check, plugin health) instead of synthetic progress numbers, and restricted autonomous group tools to Level-1 automatic scope.

### Phase 4 — Social Voice, One-Turn Reconsideration & Multi-Model Gemini (`2026-12-10 14:01–16:27 +05:30` · `e7e5a7c`, `b968eec`, `4d60b72`, `ed2af59`)
- **Turns taken:**
  - **Voice & Pacing (`e7e5a7c`, PR `#1`):** Refined `prompts/system_prompt.md` and `DecisionEngine` to give NØX an understated outsider voice and added **one-turn `HOLD` reconsideration** (a 60-second window for the next eligible message in the room without spawning background timers).
  - **Multi-Model Gemini & `/model` (`4d60b72`):** Added live model listing, `/model status|list|set|fallback` hot-switching persisted to `.env`, `.ai --model <alias>` overrides, and automatic fallback retries on `404`/`429`/`5xx`/timeouts.
  - **Channel & Group Management (`ed2af59`):** Added `.logc` (operational log channel) and `.gactive` (group activation and participant management) backed by `bot_settings` in `data/userbot.db`.

### Phase 5 — Operational Log-Channel Control, Enhanced Logging & Live Tuning (`2026-12-10` – `2026-12-14`)
- **Log-Channel Control & Entity Resolution:**
  - Updated `CommandRegistry.is_authorized` and `is_control_chat` so commands (including `.logc here`, `/boot`, `/health`, `/model`, `.logs`) work natively inside owned broadcast channels and anonymous-admin supergroups (`KINETIC HERE`), while preventing `emit_log` echo loops.
  - Added `t.me/...` and `t.me/c/...` link parsing plus dialog-cache refresh in `resolve_chat` (`src/telebot/utils/telegram.py`) and edit-to-reply fallback when channel messages cannot be edited directly.
- **Enhanced Logging System (`src/telebot/logging_setup.py`, `.logs`, `.logc verbose`):**
  - Replaced bare `basicConfig` with UTF-8 console output + `RotatingFileHandler` (`data/logs/telebot.log`), automatic secret/API-key redaction, third-party transport noise filtering, and full pipeline telemetry across commands, AI calls, tools, decisions, and skips.
  - Added `.logs` (tail, `errors`, `warn`, live `level` switching, `clear`) and `.logc verbose on|off` for mirroring granular decision traces to Telegram.
- **Boot Art Polish:**
  - Removed `NØX // ONLINE` text from healthy `/boot` completion and added `plain_final=True` to `play_terminal` (`entities=[]` on the final frame), stripping Telegram's `text` code-block header and copy button so only clean Braille art renders in the chat bubble.
- **Turn — Removing Participant & Restart Restraints:**
  - Live logs in `🧲 𝑨𝒏𝒊𝒎𝒆 𝑪𝒉𝒂𝒕 𝑲𝒊𝒏𝒈𝒅𝒐𝒎 ✨` (`-1003797995523`) revealed that every message from other members was silently dropped by `AUTO_AI_AUTHORIZED_PARTICIPANTS`, and `AgentCore.shutdown()` was calling `stop_immediately()`, resetting `autonomy_global.enabled = False` on every restart.
  - Removed the per-participant allowlist gate from `_authorized_group_event` and `/auto group on`, added `AutonomyController.cancel_pending_tasks()` so restarts preserve `autonomy=ON`, and set default group cooldowns and hourly reply limits to `0` (unlimited unless configured).
- **Turn — Live Gemini Model Reality Check:**
  - Runtime logs caught `HTTP 404` deprecations on `gemini-2.5-flash` and `gemini-2.5-flash-lite` alongside 30s timeouts and `503` high-demand spikes on `gemini-3.8-flash` and `gemini-3.5-flash`.
  - Probed live model endpoints and moved active/default fallback models to `gemini-3.5-flash-lite` (`~830ms` JSON evaluation latency), `gemini-3.1-flash-lite`, and `gemini-flash-lite-latest`, immediately unlocking responsive live group participation.
- **Core Psychology & Philosophy v1.0 (`docs/CORE_PSYCHOLOGY_AND_PHILOSOPHY.md`):**
  - Authored NØX's model-independent philosophical and psychological specification (ontology, epistemology, compatibilist autonomy, Parfitian memory continuity, fixed vs. evolving beliefs, and sample dialogues) without rewriting runtime prompts prematurely.
- **Repository Presentation, License & Cross-Platform Onboarding (`README.md`, `LICENSE`, `pyproject.toml`, `docs/assets/`):**
  - Aligned repository branding with **NØX** (`I-invincib1e/Nox`), added the MIT `LICENSE` + package metadata (`nox` / `telebot` scripts), added pure-SVG `/boot`, `/health`, and live log-pipeline showcase cards under `docs/assets/`, and added Linux/macOS (`bash`/`zsh`) setup alongside Windows PowerShell.
- **Behavioural Architecture v1.0 & AI-System Positioning (`docs/BEHAVIOURAL_ARCHITECTURE.md`, `README.md`, `pyproject.toml`):**
  - Authored NØX's model-independent behavioural specification covering codebase audit (`[IMPLEMENTED]` / `[PARTIAL]` / `[MISSING]`), conversation framing, turn-taking, social/emotional calibration, deterministic Python vs. LLM boundaries, and cross-model decision contracts.
  - Reframed repository documentation to accurately present NØX as a layered, model-independent autonomous AI entity architecture whose current live transport happens to be Telegram MTProto via Telethon.
- **Token/Cost Accounting, Calibrated Gating & Live Evaluation Harness (`ai.py`, `database.py`, `decision_engine.py`, `evals.py`, `evals/`):**
  - Added per-call `usageMetadata` / OpenAI `usage` parsing, fallback tracking, reference public-rate USD estimation, SQLite persistence (`ai_usage_logs`), `/usage [24h|all|reset]`, and `/health` 24h usage summary.
  - Replaced reliance on uncalibrated LLM float scores with anchored discrete classification (`signal_tier`, `social_state`, `addressed_to`) combined with deterministic Python cues (`extract_conversation_signals`), uninvited distress/banter/monopoly vetoes, total-failure fail-closed `IGNORE`, and a stricter **fallback drift guard** whenever a fallback model serves an uninvited evaluation.
  - Built a 24-case multi-turn group evaluation benchmark (`evals/group_decisions.json`) + 8-query scoped retrieval/isolation benchmark (`evals/memory_retrieval.json`) and ran it live against Gemini (`24/24` exact & acceptable accuracy even with 6 live `429` fallbacks to `gemini-3.1-flash-lite`, `100%` Recall@3, `0` isolation violations, `21,703` tokens, `$0.002904` est. USD across completions).
- **Memory & Summary Lifecycle Engine (`memory/lifecycle.py`, `database.py`, `retrieval.py`, `manager.py`, `core.py`, `.sum --save`, `.mount`, `/auto memory`):**
  - Researched Mem0 (write-path extraction & synthesis), Zep/Graphiti (non-destructive bi-temporal invalidation & revision audit), and Generative Agents (recency×confidence×relevance decay) patterns and unified them into `MemoryLifecycleEngine`.
  - Migrated `memories` non-destructively (`memory_kind`, `status`, `subject_key`, `reinforce_count`, `last_accessed_at`, `superseded_by`, `decay_rate`) and added `mounted_contexts`.
  - Implemented selective background turn digestion (`AUTO_MEMORY_DIGEST_EVERY`), write-path exact/semantic deduplication (`REINFORCE`), conflict supersession (`SUPERSEDES`), cluster summarization + decayed archiving (`consolidate`), exponential temporal decay ranking, structured `.logc` memory cards, `.sum --save`, `.mount`, and `/auto memory <digest|consolidate|history>`.
  - Added 7-check `evals/memory_lifecycle.json` benchmark achieving `7/7 (100.0%)` live on Gemini (`18` calls, `1,573` tokens, `$0.000282` est. USD) after tightening `_RECONCILE_PROMPT` so superseded stack terms aren't echoed into current merged truths.
- **Tool, SSRF & Workspace Security Hardening (`tools/builtin.py`, `permissions.py`, `tool_registry.py`, `decision_engine.py`, `.github/workflows/ci.yml`):**
  - Closed SSRF redirect bypasses (`follow_redirects=False` with 5-hop revalidation), DNS rebinding (`_parse_and_pin_public_url` pins resolved public IP with `Host` header + HTTPS `sni_hostname`), fail-closed DNS errors, embedded credentials, IPv4-mapped IPv6/CGNAT addresses, and `512 KB` response size limits.
  - Fixed `memory_save` global-scope leakage (defaults to `personal` in private mode / `group` in groups, requires `confirm_global=true`), replaced `[Verified tool output]` framing with `<tool_output ... trust="untrusted_data">`, and locked per-turn web taint (`untrusted_sources`) so reading web content blocks `memory_save` and `note_writer` in the same turn.
  - Blocked `data/` (except `data/notes/`) in `validate_workspace_path`—closing `data/conversations/*.jsonl`, logs, and SQLite WAL/SHM sidecars—added size/turn write bounds on `memory_save` (`1,000` chars, `3`/turn) and `note_writer` (`16 KB`/call, `256 KB`/file, `3`/turn), added cross-platform CI (`.github/workflows/ci.yml`), and expanded `tests/test_tools_security.py`.
- **Full Audit Hardening, Ruff CI & Dual Normal Bot (`BOT_TOKEN`) + Userbot Support (`config.py`, `client.py`, `commands.py`, plugins, `pyproject.toml`, `.github/workflows/ci.yml`):**
  - Added Normal Bot mode (`BOT_MODE=auto|bot|userbot`, `BOT_TOKEN`, mandatory `OWNER_IDS` check, `_bot` session suffix, bot-token regex secret redaction, Telegram `/` menu syncing via `SetBotCommandsRequest`, `"me"` → `OWNER_IDS[0]` delivery fallback, and runtime/JSONL transcript fallback for `.sum`/`.draft`/digest).
  - Closed remaining high/medium audit findings: untrusted `<mounted_context>` / `<chat_transcript>` XML framing + `mounted_context` write taint lock, `5`-mount cap (`2500` chars), `"Connection": "close"` on IP-pinned HTTP sockets, `ChatForwardsRestrictedError` copy-loop/chunking + invalid regex guards in `.fwd`/`.archive`, bot-sender/flood/eviction guards in `.watch`/`.afk`/`.autoreply`, non-broadcast `.logc` group warning, and SQLite `WAL` + `busy_timeout=5000`.
  - Enabled Ruff lint rules (`E, F, I, UP, B, W`) in `pyproject.toml` and CI, cleaned up all formatting/lint issues across `src/` and `tests/`, and documented the full Threat Model and Bot vs. Userbot comparison in `README.md`.

---

## Things We Wanted, Hit Walls On, or Cannot Get (Yet)

1. **Flagship / Heavy Gemini Models Under Free-Tier & Demand Limits:**
   - We wanted to keep `gemini-3.8-flash` or Gemini 4 models (`gemini-4-hydrogen`, `gemini-4-carbon`, `gemini-4-neon`, `gemini-4-argon`) as primary responders, but live testing hit `429` quota limits (`gemini-4-carbon`, `gemini-4-neon`, `gemini-3.1-pro-preview`), `404` deprecation (`gemini-4-argon`, `gemini-2.5-flash`, `gemini-2.5-flash-lite`), empty thinking-budget outputs (`gemini-4-hydrogen`), and 30s timeouts/`503` spikes (`gemini-3.8-flash`). Fast lite models (`gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`) are what work reliably right now.
2. **Telegram UI Limitations on Code Blocks & Animations:**
   - Telegram does not offer a flag inside `MessageEntityPre` to hide the top copy icon or language bar; stripping `MessageEntityPre` (`entities=[]`) on the final boot frame was the only way to render copy-free Braille art.
   - Telegram's anti-spam and `FloodWait` limits cap terminal animations at 5 frames spaced `>= 2s` apart — smooth real-time terminal streaming is not feasible on user accounts.
3. **Live Unsandboxed Network Requirement & Daemon Lifespan:**
   - Standard sandboxed shells block MTProto socket connections (`WinError 5: Access is denied`), requiring unsandboxed execution for live Telegram sessions, and background session tasks can still be terminated when an external host session ends.
4. **Telegram Normal Bot API Platform Restrictions:**
   - Telegram forbids `@bot` accounts from calling `messages.getHistory` (`BotMethodInvalidError`) on messages prior to runtime observation and does not provide Saved Messages (`me`). NØX bridges this using live JSONL/memory buffers and `OWNER_IDS[0]` DM delivery, while passive ambient group evaluation still requires `/setprivacy` Disabled in `@BotFather` or admin permissions.
4. **Unwired & Deferred Items:**
   - Integrating `CORE_PSYCHOLOGY_AND_PHILOSOPHY.md` into runtime prompt adapters and a persisted evolving/abandoned belief ledger.
   - Scheduler, persona modes, and BLACKBOX diagnostics.
   - Automated unit/integration test runs still mock Telethon transports (`FakeTelegram`, `FakeBotClient`, `httpx.MockTransport`), complemented now by the live `python -m telebot.evals` decision, retrieval, and lifecycle runner against real model APIs.
