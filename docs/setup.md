# Set up Essence

This guide takes you from nothing to a working Essence install in one evening. It is written for an engineer who uses Claude Code and has never seen this project. Follow it from the top. Every command runs in a terminal on the machine where you run Claude Code.

There are two ways through the install. `./install.sh` does the mechanical part in one command, and is safe to run twice. The numbered manual steps do the same thing by hand. Read the manual steps either way: they say what each part is for.

## What you get at the end, and what it costs

### What you get

- A portrait at `~/.claude/essence/portrait.md`. At every session start and after every compaction, a hook prints its first section and tells your agent to read the whole file before its first reply.
- Optional synthesis. When enabled and a session compacts or ends, a script cuts the new part of the transcript down to plain text and starts one `claude -p` run. That run makes small edits to the landscapes. A supervisor checks the result and puts the old copies back if the run changed the portrait or added text that looks planted.
- A time line on every prompt (`[Now: ...]`), so your agent reads the time instead of guessing it.
- A nudge when a conversation grows long: a reminder to write down what it learned before the context is compacted.
- A check on every finished reply. If the reply breaks a rule in `~/.claude/essence/checks.json`, the turn is blocked once and your agent is told the rule.
- A sketchbook at `~/.claude/essence/sketchbook/`: your agent's running notes, one file per month, written one clock-stamped line at a time with `note`. The session-start hook tells your agent which parts of it to read.
- Optional: landscapes, strokes, brushes and a list of cabinets (the four kinds of files in the README), and the brush-rules check.
- Optional, off unless you turn it on: the re-read hook. It prints one landscape of action rules at session start, after a compaction, and when the context window passes 33 and 66 percent full.

### What it costs

- **Tokens at every session start.** Your agent reads the whole portrait into its context at every start and after every compaction. The template is 4338 bytes. A rough rule for English text is 4 bytes per token, so that is about 1,100 tokens. This is an estimate. It was not measured.
- **Tokens on every prompt.** The time line is about 25 tokens. The nudge adds about 100 tokens, and only when a conversation has grown past 6 MB, then every 3 MB.
- **Model use only if you select it.** Standalone synthesis uses the explicitly selected Claude Code runner and model; neither has a default. It runs only when the new part of the transcript holds at least 3 messages from you (`ESSENCE_MIN_MESSAGES`). Its input is bounded by the code: the transcript slice is at most 600000 bytes, and each landscape it opens at most 30000 bytes. It uses several turns with Read and Edit, so it reads some of that more than once. Its token use and its price were not measured. It is billed to the account your `claude` command logs in with.
- **No model for the checks.** The Stop check, the nudge, the time line and the brush-rules check are local scripts. They use no model and no network.
- **Disk.** A synthesis deletes its saved copies when it ends, unless a file could not be put back: then they stay in `~/.claude/essence/run/`. When it puts a file back, it leaves the version it replaced in `~/.claude/essence/rejected/<time>/`, or in `~/.claude/essence/run/` when that folder cannot be written. Nothing deletes it.

### Limits

- The hooks in this guide read Claude Code's transcript format and work only with Claude Code. [Essence in Trailcam](https://github.com/thesiclab/trailcam/blob/main/docs/trailcam/essence.md) uses a separate companion, not these hooks.
- It is tested on Linux. On macOS, do not rely on the synthesis: it uses GNU `stat -c` and a newer bash than macOS ships. The other hooks use only bash, Python, `awk` and `date` options that macOS also has, but that was read from the code, not tested.
- The install gives your agent a starter Identity. Change it until it fits you. The synthesis never does that for you.

## Before you start

You need each of these. Run the command beside it to check.

| You need                               | Check                                | What you should see                  |
| -------------------------------------- | ------------------------------------ | ------------------------------------ |
| Linux                                  | `uname -s`                           | `Linux`                              |
| Claude Code, logged in                 | `claude --version`                   | a version number and `(Claude Code)` |
| bash                                   | `bash --version`                     | `GNU bash`, version 4 or newer       |
| Python 3.8 or newer (tested with 3.12) | `python3 --version`                  | `Python 3.8` or higher               |
| jq                                     | `jq --version`                       | `jq-1.6` or newer                    |
| GNU stat                               | `stat --version`                     | `stat (GNU coreutils)`               |
| git                                    | `git --version`                      | a version number                     |
| Claude Code reads `~/.claude`          | `echo "${CLAUDE_CONFIG_DIR:-unset}"` | `unset`                              |

To check all of them at once, run this. It prints one line per missing tool, then `checked`:

```bash
for t in claude bash python3 jq git; do command -v "$t" >/dev/null || echo "missing: $t"; done; stat --version 2>/dev/null | grep -q GNU || echo "missing: GNU stat"; echo checked
```

