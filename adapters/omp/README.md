# Essence hook adapter for OMP

`essence-hooks.ts` is one extension for `@oh-my-pi/pi-coding-agent`. It runs the same command hooks as Claude Code. See [installation and configuration](../../docs/omp.md) and [an example settings file](hooks.example.json). The target API is OMP 19.2.1.

## Claude Code parity

| Feature | Status | OMP mapping and limits |
| --- | --- | --- |
| Command hooks | Supported | Bash in the session `cwd`, with one JSON object on stdin. Shell expansion works. `CLAUDE_PROJECT_DIR` is set to `cwd`. Hook groups use the `settings.json` `hooks` format. |
| Matchers and multiple hooks | Supported | Case-sensitive names, name lists such as `Edit\|Write`, JavaScript regex, `*`, and an omitted or empty matcher. Tool names match the translated names below; lifecycle events match the supplied source, trigger, or reason. Prompt and Stop hooks have no matcher value. Matching commands run concurrently. Their results are combined in configuration order. |
| `timeout`, exit codes | Partial | `timeout` is in seconds. The adapter caps each command at 29 seconds, or 1.8 seconds at shutdown, to fit OMP's deadlines. It kills the command's process group on expiry and ignores its output. Exit `0` reads stdout, exit `2` uses stderr, and other failures have no effect. A timeout is recorded as `124`. |
| `SessionStart` | Supported | `session_start` and `session_switch`, plus successful compaction. `source` is `startup`, `resume`, or `compact`; `model` is the OMP model ID when available. Plain stdout or JSON `additionalContext` becomes a hidden OMP context message. This does not start a turn. |
| `UserPromptSubmit` | Partial | `input` in OMP's interactive and RPC modes. Plain stdout or JSON `additionalContext` goes before `prompt` in a system-reminder wrapper. Exit `2` or `decision: "block"` consumes the input and notifies the user. Print mode and other paths that do not emit `input` are not intercepted. Images remain in OMP, not in hook stdin. |
| `PreToolUse` | Partial | `tool_call`. Exit `2`, `decision: "block"`, or `permissionDecision: "deny"` refuses the call with a reason. `ask` uses OMP's approval dialog when available and otherwise refuses the call. `allow` does not bypass OMP's own approval gate. JSON `additionalContext` reaches the model. Input rewrites are not supported. |
| `PostToolUse` | Partial | `tool_result`. Exit `2` or `decision: "block"` sends the reason as a follow-up message. The completed tool call is not undone. JSON `additionalContext` goes to the next model request. `tool_response` is OMP's `{content, details, isError}` because Claude's tool outputs are tool-specific. OMP does not expose a distinct Claude-style failure event. |
| `Stop` | Partial | Terminal `agent_end` only (`willContinue` is not true). Exit `2` or `decision: "block"` sends one model-triggering follow-up after the answer is shown. Stop hooks run on that settle too with `stop_hook_active: true`, but cannot trigger another correction. `last_assistant_message` contains the last assistant message's visible text blocks. |
| `PreCompact` | Supported | `auto_compaction_start` for automatic compaction, `session_before_compact` for manual compaction, with a post-commit `session_compact` fallback if no pre-event arrived. OMP exposes manual instructions when provided and no automatic instructions. Exit `2` is a notice, not a veto. |
| `SessionEnd` | Partial | `session_shutdown`. OMP gives no shutdown reason, so the adapter uses `other`. A session switch or an abrupt kill does not run `SessionEnd`. Exit `2` is a notice, not a veto. |
| `session_id`, `cwd`, `hook_event_name`, `transcript_path` | Partial | Session identity and working directory come from OMP. The transcript path points to a private Claude-shaped projection, not the native file. It is omitted before a local session file exists, in `--no-session`, or when the projection cannot be written. |
| Tool names and inputs | Partial | OMP's `bash`, `edit`, `glob`, `grep`, `read`, and `write` become `Bash`, `Edit`, `Glob`, `Grep`, `Read`, and `Write`. Other tool names pass through. Local read/edit/write arguments add `file_path` when OMP exposes `path`. Multi-file hashline edits have `paths` before execution and one `PostToolUse` payload per distinct target. OMP's `toolCallId` becomes `tool_use_id`. Other arguments keep OMP's shape. |
| Other hook settings, events, and outputs | Unsupported | No project or managed policy merge, plugin token expansion, `permission_mode`, `agent_id`, `agent_type`, Claude environment files, other events, HTTP/prompt/agent hooks, `if`, `once`, background hook declarations, other shells, tool output replacement, or universal output fields such as `continue`, `systemMessage` and `suppressOutput`. `disableAllHooks: true` in the selected file disables the adapter's commands. |

## Transcript and diagnostics

The sidecar `<session-file>.essence-hooks` is text JSONL with mode `0600`. The existing nudge, re-read, Stop, and synthesis scripts use Claude-shaped records and byte offsets. The adapter appends text messages, tool calls, text results, usage, and compaction markers in the branch order it observes. It omits reasoning, images, OMP custom context messages, and side-agent transcripts. A rewind does not remove already projected entries: the sidecar is a history of observed branches, not an export of the current branch. Keep it as private as the OMP session and remove it when removing that session. Do not open the same persistent session for writing in more than one OMP process.

Adapter diagnostics contain only a hook label (the group and hook positions), event, exit code, and elapsed time. They do not contain commands, stdin, stdout, stderr, or paths. Intended hook context and block reasons still go to the model or the user's UI as listed above. Only use a trusted settings file and scripts.

## Test

From the repository root, run `bun test adapters/omp`. No OMP process, model connection, or package download is needed for the fixture tests. They require Bun, Bash, and Python 3.
