# NØX // Terminal effects

- /health or /nox: three visual radar frames, then real diagnostic values.
- /health static: immediate diagnostic report.
- /matrix, /glitch, /decrypt: fictional, owner-only visual demos in control chats.
- /boot: real boot checks followed by the same bounded animation engine (`plain_final=True`), ending with plain-text Braille art (no `NØX // ONLINE` text or code-block copy box on healthy boots; `NØX // DEGRADED` on failure).

The new finite animation engine edits a single message, permits at most five frames, uses a shared per-client animation lock and a minimum two-second interval. A Telegram FloodWait stops the animation and prevents the next animation until the specified delay has passed. Raw edit requests disable Telethon's automatic flood sleep for those edits only. Incoming operator commands create one reply and edit that reply, falling back cleanly if editing a channel post fails. A busy animation request is skipped. These are chosen pacing defaults, not official guaranteed limits. Boot uses the same animation lock; diagnostic execution does not depend on animation availability. Initial operator replies use raw send requests with flood sleep disabled.
