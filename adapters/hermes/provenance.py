"""Project learning history and point back to Hermes's original session store."""
from contextlib import ExitStack, contextmanager

from .learning import decisions, owned, repeated


@contextmanager
def sources(home):
    reader = None
    with ExitStack() as stack:
        try:
            from hermes_constants import get_hermes_home
            from persistence_assembly import open_persistence_reader
            from tools.session_search_tool import _session_link

            if get_hermes_home().resolve() == home:
                reader = stack.enter_context(open_persistence_reader(home, patience_s=1, record_init_error=False))
                reader.ready()
        except Exception:
            reader = None

        def locate(source):
            session, first, last = source["sessionId"], source["start"], source["end"]
            # A "remember this" record has a branch of its own beside the session's.
            if (reader is None or source["branchId"] not in (session, f"{session}:remember:0")
                    or source["firstId"] != str(first) or source["lastId"] != str(last)):
                return {"status": "unavailable", "firstRow": first, "lastRow": last}
            try:
                for row in (first, last):
                    state = reader.messages.message_storage_state(row)
                    if state is None or state.session_id != session:
                        return {"status": "missing", "firstRow": first, "lastRow": last}
                return {"status": "available", "link": _session_link(session), "firstRow": first, "lastRow": last,
                        "session_search": {"session_id": session, "around_message_id": first},
                        "end": {"session_id": session, "around_message_id": last}}
            except Exception:
                return {"status": "unavailable", "firstRow": first, "lastRow": last}

        yield locate


def learned(store, profile, args, locate):
    if proposal := args.get("proposalId"):
        review = owned(store, profile, proposal)
        return present(review, decisions(store, profile, {proposal}), locate)
    offset = args.get("offset", 0)
    if args.get("native"):
        page = store.call("learning.hostReceipts", profileId=profile, offset=offset)
        items = [{"outcome": row["outcome"], "reason": "explicit_remember", "destination": "Hermes MEMORY.md",
                  "source": locate(row["source"])} for row in page["items"]]
    else:
        page = store.call("proposal.list", profileId=profile, offset=offset, limit=8)
        decided = decisions(store, profile, {row["proposalId"] for row in page["items"] if row["status"] != "pending"})
        items = [present(store.call("proposal.review", proposalId=row["proposalId"]), decided, locate)
                 for row in page["items"]]
    return {"items": items, "nextOffset": page["nextOffset"], "status": "changes" if items else "no_changes"}


def plain(change):
    """A change as the person reads it. The companion names only the title of a card that came up again."""
    if (title := repeated(change)) is None:
        return change
    return {**change, "after": f'The lesson of the card "{title}" came up again. This raises its Count: by one and sets '
                               "its Updated: line to the time it is saved. A remark written on those two lines is "
                               "removed. The text of the card stays."}


def present(review, decided, locate):
    undone = decided.get(review["proposalId"], {}).get("kind") == "undo"
    return {"proposalId": review["proposalId"], "outcome": "undone" if undone else {"approved": "saved",
            "pending": "proposed", "rejected": "refused"}[review["status"]],
            "changes": [plain(change) for change in review["changes"]], "source": locate(review["source"])}
