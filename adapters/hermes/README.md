# Essence for Hermes

Essence gives your agent an identity. Hermes keeps its own memory, and Essence works beside it.

It runs on Hermes 1.0.5 and newer, for one agent at a time, through Hermes's external memory provider slot. Hermes allows one external provider per agent. Its built-in `MEMORY.md` and `USER.md` stay on.

## Set up

Install **Essence** from the Memory category in Hermes Market, then make it this agent's memory provider:

- **Terminal:** `hermes plugins install essence` asks whether to use Essence as the memory provider now. Answer yes, or run `hermes memory setup essence` later.
- **Desktop or the install card in a chat:** installing does not ask and does not turn Essence on. Open **Settings**, then **Memory & Context**, and choose **Essence** as the memory provider.
- **Unattended:** without a terminal nothing is asked and Essence stays off. Add `--enable` to the install command, or run `hermes memory setup essence` afterwards.

`hermes memory status` shows whether it is on. Start a new session after turning it on.

On a managed agent, stage this whole directory at `$HERMES_HOME/plugins/essence` and set `memory.provider: essence` in that home's `config.yaml`. Keep the home on the agent's persistent volume, owned by its runtime user and not writable by group or others. The native store is created at `$HERMES_HOME/essence` on first use. Do not create the empty store directory yourself.

Your agent writes its own Identity. A new Hermes agent starts with a blank one, unlike a new store in Essence 6.0.0, which starts with a ready-made Identity. Existing agents keep theirs. Just talk to it: once it knows something real about you and your work, it writes a short one by itself, and keeps it up to date as you correct it. You can also give it a name, or tell it "pick a name for yourself and remember it". `essence_identity` changes that section only. Ask it to keep a promise in the sketchbook; `essence_note` dates the entry. `essence_read` opens the portrait, landscapes, cards, history, strokes, brushes, and sketchbook; with only a `query` it searches the portrait, landscapes, cards and sketchbook for exact words or IDs and returns each matching line with its file, heading and line number; pass a hit's `id` and `section` to open that section, then its `cursor` for the whole file. Past conversations stay in Hermes's own `session_search`. `essence_learned` lists what Essence learned, the exact change and its reason, and links each one to its Hermes session and message range; when that range is gone it says so. Open a new chat and ask about the promise to try recall. Put written landscapes in `essence/landscapes/` with a `Triggers:` line so they are recalled when relevant.

Settings under `memory.essence`: `scope` (`work` by default, or `personal` when creating a store), `action_landscape` (for example, `landscape:working-together`), and `learning: false` to keep recall and tools without automatic learning. Leave the platform's stock `memory` toolset enabled to use the tools. To switch providers, choose another provider in `hermes memory setup`. The files stay in your agent's home.

## Where your data goes

The store lives with your agent. Selected excerpts go to your existing Hermes model as context. In normal in-process Hermes, automatic learning reads only the typed user message of a successful, persisted turn. Hermes's structured-output call sends that message to the same model route, without tools, together with the landscapes whose triggers it contains (at most six, each with its cards) and the names of the others. The model answers with edits, and Essence checks and writes them.

What is learned goes to landscapes and their cards, never to the portrait. A lesson becomes a card of the landscape it is about. When none fits, learning can start a new landscape. It leaves out lessons about how the agent behaves with you, and it never edits strokes or brushes.

What only adds is saved at once. A change to a card or line that is already there waits for you. That includes a lesson that comes up again, which raises the count and renews the date of its card. When one message brings both a new card and such a change, they wait together. Type one of these in the chat; `essence_learned` lists the ids. Only you can type them; the agent has no tool for it.

- `/essence approve <id>` applies a waiting change, also when your notes changed since. If the text it changes is gone, it says so.
- `/essence reject <id>` drops it.
- `/essence undo <id>` takes back a saved change. It refuses when a later change touched the same files.

A message that starts with `Remember this:` is saved word for word, without a model, as a card of the landscape it matches best, else of `action_landscape`. When neither exists it is not saved, and the agent is told so with your next message in that chat. The same happens when Essence refuses the text, or when it is not clear whether you meant a standing rule. If the agent already saved the words with Hermes's own memory tool in that turn, Essence does not save them again.

An agent from before Essence 6.0.0 keeps its portrait and landscapes as they are, and the agent still sees the lines learned there. Earlier changes can still be read and undone. A suggestion that was still waiting to change the portrait can only be rejected; to keep it, add the line to the portrait file yourself.

When the live model is not the configured main model, allow the override under `plugins.entries.essence.llm` (`allow_provider_override`, `allow_model_override`); otherwise Hermes refuses and the log names `route_override`. `plugins.isolation: host` supports recall and the Essence tools but cannot borrow the live turn's model connection, so automatic learning is off there. Essence needs no new account, service, key, or model route.

The included MIT-licensed Python companion files come unchanged from Essence 6.0.0. `companion/` contains the native protocol and its dependencies only. No network install or legacy hooks run at startup.
