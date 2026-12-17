// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Essence contributors. See LICENSE.
import type { ExtensionAPI, ExtensionContext } from "@oh-my-pi/pi-coding-agent/extensibility/extensions";
import type { SessionEntry } from "@oh-my-pi/pi-coding-agent/session/session-entries";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { closeSync, constants, existsSync, fstatSync, openSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { resolve } from "node:path";

const events = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "PreCompact", "SessionEnd"] as const;
type HookEvent = (typeof events)[number];
type Fields = Record<string, unknown>;
type Hooks = Map<HookEvent, Command[]>;
type Command = { name: string; command: string; timeoutMs: number; matches?: RegExp };
type CommandResult = { exitCode: number | null; stdout: string; stderr: string };
type Outcome = { reason?: string; ask?: string; context?: string };
type TranscriptRow = { uuid: string; timestamp: string; type: "user" | "assistant"; message: Fields; isCompactSummary?: boolean };
const configFlag = "essence-hooks-file";
const stopMessageType = "essence-hooks:stop";
const toolNames: Record<string, string> = {
  bash: "Bash", edit: "Edit", glob: "Glob", grep: "Grep", read: "Read", write: "Write",
};

function claudeToolName(name: string) {
  return Object.hasOwn(toolNames, name) ? toolNames[name] : name;
}

function fields(value: unknown): Fields {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Fields : {};
}

function text(value: unknown): string | undefined {
  return typeof value === "string" ? value.trim() || undefined : undefined;
}

function loadHooks(raw: unknown): Hooks {
  const config = fields(raw);
  const hooks: Hooks = new Map();
  if (config.disableAllHooks === true) return hooks;
  const groups = fields(config.hooks);
  for (const event of events) {
    const list = groups[event];
    if (!Array.isArray(list)) continue;
    const commands: Command[] = [];
    for (const [groupIndex, item] of list.entries()) {
      const group = fields(item);
      if (!Array.isArray(group.hooks)) continue;
      let matches: RegExp | undefined;
      const matcher = text(group.matcher);
      try {
        if (matcher && matcher !== "*") {
          const literalList = /^[\w-]+(?:\|[\w-]+)*$/.test(matcher);
          matches = new RegExp(literalList ? `^(?:${matcher})$` : matcher);
        }
      } catch {
        continue;
      }
      for (const [hookIndex, item] of group.hooks.entries()) {
        const entry = fields(item);
        const { type, command, timeout, shell } = entry;
        if (type !== "command" || typeof command !== "string" || !command.trim()) continue;
        if (entry.async || entry.asyncRewake || entry.once || entry.if || (shell && shell !== "bash")) continue;
        commands.push({
          name: `hook-${groupIndex + 1}.${hookIndex + 1}`,
          command,
          timeoutMs: typeof timeout === "number" && Number.isFinite(timeout) && timeout > 0 ? timeout * 1000 : Infinity,
          matches,
        });
      }
    }
    if (commands.length) hooks.set(event, commands);
  }
  return hooks;
}

// Leave room for OMP's handler deadlines (30s normally, 2s at shutdown in 19.2.1).
function runCommand(hook: Command, event: HookEvent, cwd: string, input: string, signal?: AbortSignal): Promise<CommandResult> {
  const failed = { exitCode: null, stdout: "", stderr: "" };
  if (signal?.aborted) return Promise.resolve(failed);
  const timeoutMs = Math.min(hook.timeoutMs, event === "SessionEnd" ? 1800 : 29_000);
  let child: ChildProcessWithoutNullStreams;
  try {
    child = spawn("bash", ["-c", hook.command], {
      cwd,
      env: { ...process.env, CLAUDE_PROJECT_DIR: cwd },
      detached: true,
      stdio: ["pipe", "pipe", "pipe"],
    });
  } catch {
    return Promise.resolve(failed);
  }
  const { promise, resolve } = Promise.withResolvers<CommandResult>();
  let stdout = "", stderr = "", settled = false;
  function finish(exitCode: number | null, discard = false) {
    if (settled) return;
    settled = true;
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
    resolve({ exitCode, stdout: discard ? "" : stdout.trim(), stderr: discard ? "" : stderr.trim() });
  }
  function kill(exitCode: number | null) {
    if (child.pid !== undefined) {
      try { process.kill(-child.pid, "SIGKILL"); } catch { /* already gone */ }
    }
    child.stdin.destroy();
    child.stdout.destroy();
    child.stderr.destroy();
    finish(exitCode, true);
  }
  const abort = () => kill(null);
  const timer = setTimeout(() => kill(124), timeoutMs);
  signal?.addEventListener("abort", abort, { once: true });
  child.once("error", () => finish(null, true));
  child.once("close", code => finish(code));
  child.stdout.setEncoding("utf8").on("data", (chunk: string) => { stdout += chunk; });
  child.stderr.setEncoding("utf8").on("data", (chunk: string) => { stderr += chunk; });
  child.stdin.on("error", () => { /* a hook need not read stdin */ });
  child.stdin.end(input);
  return promise;
}

