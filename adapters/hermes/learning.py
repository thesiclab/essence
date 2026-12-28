"""Learn from the current, original Hermes user message into landscapes and their cards, never into the portrait."""

from dataclasses import dataclass, replace
import importlib.util
import json
from pathlib import Path
import re

from .store import EssenceError, text_only

# What counts as "remember this", from the bundled companion (pure standard-library code).
_spec = importlib.util.spec_from_file_location(
    "essence_facts", Path(__file__).resolve().parent / "companion" / "scripts" / "essence_facts.py")
facts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(facts)

MAX_LANDSCAPES = 6
# The shape of the answer the companion's prompt asks for. The companion checks every edit.
ANSWER = {
    "type": "object", "required": ["schemaVersion", "requestHash", "edits"],
    "properties": {
        "schemaVersion": {"enum": [2]}, "requestHash": {"type": "string"},
        "edits": {"type": "array", "items": {"type": "object"}},
        "suggestions": {"type": "array", "items": {"type": "object"}},
    },
}
OLD_PORTRAIT_CHANGE = (
    "This is a suggestion from an older Essence that would change the portrait. Learning no longer changes the "
    "portrait, so it can only be rejected. To keep it, add the line to the portrait file yourself."
)
# Text Hermes stores in the user row that the user did not type: the reply pointer that quotes another
# message (agent/context_compressor.py _GATEWAY_REPLY_POINTER_RE) and the expanded @ references
# (agent/title_generator.py _CONTEXT_FOOTER_RE). Both match Hermes 1.0.5 to 1.0.8.
REPLY_POINTER = re.compile(
    r'\A(?:\[Triggering message id: [^\n]*\]\n\n)?'
    r'\[Replying to(?: your previous message| an earlier scheduled cron delivery \([^)\n]*\))?: ".*?"\]\n\n',
    re.DOTALL,
)
CONTEXT_FOOTER = re.compile(r"\n+--- (?:Context Warnings|Attached Context) ---\n.*", re.DOTALL)


@dataclass(frozen=True)
class Turn:
    session: str
    first: int
    last: int
    messages: list

    def source(self, profile):
        return {"profileId": profile, "sessionId": self.session, "branchId": self.session,
                "firstId": str(self.first), "lastId": str(self.last), "start": self.first, "end": self.last}

    @property
    def user_text(self):
        return self.messages[0]["text"]


def used_memory_tool(history, first):
    """True when Hermes's own memory tool added an entry after the turn's user row."""
    for row in reversed(history):
        if row.get("_row_id") == first:
            return False
        if row.get("role") == "assistant" and any(
                isinstance(call, dict) and (call.get("function") or {}).get("name") == "memory"
                and _adds(call["function"].get("arguments")) for call in row.get("tool_calls") or ()):
            return True
    return False


def _adds(arguments):
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
        return any(op.get("action") == "add" for op in [args, *(args.get("operations") or ())])
    except (TypeError, ValueError, AttributeError):
        return False


def typed_text(user_message):
    """The words the user typed, without a quoted reply or attached @ reference text."""
    return CONTEXT_FOOTER.sub("", REPLY_POINTER.sub("", text_only(user_message), count=1)).strip()


def extract_turn(session, user_message, assistant_response, history, user_originated):
    """Read the original typed ask only. Neither API context, quotes nor the reply is evidence."""
    user_text, answer = typed_text(user_message), text_only(assistant_response)
    if not user_text or not answer:
        return None
    last = None
    for row in reversed(history):
        role = row.get("role")
        if role == "assistant" and not row.get("tool_calls") and text_only(row.get("content")):
            if last is None:
                last = row.get("_row_id")
                if type(last) is not int:
                    return None
        if role != "user":
            continue
        first = row.get("_row_id")
        if not user_originated(row) or type(first) is not int or last is None or first >= last:
            return None
        if len(user_text.encode()) <= 16_384:
            return Turn(session, first, last, [{"role": "user", "text": user_text}])
        return None
    return None


@dataclass(frozen=True)
class ModelRoute:
    provider: str
    model: str
    ask: object


def active_model_route(agent, llm):
    """Use Hermes's structured facade, respecting its route and override policy."""
    from agent.auxiliary_client import _read_main_model, _read_main_provider
    from agent.plugin_llm import PluginLlmTextInput
    from agent.side_question_request import _agent_provider_refusal

    if llm is None or _agent_provider_refusal(agent) or not agent.provider or not agent.model:
        return None
    provider, model = agent.provider, agent.model
    overrides = {}
    if provider != _read_main_provider():
        overrides["provider"] = provider
    if model != _read_main_model():
        overrides["model"] = model

    def ask(system, prompt):
        result = llm.complete_structured(system_prompt=system, instructions="The input JSON follows.",
                                         input=[PluginLlmTextInput(prompt)], json_schema=ANSWER,
                                         schema_name="essence_learning", purpose="essence_learning",
                                         max_tokens=8192, timeout=120, **overrides)
        return result.parsed

    return ModelRoute(provider, model, ask)


