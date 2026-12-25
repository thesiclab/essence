# Essence is installed but not on yet

If you just answered yes to using Essence as the memory provider, Hermes turns it on next and says so below. If not, Essence stays off until you turn it on.

- **Turn it on:** `hermes memory setup essence`
- **See whether it is on:** `hermes memory status`
- **Then start a new session.**

Once it is on, Essence learns by itself. After a finished turn it makes one extra call to the model your agent already uses. To turn that off, set `learning: false` under `memory.essence` in the agent's `config.yaml`.

Hermes's own `MEMORY.md` and `USER.md` stay on.