function interpret(event: HookEvent, result: CommandResult): Outcome {
  if (result.exitCode === 2) return { reason: result.stderr || `${event} hook exited with code 2.` };
  if (result.exitCode !== 0 || !result.stdout) return {};
  let json: Fields;
  try {
    json = fields(JSON.parse(result.stdout));
  } catch {
    return event === "SessionStart" || event === "UserPromptSubmit" ? { context: result.stdout } : {};
  }
  const specific = fields(json.hookSpecificOutput);
  const permission = event === "PreToolUse" ? specific.permissionDecision ?? json.permissionDecision : undefined;
  const reason = text(specific.permissionDecisionReason) ?? text(json.permissionDecisionReason) ?? text(json.reason);
  if (json.decision === "block" || permission === "deny") return { reason: reason ?? `${event} hook blocked.` };
  return {
    ask: permission === "ask" ? reason ?? "PreToolUse hook requires approval." : undefined,
    context: text(specific.additionalContext) ?? text(json.additionalContext),
  };
}

function toolInput(name: string, input: object) {
  const args = fields(input);
  if ((name === "edit" || name === "read" || name === "write") && typeof args.path === "string") {
    return { ...args, file_path: args.path };
  }
  return args;
}

function textBlocks(content: unknown) {
  return Array.isArray(content) ? content.flatMap(block =>
    block?.type === "text" && typeof block.text === "string" ? [{ type: "text", text: block.text }] : []) : [];
}

function projectEntry(entry: SessionEntry): TranscriptRow | undefined {
  const base = { uuid: entry.id, timestamp: entry.timestamp };
  if (entry.type === "compaction") return { ...base, type: "user", isCompactSummary: true, message: { content: "" } };
  if (entry.type !== "message") return;
  const msg = entry.message;
  switch (msg.role) {
    case "user":
      return { ...base, type: "user", message: { content: typeof msg.content === "string" ? msg.content : textBlocks(msg.content) } };
    case "assistant":
      return { ...base, type: "assistant", message: {
        content: msg.content.flatMap<Fields>(block => {
          if (block.type === "text") return [{ type: "text", text: block.text }];
          if (block.type === "toolCall") return [{
            type: "tool_use", id: block.id, name: claudeToolName(block.name),
            input: toolInput(block.name, block.arguments),
          }];
          return [];
        }),
        model: msg.model,
        usage: { input_tokens: msg.usage.input, cache_read_input_tokens: msg.usage.cacheRead, cache_creation_input_tokens: msg.usage.cacheWrite },
      } };
    case "toolResult":
      return { ...base, type: "user", message: { content: [{
        type: "tool_result", tool_use_id: msg.toolCallId, content: textBlocks(msg.content), is_error: msg.isError,
      }] } };
  }
}

// The readers in hooks/ look for Claude JSONL records and keep byte offsets. The native
// session file is neither that format nor append-only across every kind of compaction.
function transcriptProjection() {
  let previous: { path: string; inode: number; size: number; seen: Set<string> } | undefined;
  return (manager: ExtensionContext["sessionManager"]) => {
    const nativeFile = manager.getSessionFile();
    if (!nativeFile || !existsSync(nativeFile)) return;
    const path = `${nativeFile}.essence-hooks`;
    let fd: number | undefined;
    try {
      fd = openSync(path, constants.O_RDWR | constants.O_APPEND | constants.O_CREAT | constants.O_NOFOLLOW | constants.O_NONBLOCK, 0o600);
      const stat = fstatSync(fd);
      if (!stat.isFile() || (stat.mode & 0o077) !== 0) return;
      if (previous?.path !== path || previous.inode !== stat.ino || previous.size !== stat.size) {
        const seen = new Set<string>();
        const data = readFileSync(fd, "utf8");
        if (data && !data.endsWith("\n")) return;
        for (const line of data.split("\n")) {
          if (line) seen.add(JSON.parse(line).uuid);
        }
        previous = { path, inode: stat.ino, size: stat.size, seen };
      }
      const { seen } = previous;
      const branch = manager.getBranch();
      const added: TranscriptRow[] = [];
      for (let i = branch.length - 1; i >= 0; i--) {
        const entry = branch[i];
        if (seen.has(entry.id)) break; // the ancestors of an already projected entry were scanned with it
        const row = projectEntry(entry);
        if (row) added.push(row);
      }
      if (added.length) {
        const data = added.reverse().map(row => JSON.stringify(row) + "\n").join("");
        writeFileSync(fd, data);
        previous.size += Buffer.byteLength(data);
        for (const row of added) seen.add(row.uuid);
      }
      return path;
    } catch {
      previous = undefined;
      return;
    } finally {
      if (fd !== undefined) closeSync(fd);
    }
  };
}

