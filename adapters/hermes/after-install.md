# Essence is installed

Essence works once it is this agent's memory provider.

- **Turn it on:** `hermes memory setup essence`. Answering yes when Hermes asks to use Essence as the memory provider does the same.
- **See whether it is on:** `hermes memory status`
- **Then start a new session.**

Once it is on, Essence learns by itself. After a finished turn it makes one extra call to the model your agent already uses. To turn that off, set `learning: false` under `memory.essence` in the agent's `config.yaml`.

Hermes's own `MEMORY.md` and `USER.md` stay on.
