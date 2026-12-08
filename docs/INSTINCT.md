# INSTINCT // Action selection

NØX can propose IGNORE, REPLY or REACT. Model output is untrusted; an explicit action and a small emoji allowlist are checked by Python. Reactions are disabled by default and share the existing reply cooldown and rate budgets. Telegram rejections are not retried. The global action lock and final epoch/authorization checks protect outgoing actions. Group replies are limited to one message.

## Activation and authorization

Telegram restricts platform content use for AI deployment (https://telegram.org/tos/content-licensing). An owner-configured allowlist is not evidence of consent or a granted exception. Do not enable live group AI without the required authorization and continuing informed participant consent. Test with synthetic messages. Set AUTO_AI_AUTHORIZED_PARTICIPANTS to the exact chat:user ID pairs for authorized participants, then /boot, /auto on, and /auto group on in the appropriate group. Set AUTO_REACTIONS_ENABLED=true to permit reactions. Remove revoked pairs and reload; changes stop autonomy and clear transient buffers. Persisted memory and logs need separate review/deletion. Group legacy autoreply is disabled so it cannot bypass this new ingestion gate. Existing manual transcript commands and historical memory still require a separate privacy audit.

## Tests

The pure action parser has offline tests; the integration test is updated to configure synthetic participant authorization. Full integration and actual Telegram reaction delivery remain unverified. No live Telegram account was used.
