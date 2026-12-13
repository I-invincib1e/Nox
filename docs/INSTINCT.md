# INSTINCT // Action selection

NØX can propose IGNORE, HOLD, REPLY or REACT. Model output is untrusted; an explicit action and a small emoji allowlist are checked by Python. Reactions are disabled by default and share the existing reply cooldown and rate budgets. Telegram rejections are not retried. The global action lock and final epoch/authorization checks protect outgoing actions. Group replies are limited to one message.

A held turn sends nothing. For up to 60 seconds the next eligible message in the same chat gives the selector one opportunity to reconsider in context. Another HOLD resolves to silence. A quiet room creates no timer, additional inference, or delayed send. Use /auto think to inspect the last decision.

## Synthetic experiment

Replay the same invented English, Hinglish and Marathi exchanges on main and this branch. Include a story still in progress, an open question another person answers, an invitation to NØX, a request to stop followed by another jab, and a correction of a misunderstood joke. Before running either version, mark acceptable actions per turn. Compare uninvited interruptions, missed invitations, ignored boundaries, model calls, and median and slowest decision time. Blind-rate paired replies for recognizable voice and accurate callbacks. A quiet bot can score well on interruptions while missing every invitation, so report the counts separately. Existing automated tests use scripted decisions and verify execution mechanics.

For the first model comparison use AI_PROVIDER=ollama, AI_MODEL=qwen3:4b and AI_BASE_URL=http://localhost:11434/v1 with the model installed locally. Compare with a hosted free-tier model on the same invented lines. Record the exact model tag and hardware. The default provider stays configurable.

## Activation and authorization

Telegram restricts platform content use for AI deployment (https://telegram.org/tos/content-licensing). Ensure you have appropriate authorization before enabling autonomous participation in any group. Enable global autonomy (`/auto on`) and activate the target group via `.gactive <group_id | here>` or `/auto group on`. Per-participant allowlist blocking (`AUTO_AI_AUTHORIZED_PARTICIPANTS`) and default hourly/cooldown throttles (`0` = unlimited) have been lifted so all non-bot, non-forwarded human messages in enabled groups can be evaluated; optional limits can still be configured via `/auto limit <N>` or `AUTO_GROUP_COOLDOWN_SECONDS` / `AUTO_DEFAULT_HOURLY_LIMIT` in `.env`. Set `AUTO_REACTIONS_ENABLED=true` to permit emoji reactions. Group legacy `.autoreply` remains disabled so group traffic goes only through the guarded INSTINCT pipeline.

## Tests

The pure action parser (`tests/test_actions.py`) and integration flows (`tests/test_agent_autonomy.py`, `tests/test_logging.py`) cover unrestricted human participation, bot/outgoing/forwarded filtering, and shutdown state preservation using mocked clients and HTTP transports.
