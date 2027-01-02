# Run Essence in oh-my-pi

One extension connects OMP to the unchanged Essence hooks. It reads Claude Code's `settings.json` hook format. The adapter targets `@oh-my-pi/pi-coding-agent` 19.2.1 on systems with Bash.

## Trailcam's bundled adapter

Trailcam 1.0.2 looks for `@thesiclab/essence@3.7.0` alongside its own package. It runs `bash install.sh --harness trailcam --bundled-adapter` from that companion. It does not need a second extension. Setup uses `~/.trailcam/`, not Claude Code settings. Repeat setup preserves edited scripts, settings, portrait and sketches. `TRAILCAM_NO_ESSENCE=1` disables this integration without deleting files.

This legacy mode needs Linux, Python 3.9 or newer, Bash and the tools used by the hooks. Automatic synthesis is disabled. Setup disconnects `PreCompact` and `SessionEnd` and keeps previously configured entries under `disabledSynthesisHooks`. Saved runner, model, and custom command values from `env` are retained only as data under `disabledSynthesisSelections`, never run. No runner setting enables bundled synthesis. This does not change Claude Code's separate installation.

`PI_CONFIG_DIR` can be absolute or relative to your home. Bundled memory must stay inside its `essence/` folder. Use the installed `scripts/note` and `scripts/sketchbook-rotate` commands for this store. They use the time zone saved by `--tz`, even outside a hook.

## Install

1. If you already use Essence in Claude Code, keep the installed scripts, memory files, and settings. Otherwise, follow the [Essence setup](setup.md) or use `./install.sh` from this checkout. The installer puts the hook scripts in `~/.claude/scripts/` and writes the hook entries to `~/.claude/settings.json`. Standalone synthesis is paused unless you explicitly choose `ESSENCE_SYNTH_RUNNER=claude` and set `ESSENCE_MODEL`. OMP does not supply a runner or model. If you do not want to use Claude Code for synthesis, omit the synthesis commands from `PreCompact` and `SessionEnd` in the settings file that OMP reads.
2. Try the extension for one session from this checkout:

   ```bash
   omp --extension ./adapters/omp/essence-hooks.ts
   ```

3. To load it on every launch, copy just the extension into OMP's default user extension directory. Use `.omp/extensions/` in the project instead to limit it to that project. Do not install both copies.

   ```bash
   mkdir -p ~/.omp/agent/extensions
   cp adapters/omp/essence-hooks.ts ~/.omp/agent/extensions/
   ```

   For a custom OMP agent directory or profile, use its `extensions/` subdirectory. Restart OMP after installing or changing hook settings. Type a normal prompt and check that the response follows the portrait. The time hook should give the model the current time in that turn.

## Configure

The extension reads one trusted JSON file. Selection order:

1. `--essence-hooks-file PATH` on the OMP command line.
2. `ESSENCE_HOOKS_FILE` in the environment.
3. `~/.claude/settings.json`.

A relative path starts at the session's working directory. A leading `~/` expands to the home directory. OMP itself does not load the Claude hooks from that file. Do not register the same commands as native OMP hooks as well.

For a separate OMP configuration, copy [hooks.example.json](../adapters/omp/hooks.example.json) to a private file. It assumes the Essence scripts are already installed. Change the time zone if needed and point OMP at it:

```bash
mkdir -p ~/.omp/agent
cp adapters/omp/hooks.example.json ~/.omp/agent/essence-hooks.json
ESSENCE_HOOKS_FILE="$HOME/.omp/agent/essence-hooks.json" omp
```

Use the normal Essence environment variables to configure the scripts, including `ESSENCE_DIR`. The adapter does not write to either harness's settings. Check the [parity table](../adapters/omp/README.md#claude-code-parity) for timeout limits, transcript handling, and unsupported Claude Code options. In particular, use a persistent OMP session if you need the transcript-based hooks.

## What a Stop correction looks like

In Claude Code, the Stop check can ask the agent to correct a reply before the turn ends. In OMP, **the original reply is already shown**. The extension posts the reason and starts a follow-up turn to correct it. OMP cannot withdraw the original reply. A correction does not start a second correction turn.

## Remove

Remove `essence-hooks.ts` from the OMP extension directory, or stop passing `--extension`. Unset `ESSENCE_HOOKS_FILE` if you set it for this adapter. The Essence scripts and memory are unchanged. Delete any `.essence-hooks` sidecars when deleting their OMP session files.