To install a missing tool on Debian or Ubuntu, use `sudo apt install jq` (or the tool's package).

Essence uses `~/.claude` for its scripts and files. If `CLAUDE_CONFIG_DIR` is set, Claude Code reads its settings from another folder, and this guide does not cover that.

## Install

### The short path: the installer

The installer does steps 2, 3, 4, 6 and 7 below. It never overwrites a portrait, a `checks.json` or a broken `settings.json`. It backs up `settings.json` and any script it replaces. Do step 1 first, then look at what it would do:

```bash
./install.sh --dry-run --tz Europe/Berlin --person Alex --agent Robin
```

Use your own time zone (an IANA name), your name and the name of your agent. Each option is optional. The dry run prints `would:` lines and the change to `settings.json` as a diff. It changes nothing.

Then run it:

```bash
./install.sh --tz Europe/Berlin --person Alex --agent Robin
```

You should see a short beta notice, then `done:` lines, one per action, among them `started the sketchbook`, and at the end `Next: read the Identity in ~/.claude/essence/portrait.md`. A second run prints `same:` and `kept:` lines and changes nothing. To undo it, run `./install.sh --uninstall` (see Uninstall).

**One question before you run it for real: what may the sketchbook hold?** The sketchbook is your agent's running notes. It never holds a secret. Besides work, it can hold what you bring up about the rest of your life (health, money, family), or stay with work only. Pick one:

- work only: leave the option out, or add `--sketchbook-scope work`. This is the default.
- everything you bring up: add `--sketchbook-scope all`. Choose this when you use your agent for personal things too and the sketchbook stays on this machine.

The installer writes your answer as `ESSENCE_SKETCHBOOK_SCOPE` in the `env` block of `settings.json`. You can change it there later. [docs/sketchbook.md](sketchbook.md) has the rules.

The re-read hook stays off unless you add `--landscape-reread on`. See Optional: the re-read hook, below.

After the installer, go to step 5, then step 8. Step 9 is optional. To update the hooks after a `git pull`, run `./install.sh` again: it replaces only the scripts that changed, and keeps a backup of each.

### The manual path

Run every command from the repository folder unless a step says otherwise.

#### 1. Get the repository

This gets the hooks, the templates and the examples.

```bash
git clone https://github.com/thesiclab/essence.git
cd essence
```

You should see these folders, among others:

```bash
ls
```

```
AGENTS.md  CHANGELOG.md  CLAUDE.md  docs  examples  hooks  install.sh  LICENSE  README.md  studio  templates  tests
```

Undo: `cd ..` and `rm -rf essence`.

#### 2. Copy the hook scripts to where they run from

Claude Code runs the hooks from `~/.claude/scripts/`. Nothing runs from the clone, so a `git pull` changes nothing until you copy again. `essence-synthesize.sh` finds `essence-reduce.py` and `essence-scan.py` in its own folder, so keep the eight files together.

```bash
mkdir -p ~/.claude/scripts
cp hooks/session-start-verify.sh hooks/essence-synthesize.sh hooks/essence-reduce.py hooks/essence-scan.py hooks/essence-nudge.py hooks/essence-now.sh hooks/essence-check.py hooks/essence-brush-rules.py scripts/essence_pages.py ~/.claude/scripts/
chmod 700 ~/.claude/scripts/session-start-verify.sh ~/.claude/scripts/essence-* ~/.claude/scripts/essence_pages.py
```

You should see eight files, each with mode `-rwx------`:

```bash
ls -l ~/.claude/scripts/
```

Undo:

```bash
rm ~/.claude/scripts/session-start-verify.sh ~/.claude/scripts/essence-synthesize.sh ~/.claude/scripts/essence-reduce.py ~/.claude/scripts/essence-scan.py ~/.claude/scripts/essence-nudge.py ~/.claude/scripts/essence-now.sh ~/.claude/scripts/essence-check.py ~/.claude/scripts/essence-brush-rules.py ~/.claude/scripts/essence_pages.py
```

#### 3. Make the Essence folder

This folder holds the portrait and everything that grows from it. It is private, so only your user may open it.

```bash
mkdir -p ~/.claude/essence/landscapes ~/.claude/essence/strokes ~/.claude/essence/brushes
chmod 700 ~/.claude/essence
```

You should see `drwx------`:

```bash
ls -ld ~/.claude/essence
```

Undo, only while the folder is still empty: `rm -r ~/.claude/essence`.

Then start the sketchbook, your agent's running notes. Copy its two commands next to the hooks and make the first month:

```bash
cp scripts/note scripts/sketchbook-rotate ~/.claude/scripts/
chmod 700 ~/.claude/scripts/note ~/.claude/scripts/sketchbook-rotate
mkdir -p ~/.claude/essence/sketchbook && chmod 700 ~/.claude/essence/sketchbook
python3 ~/.claude/scripts/sketchbook-rotate --init
```

You should see `sketchbook: made .../sketchbook/current.md`. `current.md` is a symlink to this month's file, such as `2027-02.md`. Decide what the sketchbook may hold (see the question under the short path) and, in step 7, add `"ESSENCE_SKETCHBOOK_SCOPE": "work"` or `"all"` to the `env` block. Put `note` on your PATH so your agent can call it by name: `ln -s ~/.claude/scripts/note ~/.local/bin/note`.

Undo: `rm -r ~/.claude/essence/sketchbook ~/.claude/scripts/note ~/.claude/scripts/sketchbook-rotate`.

#### 4. Start the portrait from the template

This copies the starter Identity. The first command copies only if no portrait exists yet, so it never overwrites one.

```bash
[ -e ~/.claude/essence/portrait.md ] || cp templates/portrait.md ~/.claude/essence/portrait.md
chmod 600 ~/.claude/essence/portrait.md
```

You should see `1`, the number of section headings:

```bash
grep -c '^### ' ~/.claude/essence/portrait.md
```

Keep the heading exactly as it is. The session-start hook looks for `### 1. IDENTITY`. An older portrait with all eleven sections keeps working as it is.

Undo, only before you have written into it: `rm ~/.claude/essence/portrait.md`.

#### 5. Make the Identity your own

Section 1 is who your agent is, in the first person. The session-start hook prints it at every start, and the synthesis never edits it. Open the portrait in your editor:

```bash
"${EDITOR:-nano}" ~/.claude/essence/portrait.md
```

The starter works as it is. To change it, keep the heading and the name line, and write a few short lines. For example:

```
### 1. IDENTITY

**The user's name:** Alex

- I am Robin, the user's coding agent.
- I work in the user's repositories and say plainly when I do not know something.
- I ask before I change anything outside the task.
```

You can also change it with your agent in the first session. `examples/portrait-example.md` shows one for an invented agent.

You should see your lines:

```bash
sed -n '/^### 1\. /,/^### 2\. /p' ~/.claude/essence/portrait.md
```

Undo: copy the text back from `templates/portrait.md`.

#### 6. Copy the rules for the Stop check

The Stop check reads its rules from `~/.claude/essence/checks.json`. Without the file it has no rules and does nothing. The example has two rules: do not sign off before the person does, and do not write a recap.

```bash
[ -e ~/.claude/essence/checks.json ] || cp examples/checks-example.json ~/.claude/essence/checks.json
chmod 600 ~/.claude/essence/checks.json
```

You should see `sign-off` and `no-recap`:

```bash
jq -r '.rules[].id' ~/.claude/essence/checks.json
```

Undo: `rm ~/.claude/essence/checks.json`.

#### 7. Add the hook entries to settings.json

Claude Code starts a hook when its event happens, if `~/.claude/settings.json` names it. These are the entries to add, from `examples/settings-hooks.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup|compact",
        "hooks": [
          {
            "type": "command",
            "command": "bash ~/.claude/scripts/session-start-verify.sh"
          }
        ]
      }
    ],
    "PreCompact": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "bash ~/.claude/scripts/essence-synthesize.sh || true"
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "bash ~/.claude/scripts/essence-synthesize.sh || true"
          }
        ]
      }
    ],
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.claude/scripts/essence-nudge.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "ESSENCE_TZ=YOUR_TIME_ZONE bash ~/.claude/scripts/essence-now.sh",
            "timeout": 5
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.claude/scripts/essence-check.py",
            "timeout": 15
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Edit|Write|MultiEdit",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.claude/scripts/essence-brush-rules.py --hook",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

Your `settings.json` may already hold other settings and hooks. The commands below add these entries next to yours and keep everything else.

First, make sure the file exists. This writes an empty object only if there is no file:

```bash
[ -e ~/.claude/settings.json ] || echo '{}' > ~/.claude/settings.json
```

Check that the file is valid JSON before you change it. You should see `valid`:

```bash
jq empty ~/.claude/settings.json && echo valid
```

If you see a parse error instead, fix the file first. Troubleshooting has the steps.

Back up the file:

```bash
cp ~/.claude/settings.json ~/.claude/settings.json.bak-essence
```

Add the entries. Run this once:

```bash
jq --slurpfile block examples/settings-hooks.json '.hooks = (reduce ($block[0].hooks | keys[]) as $k ((.hooks // {}); .[$k] = ((.[$k] // []) + $block[0].hooks[$k])))' ~/.claude/settings.json.bak-essence > ~/.claude/settings.json
```

Set your time zone in the time hook. Replace `Europe/Berlin` with your IANA time zone name:

```bash
sed -i 's|ESSENCE_TZ=YOUR_TIME_ZONE |ESSENCE_TZ=Europe/Berlin |' ~/.claude/settings.json
```

To use the machine's time zone instead, replace it with nothing: `sed -i 's|ESSENCE_TZ=YOUR_TIME_ZONE ||' ~/.claude/settings.json`. If you leave the placeholder, the time line shows UTC under the wrong name `YOUR`.

Set the two names. The synthesis prompt and the session-start notes use them. Without them the text says "the person" and "the agent":

```bash
jq '.env.ESSENCE_PERSON = "Alex" | .env.ESSENCE_AGENT = "Robin"' ~/.claude/settings.json > ~/.claude/settings.json.new && mv ~/.claude/settings.json.new ~/.claude/settings.json
```

You should see `valid`, then `2`, then your time zone and your names:

```bash
jq empty ~/.claude/settings.json && echo valid
grep -c 'essence-synthesize.sh' ~/.claude/settings.json
grep -o 'ESSENCE_TZ=[^ ]*' ~/.claude/settings.json
jq -c '.env' ~/.claude/settings.json
```

If the count is `4`, the entries were added twice. Restore the backup and run the add command once.

Undo: `cp ~/.claude/settings.json.bak-essence ~/.claude/settings.json`.

#### 8. Check the files and their permissions

This step is for review. It changes nothing. Run it after the manual steps or after the installer.

```bash
stat -c '%A %n' ~/.claude/essence ~/.claude/essence/sketchbook ~/.claude/essence/portrait.md ~/.claude/essence/checks.json ~/.claude/scripts/*
```

You should see:

```
drwx------ ~/.claude/essence
drwx------ ~/.claude/essence/sketchbook
-rw------- ~/.claude/essence/portrait.md
-rw------- ~/.claude/essence/checks.json
-rwx------ ~/.claude/scripts/essence-brush-rules.py
-rwx------ ~/.claude/scripts/essence-check.py
-rwx------ ~/.claude/scripts/essence-now.sh
-rwx------ ~/.claude/scripts/essence-nudge.py
-rwx------ ~/.claude/scripts/essence-reduce.py
-rwx------ ~/.claude/scripts/essence-scan.py
-rwx------ ~/.claude/scripts/essence-synthesize.sh
-rwx------ ~/.claude/scripts/essence_pages.py
-rwx------ ~/.claude/scripts/note
-rwx------ ~/.claude/scripts/session-start-verify.sh
-rwx------ ~/.claude/scripts/sketchbook-rotate
```

`stat` prints the full path of your home folder where this shows `~`. Other scripts you keep in `~/.claude/scripts/` show up too.

Now run the session-start hook by hand. It is the same command Claude Code runs:

```bash
echo '{"source":"startup"}' | bash ~/.claude/scripts/session-start-verify.sh
```

You should see `## Essence Portrait`, your section 1, and a block that starts with `READ YOUR ENTIRE PORTRAIT NOW` and gives Read ranges such as `offset=1 limit=54`, then the list of your landscapes once you have any, then a `Sketchbook` block that names the parts of it to read and the scope.

#### 9. Optional: keep a local history

If `~/.claude/essence` is a git repository, each synthesis makes two commits: what changed by hand or in the session before the run, and what the run changed. That makes it easy to see and undo any change.

```bash
git -C ~/.claude/essence init
```

You should see `Initialized empty Git repository in .../.claude/essence/.git/`. Git may print a few `hint:` lines about the branch name first. They do no harm. Keep this history local. A real portrait holds private things, so never push it to a public remote.

Undo: `rm -rf ~/.claude/essence/.git`.

## Your first session

Start Claude Code in any project folder:

```bash
claude
```

Send a first message, such as `hello`. Before it replies, your agent should call Read on `~/.claude/essence/portrait.md` (one call per range the hook gave) and then say in one short line that the portrait is loaded. That line is the proof that the hook ran and the agent read the file.

Two more checks:

- Ask `What does section 1 of your portrait say?`. It should quote the lines you wrote.
- Ask `What time is it?`. It should answer from the `[Now: ...]` line, in your time zone.

The hook runs on a new session and after a compaction. It does not run when you resume a session (`claude --continue`, `claude --resume`) or after `/clear`, because the matcher in step 7 is `startup|compact`. Add `|resume|clear` to the matcher if you want it there too.

If the agent did not read the portrait:

1. Type `/hooks` in Claude Code. You should see the Essence hooks listed under SessionStart, PreCompact, SessionEnd, UserPromptSubmit, Stop and PostToolUse. If they are missing, Claude Code did not load your `settings.json`. Check it with `jq empty ~/.claude/settings.json`.
2. Run the hook by hand, as in step 8. If it prints an error, the error says what is wrong.
3. Start Claude Code with a hook log, then read the log after one message:

   ```bash
   claude --debug=hooks --debug-file /tmp/claude-hooks.log
   ```

   ```bash
   grep -i -A3 'SessionStart' /tmp/claude-hooks.log
   ```

4. See Troubleshooting below.

Session transcripts are in `~/.claude/projects/<folder>/<session-id>.jsonl`. The newest one is:

```bash
ls -t ~/.claude/projects/*/*.jsonl | head -1
```

## Your first synthesis

### When it runs

To enable standalone synthesis, set `ESSENCE_SYNTH_RUNNER` to `claude` and `ESSENCE_MODEL` to the model ID you choose in the `env` block of `~/.claude/settings.json`. Leave `ESSENCE_SYNTH_CMD` unset. Without a compatible selection the hook exits 4 before reading the transcript. Unset the runner to pause again. No fallback runner or model is chosen.

Once enabled, synthesis runs at a compaction (automatic, or when you type `/compact`) and when a session ends. The hook returns at once, and the work runs in the background. It skips the run when the new part of the transcript has fewer than 3 messages from you. A session of three or more real exchanges is enough for a first run.

What it does, in order:

1. It takes a lock, so only one synthesis runs at a time.
2. It cuts the part of the transcript that no earlier run has read down to a plain-text slice.
3. It saves copies of the portrait, the landscapes, the strokes, the brushes and `stories.md` until the run is checked. Without a landscape there is nothing to update, and the run stops.
4. It starts one `claude -p` run with only the Read and Edit tools, in `~/.claude/essence`, without your other hooks.
5. It checks the result. It puts the saved copies back if the portrait changed, or if an added line looks planted (an instruction, a secret, an unknown web address, hidden characters).
   A changed stroke, brush or `stories.md` is always put back.
6. It keeps every version it replaces in `~/.claude/essence/rejected/<time>/`, or in `~/.claude/essence/run/` when that folder cannot be written, in case you edited the file during the run. The log names each one.

### Run it once by hand

This lets you watch a run instead of waiting for a session to end. Pick the transcript of a session with at least 3 messages from you:

```bash
T=$(ls -t ~/.claude/projects/*/*.jsonl | head -1); echo "$T"
```

For a manual run, set the runner, your chosen model ID, and the two names in your shell (`settings.json` does not set them there):

```bash
export ESSENCE_SYNTH_RUNNER=claude
read -r -p "Synthesis model ID: " ESSENCE_MODEL
export ESSENCE_MODEL ESSENCE_PERSON=Alex ESSENCE_AGENT=Robin
```

First, a dry run. It runs the real model on a copy of the Essence folder in `/tmp`, prints the log, and changes nothing real:

```bash
bash ~/.claude/scripts/essence-synthesize.sh --transcript "$T" --dry
```

You should see, on the error stream:

```
Essence: DRY RUN on a copy in /tmp/essence-dry.XXXXXX (the real portrait is not touched)
Essence v3: run <time>, transcript <session>.jsonl bytes 0..<size>, {"end": ..., "person": 5, ...}, model <your model ID>, DRY RUN
<the model's summary: one line per edit, or "routine, no edits">
Essence: landscape changed: <name>.md
Essence: finished <time> (agent exit 0, verdict: ok)
```

The copy stays in `/tmp/essence-dry.XXXXXX`. Compare the landscapes, then remove it:

```bash
diff -r ~/.claude/essence/landscapes /tmp/essence-dry.XXXXXX/landscapes
rm -r /tmp/essence-dry.XXXXXX
```

Replace `XXXXXX` with the name the run printed.

Then the real run. `--wait` keeps it in the foreground and prints the log at the end:

```bash
bash ~/.claude/scripts/essence-synthesize.sh --transcript "$T" --wait
```

You should see the same lines without `DRY RUN`. A second run on the same transcript prints `Essence: only 0 new messages from Alex since the last run, skipping (need 3).` and exits with code 2, because the script remembers how far it read each transcript.

The real run is not free. See What it costs.

### What changes

After a run:

- Landscapes whose subject came up in the slice may have a few edited or added lines. The portrait never changes.
- `synthesis-status.json` says how the run ended.
- `synth-state.json` records how far each transcript was read.
- `last-synthesis.log` is the log of the last run.

### See what it did

```bash
cat ~/.claude/essence/last-synthesis.log
jq . ~/.claude/essence/synthesis-status.json
```

`verdict` is `ok` for a run that passed. Any other verdict names the reason it was rolled back, such as `the portrait was changed`. If you set up the local history in step 9, `git -C ~/.claude/essence log --stat` shows each run as a commit.

### Undo a run that passed

You need the local history from step 9. Restore the landscapes from the commit before the run. Git writes files with your default mode, so set them back to 600:

```bash
git -C ~/.claude/essence checkout HEAD~1 -- landscapes
chmod 600 ~/.claude/essence/landscapes/*.md
```

## Growing it

Each step below takes about five minutes. Each new file starts from a template. For each one there is an invented example in `examples/`.

### Add a landscape

A landscape is one area of work: what is true there now, on one short page. Details go on small cards in `cards/<name>.md`. When text is replaced, move the old text to `history/<name>.md` with the date.

Copy the template. Use a short name for the area:

```bash
cp templates/landscape.md ~/.claude/essence/landscapes/billing-service.md
```

Fill in the six parts. The `Triggers:` line near the top holds the words that should make your agent read it:

```
Triggers: billing, invoice, payments
```

You should see your landscape when you run `ls ~/.claude/essence/landscapes/`. To test it, start a new session and ask ten questions about the area. Your agent should answer from the landscape alone.

### Add a stroke

A stroke is one procedure: when to do it, the steps, the undo and the traps. The rule: write a stroke when you ask for the same procedure a second time. It names one landscape and one brush, and the synthesis never edits it.

```bash
cp templates/stroke.md ~/.claude/essence/strokes/deploy-staging.md
```

Fill in the parts. Write `none yet` under Shortcut until a tested script exists. Add a `- Stroke: deploy-staging (strokes/deploy-staging.md). Shortcut: none yet.` line to its landscape. `examples/stroke-example.md` shows one filled in.

### Add a brush

A brush is one ability: a login, a role, a token or a tool. The rule: a brush says what it can reach and what it cannot, and it never holds a secret value. It names only the vault (the cabinet) and the item (the drawer) where the secret lives.

```bash
cp templates/brush.md ~/.claude/essence/brushes/github-cli.md
```

Fill in the eight parts. Its check is one read-only command that proves the brush works and prints no secret, such as `gh auth status`. Add a line for it to `~/.claude/essence/brushes/INDEX.md`:

```bash
echo '- github-cli: the gh login, read and write on the team repositories. brushes/github-cli.md' >> ~/.claude/essence/brushes/INDEX.md
```

Then list it in each landscape that uses it, with a line such as `- Brush: github-cli (brushes/github-cli.md). Read and write on the team repositories.`. The synthesis never edits a brush.

### Add a cabinets entry

`cabinets.md` lists every password-manager vault your agent may open, never its contents. The rule: a secret goes into a cabinet before it goes anywhere else, and it never passes through the conversation.

```bash
[ -e ~/.claude/essence/cabinets.md ] || cp templates/cabinet.md ~/.claude/essence/cabinets.md
```

Fill in one `## Cabinet: NAME` section per vault: the helper command that reads one item, the vaults it may open, what it must never hold, where its own access token sits, and how you take the access away. `examples/cabinet-example.md` shows one filled in.

### Turn a rule that keeps failing into a check

A rule written in the portrait does not act at the moment it matters. If you have corrected the same thing three times, and it has a shape a program can see (a phrase, a command), give it a check. `docs/superego.md` explains the idea.

The repository's example is the rule "the person ends the session, not the agent". In `~/.claude/essence/checks.json` it is the rule `sign-off`:

- `break` is a regular expression for what a reply must not say, such as `sleep well`.
- `fine_if_person_said` is a regular expression for your own last message. If it matches (you said goodnight first), the reply is fine.
- `reason` is what your agent is told when it is caught. `{hit}` becomes the words that broke the rule.

Text inside quotes, code, tables and italics does not count, so your agent can still talk about a phrase.

To add your own rule, add one object to the `rules` list, with an `id`, a `break` pattern and a `reason`. Check that the file is still valid:

```bash
jq -r '.rules[].id' ~/.claude/essence/checks.json
```

Test the rule by hand. This feeds the Stop hook the same JSON Claude Code sends: the finished reply and the path of a transcript whose last message from you is `thanks`:

```bash
printf '%s\n' '{"type":"user","message":{"content":"thanks"}}' > /tmp/essence-check-test.jsonl
echo '{"last_assistant_message":"All done. Sleep well.","transcript_path":"/tmp/essence-check-test.jsonl"}' | python3 ~/.claude/scripts/essence-check.py
```

You should see:

```
{"decision": "block", "reason": "[Essence check: sign-off] You signed off ('Sleep well') and the person did not say goodbye. The person ends the session. Say in one short line that the check caught you, and stay: answer what they said."}
```

In a session, Claude Code shows that reason to your agent and does not let the turn end. Your agent has to answer for it in the same turn. The check blocks at most once per turn and never blocks when it fails. Each catch is counted in `~/.claude/essence/check-count.json`. A rule that never fires can go. Remove the test file with `rm /tmp/essence-check-test.jsonl`.

### Optional: rules that ride on a brush

`hooks/essence-brush-rules.py` checks that a landscape which mentions a platform lists one of that platform's brushes. It does nothing until `~/.claude/essence/brush-rules.json` exists. `examples/brush-rules-example.json` describes an invented platform. Do not copy it as it is: write your own rule for a real platform first.

Once the rules file exists, every landscape needs a Brushes line, or the check reports it. A landscape that uses no brush can say so:

```
- Brushes (~/.claude/essence/brushes/): none
```

To check everything at once:

```bash
python3 ~/.claude/scripts/essence-brush-rules.py --all
```

Exit code 0 and no output means clean. Each problem prints one line, and the exit code is 1. Without a rules file, it prints `broken rules file: rules file .../brush-rules.json does not exist` and exits with code 2. The hook stays silent in that case.

## Optional: the studio

The studio wakes the model a few times a night with no task. It is a separate script with its own timer, not a hook, and it is off until you install it. It needs Python 3.12. [docs/studio.md](studio.md) has the full explanation, the safety shape and every config key.

The first three commands, after you write the config file that docs/studio.md describes:

```bash
cp -r studio ~/.claude/scripts/studio
PYTHONPATH=~/.claude/scripts python3 -P -m studio config check
PYTHONPATH=~/.claude/scripts python3 -P -m studio wake --dry-run
```

The dry run uses no model, writes nothing and fetches nothing. Real wake-ups and `studio measure` need an explicit `model.runner` and `model.name`. Once you select them, run `studio measure` to set token limits before enabling the timer.

## Optional: the re-read hook

A rule read at session start fades over a long session. The re-read hook prints one landscape, the person's action rules, at session start, after a compaction, and the first time the context window passes 33 and 66 percent full. It is off until you turn it on. [docs/reread.md](reread.md) has the full explanation, the settings and the hook entries.

Write the landscape first, at `~/.claude/essence/landscapes/action-rules.md`, or set `ESSENCE_REREAD_FILE` in the `env` block to the landscape you have. Then:

```bash
./install.sh --landscape-reread on --dry-run
./install.sh --landscape-reread on
```

You should see `re-read: on` and `models seen past 200k context:` with a list or `none`. Start a new session: the first context it gets begins with `[Landscape re-read] Session start`. A later `./install.sh` without the option keeps it on.

Undo:

```bash
./install.sh --landscape-reread off
```

You should see `re-read: off`. Your other hooks stay.

## Optional: the sketchbook's monthly rotation

The sketchbook starts a new file each month, with the open items of the old month carried to the top of the new one. `sketchbook-rotate` does it, from a daily user timer that does nothing unless the month changed. Look first:

```bash
python3 ~/.claude/scripts/sketchbook-rotate --dry-run
```

You should see `sketchbook: already on YYYY-MM.md, nothing to rotate`. [docs/sketchbook.md](sketchbook.md) has the two unit files and the commands to turn the timer on. Without the timer the sketchbook still works; it just stays in one file until you run the rotation yourself.

## Troubleshooting

### A hook does not fire

Symptom: the agent does not mention the portrait, or there is no `[Now: ...]` line.

Check:

1. Type `/hooks` in Claude Code. The Essence hooks should be listed.
2. Print the command Claude Code runs for the session start, then run it the same way:

   ```bash
   jq -r '.hooks.SessionStart[].hooks[].command' ~/.claude/settings.json
   echo '{"source":"startup"}' | bash -c "$(jq -r '.hooks.SessionStart[].hooks[].command' ~/.claude/settings.json)"
   ```

   If a script is missing, you see `bash: .../.claude/scripts/session-start-verify.sh: No such file or directory` and exit code 127.

3. Check that the portrait exists: `ls -l ~/.claude/essence/portrait.md`. Without a portrait, the session-start hook prints nothing on purpose.

Fix: copy the scripts again (install step 2, or run `./install.sh`). If `/hooks` lists nothing, check `settings.json` (below). Restart Claude Code after you change `settings.json`.

### The portrait is too large for one read

Symptom: the session start shows `THE PORTRAIT IS LONG`, or the agent says the file is too large to read, or it reads only part of it.

Check:

```bash
wc -c ~/.claude/essence/portrait.md
echo '{"source":"startup"}' | bash ~/.claude/scripts/session-start-verify.sh | grep 'Read calls'
```

The hook splits the portrait into ranges of about 55 KB each, because one Read call is capped. A portrait of 161 KB gives three ranges, such as `offset=1 limit=739; offset=740 limit=700; offset=1440 limit=666`. The agent must make every one of those calls.

Fix: if the agent read only one range, tell it to read all of them. The warning starts at 90 percent of `ESSENCE_PORTRAIT_MAX` (144000 bytes). Shorten it by hand: remove duplicate lines, and move facts about one area of work to its landscape. Keep one fact per line. A very long single line can still be too large for one read.

### The synthesis changes nothing

Symptom: no landscape changes after a session. The portrait never changes, that is expected.

If the hook says `synthesis paused` (exit 4), it has not read the transcript or written a log. Check the two synthesis settings under **When it runs**.

Check the log and the status:

```bash
cat ~/.claude/essence/last-synthesis.log
jq . ~/.claude/essence/synthesis-status.json
```

Then match what you see:

| What you see                                     | Cause                                                              | Fix                                                                                                         |
| ------------------------------------------------ | ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------- |
| `only N new messages from ... skipping (need 3)` | Fewer than 3 new messages from you since the last run.             | Nothing to fix. The next long session triggers a run. Lower `ESSENCE_MIN_MESSAGES` to change the threshold. |
| `claude: command not found` and `agent exit 127` | The hook could not find the `claude` command on its PATH.          | Make sure `command -v claude` works in the shell you start Claude Code from.                                |
| `agent exit` other than 0                        | The model run failed, for example a login or quota error.          | Check your selected model ID and the runner’s login.                                                          |
| `RUN REJECTED (...)`                             | The supervisor rolled the run back. The reason is in the brackets. | Nothing was lost. Read the reason. If you edited a file during the run, your version is in `rejected/<time>/`, or in `run/` when that folder cannot be written. The log names it. If the log says a file could not be put back, it also names the copy from before the run.                 |
| `a synthesis is already running, skipping.`      | Another run holds the lock.                                        | Wait for it. A lock whose process has ended is removed by the next run.                                     |
| `verdict: ok` and no `landscape changed` line    | The model found nothing that should change the next session.       | Nothing to fix. A routine session makes no edits.                                                           |
| `no landscape in ... to update, skipping`        | There is no landscape yet.                                         | Add one (see Growing it).                                                                                   |
| `no transcript to read`                          | The hook got no transcript path.                                   | Run it by hand with `--transcript` (see Your first synthesis).                                              |

A run that stopped in the middle can leave files in `~/.claude/essence/run/` and a lock file, `~/.claude/essence/.synthesis-running`. The files in `run/` hold parts of your conversation. Look through all of them first, and move what you want to keep somewhere else: a file there can hold your own edit or the only copy of an older version, and the log only tells you about the last run. This command removes both, but only when the process named in the lock has ended. Otherwise it prints `a synthesis is running; wait for it`:

```bash
if kill -0 "$(cat ~/.claude/essence/.synthesis-running 2>/dev/null)" 2>/dev/null; then echo "a synthesis is running; wait for it"; else rm -f ~/.claude/essence/.synthesis-running; rm -rf ~/.claude/essence/run/*; echo cleaned; fi
```

### A broken settings.json

Symptom: Claude Code reports a problem with your settings when it starts, and no Essence hook runs. `./install.sh` stops with `settings.json is not valid JSON` and changes nothing.

Check: `jq empty ~/.claude/settings.json` prints the line and column of the first error, such as `jq: parse error: Expected value before ',' at line 46, column 14`.

Fix: open the file and fix the error at the line `jq` names. A common cause is a comma after the last item of a list or an object, or a comma before the first one. Run `jq empty ~/.claude/settings.json` again until it prints nothing.

If you would rather go back, list the backups, newest first:

```bash
ls -t ~/.claude/settings.json.bak*
```

`settings.json.bak-essence` is the copy from before step 7, and the installer's copies are named `settings.json.bak-<time>`. A backup from before the install has no Essence entries. After you restore it, do step 7 again, or run `./install.sh`:

```bash
cp ~/.claude/settings.json.bak-essence ~/.claude/settings.json
```

### A missing tool

Symptom and fix, per tool:

- **jq missing.** `./install.sh` stops with `missing: jq`. The manual merge in step 7 prints `jq: command not found`. The hooks still run, but without jq the session start skips its status notes. Install jq.
- **macOS.** The synthesis is not tested there. It checks the size of a changed landscape with GNU `stat -c`, which macOS does not have, and it needs a newer bash than macOS ships.
- **python3 missing.** Every Python hook fails with `python3: command not found` (exit code 127), and the synthesis cannot cut the transcript. The hook log from Your first session shows the error. Install Python 3.
- **claude missing from the hook's PATH.** See the synthesis table above.

The check in Before you start finds all of these at once.

## Uninstall

This removes the hooks and the scripts and leaves your own files in `~/.claude/essence/` in place.

### The short path

From the repository folder:

```bash
./install.sh --uninstall --dry-run
./install.sh --uninstall
```

You should see a backup line for `settings.json`, `done:  wrote ~/.claude/settings.json`, one `removed` line per script, and `kept:  ~/.claude/essence`. Your other hooks and settings stay.

### The manual path

1. Back up `settings.json`:

   ```bash
   cp ~/.claude/settings.json ~/.claude/settings.json.bak-uninstall
   ```

2. Remove every hook entry that runs an Essence script, the two name settings and the sketchbook scope. Your other hooks stay:

   ```bash
   jq 'def essence: (.command // "") | test("\\.claude/scripts/(session-start-verify\\.sh|essence-[A-Za-z-]+\\.(sh|py))"); if .hooks then .hooks |= (with_entries(.value |= (map(.hooks |= map(select(essence | not))) | map(select((.hooks | length) > 0)))) | with_entries(select((.value | length) > 0))) else . end | if .hooks == {} then del(.hooks) else . end | if .env then .env |= del(.ESSENCE_PERSON, .ESSENCE_AGENT, .ESSENCE_SKETCHBOOK_SCOPE) else . end | if .env == {} then del(.env) else . end' ~/.claude/settings.json.bak-uninstall > ~/.claude/settings.json
   ```

3. Check that no Essence entry is left. You should see `0`:

   ```bash
   grep -c 'essence' ~/.claude/settings.json
   ```

4. Remove the scripts:

   ```bash
   rm ~/.claude/scripts/session-start-verify.sh ~/.claude/scripts/essence-synthesize.sh ~/.claude/scripts/essence-reduce.py ~/.claude/scripts/essence-scan.py ~/.claude/scripts/essence-nudge.py ~/.claude/scripts/essence-now.sh ~/.claude/scripts/essence-check.py ~/.claude/scripts/essence-brush-rules.py ~/.claude/scripts/essence_pages.py ~/.claude/scripts/note ~/.claude/scripts/sketchbook-rotate
   rm -f ~/.claude/scripts/essence-reread.py
   ```

   The second line removes the optional re-read hook, which the installer copies too.

5. If you installed the studio, follow Undo in [docs/studio.md](studio.md). If you turned on the sketchbook timer, follow Undo in [docs/sketchbook.md](sketchbook.md).

6. If `~/.claude/scripts/` is now empty, remove it: `rmdir ~/.claude/scripts`. `rmdir` refuses a folder that still holds files.

Restart Claude Code. `/hooks` should list no Essence hooks.

### What is left, and how to remove it

`~/.claude/essence/` stays: the portrait, the landscapes, the strokes, the brushes, the sketchbook, `checks.json`, the saved copies and the logs. The backups `settings.json.bak-*` stay in `~/.claude/`.

To remove your Essence files too, make an archive first, then delete the folder:

```bash
tar -czf ~/essence-backup.tar.gz -C ~/.claude essence
rm -rf ~/.claude/essence
```

This cannot be undone without the archive.
