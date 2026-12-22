# Essence for Hermes

Essence is a native memory provider for Hermes 1.0.5. Select it for one agent at a time. Hermes keeps its built-in `MEMORY.md` and `USER.md`; Essence takes the one external provider slot for that agent.

## Set up

Install **Essence** from the Memory category in Hermes Market. Accept the prompt to use it as your memory provider, or select **essence** in `hermes memory setup` after installing. On a managed agent, stage this whole directory at `$HERMES_HOME/plugins/essence` and set `memory.provider: essence` in that home's `config.yaml`. Keep the home on the agent's persistent volume, owned by its runtime user and not writable by group or others. The native store is created at `$HERMES_HOME/essence` on first use. Do not create the empty store directory yourself.

Ask your agent to write a first-person Identity. `essence_identity` changes that section only. Ask it to keep a promise in the sketchbook; `essence_note` dates the entry. `essence_read` opens the portrait, landscapes, strokes, brushes, and sketchbook. Open a new chat and ask about the promise to try recall. Put written landscapes in `essence/landscapes/` with a `Triggers:` line so they are recalled when relevant.

Settings under `memory.essence`: `scope` (`work` by default, or `personal` when creating a store), `action_landscape` (for example, `landscape:working-together`), and `learning: false` to keep recall and tools without automatic learning. Leave the platform's stock `memory` toolset enabled to use the tools. To switch providers, choose another provider in `hermes memory setup`. The files stay in your agent's home.

## Where your data goes

The store lives with your agent. Selected excerpts go to your existing Hermes model as context. In normal in-process Hermes, automatic learning reads only the typed user message of a successful, persisted turn. Hermes's structured-output call sends that message, without tools or memory excerpts, to the same model route and asks for at most one fact quoted as a whole sentence. Essence writes that sentence itself. It applies a plain new preference at once and keeps corrections, guesses and anything beside an existing note for review. It never edits Identity, strokes or brushes automatically. A message that starts with `Remember this:` goes to Hermes's own `MEMORY.md` through its memory tool, unless the agent already saved it that turn, and Hermes's approval setting applies. When the live model is not the configured main model, allow the override under `plugins.entries.essence.llm` (`allow_provider_override`, `allow_model_override`); otherwise Hermes refuses and the log names `route_override`. `plugins.isolation: host` supports recall and the Essence tools but cannot borrow the live turn's model connection, so automatic learning is off there. Essence needs no new account, service, key, or model route.

The included MIT-licensed Python companion files come unchanged from [Essence 3.9.1, `77dcbeb`](https://github.com/thesiclab/essence/tree/77dcbeb951b263fc21f19f3c777136221d490c6a). `companion/` contains the native protocol and its dependencies only. No network install or legacy hooks run at startup.