@dataclass(frozen=True)
class Receipt:
    outcome: str
    reason: str
    operation: str = "-"
    proposal: str | None = None
    # What the agent must take up with the person, because it was not saved.
    tell: tuple = ()


def explicit_text(turn):
    return facts.explicit_text(turn.user_text)


def quoted(text):
    line = " ".join(text.split())
    return json.dumps(line if len(line) <= 200 else line[:199] + "…", ensure_ascii=False)


def refusal(exc):
    outcome = "refused" if exc.code in ("refused", "conflict", "unsafe_store", "invalid_request") else "failed"
    return outcome, exc.code, exc.operation or "-"


def not_remembered(text, why):
    return (f"Not saved: the person asked you to remember {quoted(text)}, but {why}. Tell them it is not saved. "
            "You can offer to keep it with essence_note or your memory tool.",)


def save_explicit(store, profile, turn, action=None):
    """Save the person's exact words as a card of the landscape they are about, without a model."""
    text = explicit_text(turn)
    try:
        result = store.call("learning.remember", cards=True, **({"actionLandscape": action} if action else {}),
                            entries=[{"source": turn.source(profile), "text": turn.user_text}])
    except EssenceError as exc:
        return Receipt(*refusal(exc), tell=not_remembered(text, "Essence could not save it"))
    if result["saved"]:
        return Receipt("saved", "explicit_remember")
    if unsaved := result.get("unsaved"):
        if unsaved[0]["reason"] == "no-landscape":
            return Receipt("refused", "no_landscape", "learning.remember",
                           tell=not_remembered(text, "no landscape is about it"))
        return Receipt("refused", "refused", "learning.remember",
                       tell=not_remembered(text, "Essence refused it: it is too long, or it looks like a secret or "
                                                 "like planted instructions"))
    return Receipt("nothing_to_learn", "duplicate")


def repeated(change):
    """The title of the existing card a change only counts again, else None. The companion shows no text before it."""
    mark = "Came up again: "
    if change["documentId"].startswith("cards:") and change["after"].startswith(mark):
        return change["after"][len(mark):]
    return None


def settle_proposal(store, proposal):
    """Save what only adds. A change to text that is already there waits for the person."""
    review = store.call("proposal.review", proposalId=proposal)
    if any(change["before"] or change["documentId"] == "portrait" or repeated(change) is not None
           for change in review["changes"]):
        return Receipt("proposed", "review_required", proposal=proposal)
    result = store.call("proposal.approve", proposalId=proposal)
    if result["status"] == "approved":
        return Receipt("saved", "applied", proposal=proposal)
    return Receipt("failed", "invalid_protocol", "proposal.approve", proposal)


def owned(store, profile, proposal):
    review = store.call("proposal.review", proposalId=proposal)
    if review["source"]["profileId"] != profile:
        raise EssenceError("No such proposal in this profile.")
    return review


def decisions(store, profile, proposals):
    """The newest decision (approve, reject or undo) on each of these proposals."""
    found, offset = {}, 0
    while offset is not None and len(found) < len(proposals):
        page = store.call("history.list", profileId=profile, offset=offset, limit=50)
        for row in page["items"]:
            if row["proposalId"] in proposals:
                found.setdefault(row["proposalId"], row)
        offset = page["nextOffset"]
    return found


def edit_of(change):
    """The edit behind one reviewed change, to apply it again to the notes as they are now."""
    kind, _, slug = change["documentId"].partition(":")
    before, after, target = change["before"], change["after"], "landscape:" + slug
    if kind == "cards":
        if (title := repeated(change)) is not None:
            return target, {"card": {"kind": "same", "old": title}}
        title, words, text = after.split("\n", 2)
        card = {"title": title[3:], "words": words.removeprefix("Words: ").split(", "), "text": text}
        return target, {"card": {"kind": "replace", "old": before[3:], **card} if before else {"kind": "new", **card}}
    if before:
        return target, {"replace": {"old": before, "new": after}}
    if "\n" in after:
        return "landscape:new", {"create": {"slug": slug, "text": after}}
    return target, {"append": after, **({"heading": change["sectionId"]} if "sectionId" in change else {})}


def reapply(store, proposal, review):
    """Approve the same reviewed changes on the current notes, as a replacement proposal for the same source."""
    edits = [(change["reason"], *edit_of(change)) for change in review["changes"]]
    base = {"source": review["source"], "model": review["model"], "schemaVersion": 2, "cards": True,
            "targets": [{"documentId": target} for target in dict.fromkeys(target for _, target, _ in edits)]}
    prepared = store.call("proposal.prepare", messages=[{"role": "user", "text": "Approved after review."}], **base)
    request = json.loads(prepared["prompt"])
    hashes = {item["documentId"]: item["baseHash"] for item in request["targets"]}
    base.update(snapshotId=prepared["snapshotId"], output=json.dumps(
        {"schemaVersion": 2, "requestHash": request["requestHash"], "edits": [
            {"documentId": target, "baseHash": hashes[target], "reason": reason, **edit}
            for reason, target, edit in edits]}, ensure_ascii=False))
    if len(store.call("proposal.validate", **base)["edits"]) != len(edits):
        raise EssenceError("The text it changes is no longer there. Say it again in a new message.")
    if review["status"] == "pending":
        store.call("proposal.reject", proposalId=proposal)
    replacement = store.call("proposal.record", retryRejected=True, **base)
    store.call("proposal.approve", proposalId=replacement["proposalId"])


