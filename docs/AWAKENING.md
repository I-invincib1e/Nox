# NØX / Awakening

First incremental changes: identity prompt, operator authority, private assistant boundary, runtime diagnostics.

## Setup

Run the secondary Telegram account as the existing Telethon session. Configure OWNER_IDS in its local .env with the numeric Telegram ID of the primary account (not a username). This grants full command authority in a direct DM only. The running account may issue commands itself. Other accounts and incoming group commands are rejected. Private assistant and health output are limited to Saved Messages and trusted operator DMs.

Run .health or .nox in a control chat. AI configuration status is not a live connectivity check; use /boot for provider health.

## Known pending work

- Audit other private-memory and workspace access, group tool scopes, and error output.
- Enforce informed participation and data retention rules before enabling AI group ingestion or summaries. Existing autonomy is not a new consent mechanism.
- Add reaction/action routing, persisted conversational continuity, BLACKBOX reports, scheduler and persona modes.
- Use mock tests before live Telegram testing; do not commit sessions, credentials or logs.
- Existing README command documentation describes the baseline and needs reconciliation with these changes.
