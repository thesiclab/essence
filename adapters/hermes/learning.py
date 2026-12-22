"""Extract one settled Hermes turn and record the companion's validated proposal."""

from dataclasses import dataclass
import json

from .store import EssenceError, text_only

SECTIONS = ("communication", "trust", "active-context", "lessons", "edges", "episodes",
            "voice", "decisions", "context-history", "landscapes")


@dataclass(frozen=True)
class Turn:
    session: str
    first: int
    last: int
    messages: list

    def source(self, profile):
        return {"profileId": profile, "sessionId": self.session, "branchId": self.session,
                "firstId": str(self.first), "lastId": str(self.last), "start": self.first, "end": self.last}


def extract_turn(session, user_message, assistant_response, history, user_originated):
    """Use only the current typed ask and final answer, not the API projection of history."""
    user_text, answer = text_only(user_message), text_only(assistant_response)
    if not user_text or not answer:
        return None
    last = None
    for row in reversed(history):
        role = row.get("role")
        if last is None and role == "assistant" and not row.get("tool_calls") and text_only(row.get("content")):
            last = row.get("_row_id")
            if type(last) is not int:
                return None
        if role != "user" or not user_originated(row):
            continue
        first = row.get("_row_id")
        if type(first) is not int or last is None or first >= last:
            return None
        messages = [{"role": "user", "text": user_text}, {"role": "assistant", "text": answer}]
        if (max(len(user_text.encode()), len(answer.encode())) <= 16_384
                and len(json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode()) <= 24_576):
            return Turn(session, first, last, messages)
        return None
    return None


@dataclass(frozen=True)
class ModelRoute:
    provider: str
    model: str
    ask: object


def active_model_route(agent):
    """Borrow the active client and model, never re-resolve a provider or read a key."""
    from agent.side_question_request import _agent_provider_refusal
    from agent.transports import get_transport

    mode = agent.api_mode
    if mode not in ("codex_responses", "chat_completions", "anthropic_messages") or _agent_provider_refusal(agent):
        return None
    transport = get_transport(mode)  # request-local state; never mutate the turn's transport
    model, provider, base_url = agent.model, agent.provider, agent.base_url
    client = agent._anthropic_client if mode == "anthropic_messages" else agent.client
    if client is None or not model or not provider:
        return None
    client = client.with_options(max_retries=0)
    params = {"base_url": base_url, "max_tokens": 4096, "timeout": 45}
    if mode == "codex_responses":
        from agent.codex_responses_adapter import classify_responses_route

        is_codex, is_xai, _ = classify_responses_route(agent)
        params.update(provider=provider, is_codex_backend=is_codex, is_xai_responses=is_xai)
    elif mode == "anthropic_messages":
        params["is_oauth"] = agent._is_anthropic_oauth

    def ask(system, prompt):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        kwargs = transport.build_kwargs(model=model, messages=messages, tools=None, **params)
        if mode == "codex_responses":
            from agent.codex_runtime import _consume_codex_event_stream

            # Codex requires streaming. Its final event may omit output, so use Hermes's assembler.
            stream = client.responses.create(**kwargs, stream=True)
            if hasattr(stream, "output"):
                response = stream
            else:
                with stream:
                    response = _consume_codex_event_stream(stream, model=kwargs["model"])
        elif mode == "anthropic_messages":
            response = client.messages.create(**kwargs)
        else:
            response = client.chat.completions.create(**kwargs)
        if response is not None:
            result = transport.normalize_response(response)
            if not result.tool_calls:
                return text_only(result.content)
        return ""

    return ModelRoute(provider, model, ask)


@dataclass(frozen=True)
class Receipt:
    outcome: str
    reason: str
    operation: str = "-"
    proposal: str | None = None


def settle_proposal(store, proposal):
    review = store.call("proposal.review", proposalId=proposal)
    if not review["changes"]:
        return Receipt("proposed", "suggestions", proposal=proposal)
    result = store.call("proposal.approve", proposalId=proposal)
    if result["status"] == "approved":
        return Receipt("saved", "applied", proposal=proposal)
    return Receipt("failed", "invalid_protocol", "proposal.approve", proposal)


def synthesize(store, profile, turn, route):
    try:
        return _synthesize(store, profile, turn, route)
    except EssenceError as exc:
        if exc.code == "invalid_request" and exc.operation == "proposal.record":
            return Receipt("failed", "invalid_output", exc.operation)
        outcome = "refused" if exc.code in ("refused", "conflict", "unsafe_store", "invalid_request") else "failed"
        return Receipt(outcome, exc.code, exc.operation or "-")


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
    query = "\n".join(msg["text"] for msg in turn.messages)
    selected = store.select("input", 16_384, query=query)
    targets = [{"documentId": "portrait", "sectionId": section} for section in SECTIONS]
    targets.extend({"documentId": item["id"]} for item in selected[:6] if item["id"] != "landscape:new")
    if selected:
        targets.append({"documentId": "landscape:new"})
    base = {"source": source, "model": {"provider": route.provider, "id": route.model},
            "targets": targets, "schemaVersion": 2}
    proposal = store.call("proposal.prepare", messages=turn.messages, **base)
    system = proposal["system"] + (
        '\nThe host supplies requestHash and baseHash. Every edit requires "reason". For a simple '
        'preference, use one portrait edit such as {"documentId":"portrait","sectionId":"communication",'
        '"reason":"The user stated their preference.","append":"Keep routine updates short."}. '
        'Do not include a bullet in a plain-prose append. Never invent a target that is absent from the request.'
    )
    try:
        output = route.ask(system, proposal["prompt"])
    except Exception:
        return Receipt("failed", "model_transport")
    if not output:
        return Receipt("failed", "invalid_output")
    # The source and target hashes are request metadata, not facts for the model to generate.
    # Fill them from the prepared snapshot; the companion still validates every proposed edit.
    try:
        response = json.loads(output)
    except ValueError:
        response = None
    if (not isinstance(response, dict) or response.get("schemaVersion") != 2
            or not isinstance(response.get("edits"), list)
            or not isinstance(response.get("suggestions", []), list)):
        return Receipt("failed", "invalid_output")
    request = json.loads(proposal["prompt"])
    hashes = {(item["documentId"], item.get("sectionId")): item["baseHash"] for item in request["targets"]}
    response["requestHash"] = request["requestHash"]
    for edit in response["edits"]:
        if isinstance(edit, dict):
            key = (edit.get("documentId"), edit.get("sectionId"))
            if all(isinstance(part, str) or part is None for part in key) and key in hashes:
                edit["baseHash"] = hashes[key]
    output = json.dumps(response, ensure_ascii=False)
    if not response["edits"] and not response.get("suggestions"):
        store.call("proposal.validate", snapshotId=proposal["snapshotId"], output=output, **base)
        return Receipt("nothing_to_learn", "no_candidate")
    result = store.call("proposal.record", snapshotId=proposal["snapshotId"], output=output, **base)
    if result["status"] == "pending":
        return settle_proposal(store, result["proposalId"])
    return Receipt("refused", "source_conflict")