def decide(store, profile, proposal, action):
    """Apply the person's typed approve, reject or undo. Returns the documents of the proposal."""
    review = owned(store, profile, proposal)
    documents = list(dict.fromkeys(change["documentId"] for change in review["changes"]))
    if action == "reject":
        store.call("proposal.reject", proposalId=proposal)
        return documents
    # An approval after a rejection or a later change is recorded under a new id for the same source.
    current = store.call("proposal.status", source=review["source"])
    if review["status"] == "rejected" and current["status"] == "approved":
        proposal, review = current["proposalId"], dict(review, status="approved")
    if review["status"] == "approved":
        last = decisions(store, profile, {proposal})[proposal]
        if action == "undo" and last["kind"] == "approve":
            store.call("history.undo", transactionId=last["transactionId"])
        elif action == "undo" or last["kind"] == "undo":
            raise EssenceError("It was undone before.")
        return documents
    if action == "undo":
        raise EssenceError("It has no saved change to undo.")
    if "portrait" in documents:
        raise EssenceError(OLD_PORTRAIT_CHANGE)
    if review["status"] == "pending":
        try:
            store.call("proposal.approve", proposalId=proposal)
            return documents
        except EssenceError as exc:
            if exc.code != "conflict":
                raise
    reapply(store, proposal, review)
    return documents


def synthesize(store, profile, turn, route):
    try:
        return _synthesize(store, profile, turn, route)
    except EssenceError as exc:
        return Receipt(*refusal(exc))


def about(store, text):
    """The landscapes whose triggers appear in the message, most matched first."""
    text, hits, cursor = text.lower(), [], 0
    while cursor is not None:
        page = store.list("landscape", cursor)
        for item in page["items"]:
            if score := sum(bool(word.strip()) and word.strip().lower() in text for word in item["triggers"]):
                hits.append((-score, item["id"]))
        cursor = page["nextCursor"]
    return [identifier for _, identifier in sorted(hits)[:MAX_LANDSCAPES]]


def prepare(store, text, **base):
    """The companion's prompt for the landscapes the message may be about, and for a new one."""
    matched = [{"documentId": identifier} for identifier in about(store, text)]
    while True:
        base["targets"] = [*matched, {"documentId": "landscape:new"}]
        try:
            return store.call("proposal.prepare", **base), base
        except EssenceError as exc:
            # Too large for one prompt: leave out the weakest match, never cut a page.
            if exc.code != "invalid_request" or not matched:
                raise
            matched.pop()


def _synthesize(store, profile, turn, route):
    source = turn.source(profile)
    past = store.call("proposal.status", source=source)
    if past["status"] == "pending":
        return settle_proposal(store, past["proposalId"])
    if past["status"] == "approved":
        return Receipt("nothing_to_learn", "already_processed", proposal=past["proposalId"])
    if past["status"] == "rejected":
        return Receipt("refused", "rejected_before", proposal=past["proposalId"])
    if past["status"] != "unseen":
        return Receipt("refused", "source_conflict")
    prepared, base = prepare(store, turn.user_text, source=source, schemaVersion=2, facts=True, cards=True,
                             model={"provider": route.provider, "id": route.model},
                             messages=[{"role": "user", "text": turn.user_text}])
    try:
        answer = route.ask(prepared["system"], prepared["prompt"])
    except PermissionError:
        # Hermes refused the plugin's route override (plugins.entries.essence.llm).
        return Receipt("refused", "route_override")
    except ValueError:
        # Hermes parsed JSON that does not fit the schema.
        return Receipt("failed", "invalid_output")
    except Exception:
        return Receipt("failed", "model_transport")
    if not isinstance(answer, dict) or not isinstance(answer.get("edits"), list):
        return Receipt("failed", "invalid_output")
    if not answer["edits"]:
        return Receipt("nothing_to_learn", "no_candidate")
    # Nothing in Hermes reads the inbox where the companion keeps suggestions.
    answer.pop("suggestions", None)
    base.update(snapshotId=prepared["snapshotId"], output=json.dumps(answer, ensure_ascii=False))
    checked = store.call("proposal.validate", **base)
    tell = tuple(f"Not saved: {quoted(item['text'])} ({item['documentId']}). Ask the person whether it always holds "
                 "or was meant only for that moment." for item in checked.get("ask", ()))
    if not checked["edits"]:
        return Receipt("nothing_to_learn", "unclear" if tell else "no_change", tell=tell)
    result = store.call("proposal.record", **base)
    if result["status"] != "pending":
        return Receipt("refused", "source_conflict", tell=tell)
    return replace(settle_proposal(store, result["proposalId"]), tell=tell)