export default function essenceHooks(pi: ExtensionAPI) {
  pi.registerFlag(configFlag, { type: "string", description: "Claude Code settings JSON to use for Essence hooks" });
  const transcript = transcriptProjection();
  let hooks: Hooks | undefined;
  let state: { id: string; automatic: boolean; refreshed: boolean; manual?: AbortSignal; stopPending: boolean } | undefined;

  function session(ctx: ExtensionContext) {
    const id = ctx.sessionManager.getSessionId();
    if (state?.id !== id) state = { id, automatic: false, refreshed: false, stopPending: false };
    return state;
  }

  function config(cwd: string) {
    if (hooks) return hooks;
    const explicit = text(pi.getFlag(configFlag)) ?? process.env.ESSENCE_HOOKS_FILE;
    const path = resolve(cwd, (explicit || "~/.claude/settings.json").replace(/^~\//, `${homedir()}/`));
    const start = performance.now();
    try {
      return hooks = loadHooks(JSON.parse(readFileSync(path, "utf8")));
    } catch (error) {
      if (explicit || fields(error).code !== "ENOENT") {
        pi.logger.info("Essence hook", { name: "config", event: "load", exitCode: null, durationMs: Math.round(performance.now() - start) });
      }
      return hooks = new Map();
    }
  }

  async function dispatch(event: HookEvent, ctx: ExtensionContext, extra: Fields | Fields[], matcher?: string, signal?: AbortSignal): Promise<Outcome[]> {
    const commands = config(ctx.cwd).get(event)?.filter(hook => matcher === undefined || !hook.matches || hook.matches.test(matcher));
    if (!commands?.length) return [];
    const base = { session_id: ctx.sessionManager.getSessionId(), cwd: ctx.cwd, hook_event_name: event,
      transcript_path: transcript(ctx.sessionManager) };
    return await Promise.all((Array.isArray(extra) ? extra : [extra]).flatMap(payload => {
      const input = JSON.stringify({ ...base, ...payload }) + "\n";
      return commands.map(async hook => {
        const start = performance.now();
        const result = await runCommand(hook, event, ctx.cwd, input, signal);
        pi.logger.info("Essence hook", { name: hook.name, event, exitCode: result.exitCode, durationMs: Math.round(performance.now() - start) });
        return interpret(event, result);
      });
    }));
  }

  const contextOf = (outcomes: Outcome[]) => outcomes.flatMap(outcome => outcome.context ?? []).join("\n\n");
  const reasonsOf = (outcomes: Outcome[]) => outcomes.flatMap(outcome => outcome.reason ?? []).join("\n\n");

  async function start(ctx: ExtensionContext, source: "startup" | "resume" | "compact") {
    const context = contextOf(await dispatch("SessionStart", ctx, { source, model: ctx.model?.id }, source));
    if (context) pi.sendMessage({ customType: "essence-hooks:start", content: context, display: false }, { deliverAs: "nextTurn" });
  }

  pi.on("session_start", async (_event, ctx) => {
    await start(ctx, ctx.sessionManager.getBranch().some(entry => entry.type === "message") ? "resume" : "startup");
  });
  pi.on("session_switch", async (event, ctx) => { await start(ctx, event.reason === "new" ? "startup" : "resume"); });

  pi.on("input", async (event, ctx) => {
    if (event.source === "extension") return;
    const outcomes = await dispatch("UserPromptSubmit", ctx, { prompt: event.text });
    const reason = reasonsOf(outcomes);
    if (reason) {
      ctx.ui.notify(reason, "error");
      return { handled: true };
    }
    session(ctx).stopPending = false;
    const context = contextOf(outcomes);
    if (context) return { text: `<system-reminder>\n${context}\n</system-reminder>\n\n${event.text}` };
  });

  pi.on("tool_call", async (event, ctx) => {
    const tool_name = claudeToolName(event.toolName);
    const outcomes = await dispatch("PreToolUse", ctx, {
      tool_name, tool_input: toolInput(event.toolName, event.input), tool_use_id: event.toolCallId,
    }, tool_name);
    const reason = reasonsOf(outcomes);
    if (reason) return { block: true, reason };
    const ask = outcomes.flatMap(outcome => outcome.ask ?? []).join("\n\n");
    if (ask) {
      const approval = ctx.hasUI && ctx.ui.approve ? await ctx.ui.approve({ full: ask, compact: ask }).catch(() => "deny") : "deny";
      if (approval !== "once") return { block: true, reason: ask };
    }
    const additionalContext = contextOf(outcomes);
    if (additionalContext) return { additionalContext };
  });

  pi.on("tool_result", async (event, ctx) => {
    const tool_name = claudeToolName(event.toolName);
    const input = toolInput(event.toolName, event.input);
    // One OMP hashline edit can change several files; Claude's Edit input names one.
    const paths = event.toolName === "edit" && typeof input.path !== "string" && Array.isArray(input.paths)
      ? [...new Set(input.paths.filter(path => typeof path === "string"))] : [];
    const inputs = paths.length ? paths.map(file_path => ({ ...input, file_path })) : [input];
    const outcomes = await dispatch("PostToolUse", ctx, inputs.map(tool_input => ({
      tool_name, tool_input, tool_use_id: event.toolCallId,
      tool_response: { content: event.content, details: event.details, isError: event.isError },
    })), tool_name);
    const reason = reasonsOf(outcomes);
    if (reason) pi.sendMessage({ customType: "essence-hooks:post-tool", content: reason, display: true }, { deliverAs: "followUp" });
    const additionalContext = contextOf(outcomes);
    if (additionalContext) return { additionalContext };
  });

  pi.on("agent_end", async (event, ctx) => {
    if (event.willContinue) return;
    const current = session(ctx);
    const boundary = event.messages.findLast(msg => msg.role === "user" || (msg.role === "custom" && msg.customType === stopMessageType));
    const active = current.stopPending || boundary?.role === "custom";
    const last = event.messages.findLast(msg => msg.role === "assistant");
    const outcomes = await dispatch("Stop", ctx, {
      stop_hook_active: active, last_assistant_message: textBlocks(last?.content).map(block => block.text).join("\n"),
    });
    const reason = reasonsOf(outcomes);
    if (reason && !active && !current.stopPending) {
      current.stopPending = true;
      pi.sendMessage({ customType: stopMessageType, content: reason, display: true }, { triggerTurn: true, deliverAs: "followUp" });
    } else if (boundary?.role === "custom") {
      current.stopPending = false; // the message itself now carries the guard
    }
  });

  async function preCompact(ctx: ExtensionContext, trigger: "manual" | "auto", instructions = "", signal?: AbortSignal) {
    const reason = reasonsOf(await dispatch("PreCompact", ctx, { trigger, custom_instructions: instructions }, trigger, signal));
    if (reason) ctx.ui.notify(reason, "warning");
  }

  pi.on("session_before_compact", async (event, ctx) => {
    const current = session(ctx);
    if (current.automatic) return;
    current.manual = event.signal;
    await preCompact(ctx, "manual", event.customInstructions, event.signal);
  });
  pi.on("auto_compaction_start", async (_event, ctx) => {
    const current = session(ctx);
    current.automatic = true;
    current.refreshed = false;
    current.manual = undefined;
    await preCompact(ctx, "auto");
  });
  pi.on("session_compact", async (_event, ctx) => {
    const current = session(ctx);
    if (!current.automatic && (!current.manual || current.manual.aborted)) await preCompact(ctx, "manual");
    current.manual = undefined;
    current.refreshed = true;
    await start(ctx, "compact");
  });
  pi.on("auto_compaction_end", async (event, ctx) => {
    const current = session(ctx);
    const refresh = event.result && !event.aborted && !current.refreshed;
    current.automatic = false;
    if (refresh) await start(ctx, "compact");
  });
  pi.on("session_shutdown", async (_event, ctx) => {
    const reason = reasonsOf(await dispatch("SessionEnd", ctx, { reason: "other" }, "other"));
    if (reason) ctx.ui.notify(reason, "warning");
  });
}
