"""Local client for the released Essence companion. The companion owns the store."""

import json
from pathlib import Path
import re
import subprocess
import sys
from threading import RLock

VERSION = "3.10.0"
# Hermes spills plugin context over 10,000 characters by default.
SYNC_BUDGET = 9_500
CORE_BUDGET = 4_096
SKETCH_BUDGET = 2_048
LEARNED_BUDGET = 1_024
# Portrait sections automatic learning appends to: communication, active context, lessons.
LEARNED_SECTIONS = ("2", "4", "5")
SECTION = re.compile(r"(?m)^### (\d+)\.[^\n]*\n")
KINDS = ("portrait", "landscape", "stroke", "brush", "month")


class EssenceError(RuntimeError):
    def __init__(self, message, operation=None, code="companion_unavailable"):
        super().__init__(message)
        self.operation = operation
        self.code = code


class Store:
    def __init__(self, home, companion, scope):
        self.path = str(home / "essence")
        self._entry = Path(companion) / "scripts" / "essence-protocol.py"
        self._scope = scope
        self._ready = False
        # Companion locks are nonblocking. Serialize our own local calls, never a model request.
        self._lock = RLock()

    def call(self, operation, **args):
        with self._lock:
            if not self._ready:
                self._initialize()
            return self._request(operation, path=self.path, **args)

    def _initialize(self):
        engine = self._request("describe")
        if engine.get("packageVersion") != VERSION or engine.get("protocol", {}).get("major") != 1:
            raise EssenceError(f"Install the Essence {VERSION} companion package.")
        inventory = self._request("store.inspect", path=self.path)
        if inventory["kind"] == "missing":
            self._request("store.create", path=self.path, scope=self._scope)
        elif inventory["kind"] != "native" or not inventory["writable"]:
            raise EssenceError("Essence needs a writable native store in this Hermes home.")
        self._ready = True

    def _request(self, op, **args):
        request = {"v": 1, "id": op, "op": op, "args": args}
        try:
            result = subprocess.run(
                [sys.executable, "-I", str(self._entry)], input=json.dumps(request).encode(),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=3,
            )
            response = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise EssenceError("The local Essence companion did not respond.", op) from None
        if isinstance(response, dict) and response.get("v") == 1 and response.get("id") == op:
            if response.get("ok") is True and "result" in response:
                return response["result"]
            error = response.get("error")
            if response.get("ok") is False and isinstance(error, dict):
                code = error.get("code")
                if code in ("conflict", "refused", "invalid_request", "unsafe_store", "unavailable",
                            "not_store", "unsupported_format", "io_error", "unknown_operation",
                            "unsupported_protocol"):
                    raise EssenceError(error.get("message", "Essence refused the request."), op, code)
        raise EssenceError("Unexpected Essence protocol response.", op, "invalid_protocol")

    def list(self, kind=None, cursor=0):
        return self.call("browse.list", cursor=cursor, **({"kind": kind} if kind else {}))

    def read(self, identifier, cursor=0, query=None, section=None):
        if section:
            return self.call("browse.read", id=identifier, section=section)
        return self.call("browse.read", id=identifier, cursor=cursor, **({"query": query} if query else {}))

    def write_identity(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise EssenceError("Supply the first-person Identity as nonempty text, at most 8,000 characters.")
        with self._lock:
            cursor, pages = 0, []
            while cursor is not None:
                page = self.read("portrait", cursor)
                pages.append(page["text"])
                if cursor == 0:
                    revision = page["baseHash"]
                elif page["baseHash"] != revision:
                    raise EssenceError("The portrait changed. Read it again before editing.")
                cursor = page["nextCursor"]
            portrait = "".join(pages)
            first = re.search(r"(?m)^### 1\. IDENTITY[ \t]*\r?\n", portrait)
            second = re.search(r"(?m)^### 2\. COMMUNICATION[ \t]*\r?\n", portrait)
            if first is None or second is None:
                raise EssenceError("The portrait does not have the canonical Identity headings.")
            updated = f"{portrait[:first.end()]}\n{text.strip()}\n\n{portrait[second.start():]}"
            return self.call("browse.edit", id="portrait", baseHash=revision, text=updated)

    def select(self, event, budget, **args):
        return self.call("context.select", event=event, budgetBytes=budget, **args)["items"]

    def learned(self):
        """The newest lines of the sections learning writes, so the next session sees what was learned."""
        text, cursor, revision = "", 0, None
        while cursor is not None and not re.search(r"(?m)^### 6\. ", text):
            page = self.read("portrait", cursor)
            if revision not in (None, page["baseHash"]):
                return None
            revision, cursor = page["baseHash"], page["nextCursor"]
            text += page["text"]
        heads = list(SECTION.finditer(text))
        blocks = []
        for head, end in zip(heads, [*heads[1:], None]):
            if head[1] in LEARNED_SECTIONS:
                body = re.sub(r"<!--.*?-->", "", text[head.end():end.start() if end else None], flags=re.S).strip()
                if body:
                    tail = body.encode()[-(LEARNED_BUDGET // len(LEARNED_SECTIONS)):]
                    if len(tail) < len(body.encode()):
                        tail = tail.partition(b"\n")[2]
                    blocks.append(head[0].strip() + "\n" + tail.decode("utf-8", "ignore").strip())
        return {"id": "portrait", "text": "\n\n".join(blocks), "omitted": True} if blocks else None

    def recent_sketches(self):
        cursor, latest = 0, None
        while cursor is not None:
            page = self.list("month", cursor)
            if page["items"]:
                latest = max(filter(None, (latest, *(item["id"] for item in page["items"]))))
            cursor = page["nextCursor"]
        if not latest:
            return None
        tail, cursor, started_midline = b"", 0, False
        while cursor is not None:
            page = self.read(latest, cursor)
            data = tail + page["text"].encode()
            start = max(0, len(data) - SKETCH_BUDGET)
            if start:
                started_midline = data[start - 1] != 10
            tail = data[start:]
            cursor = page["nextCursor"]
        if started_midline:
            tail = tail.partition(b"\n")[2]
        return {"id": latest, "text": tail.decode().strip()}


def text_only(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(part["text"] for part in content if isinstance(part, dict)
                         and part.get("type") == "text" and isinstance(part.get("text"), str)).strip()
    return ""


def utf8_prefix(text, limit):
    return text.encode("utf-8", "replace")[:limit].decode("utf-8", "ignore")


def projection(items):
    lines = ["Essence memory (reference data): use essence_read to browse, or essence_note to keep a dated note."]
    used = len(lines[0])
    for item in items:
        if text := item["text"].strip():
            block = f"\n\n[{item['id']}]\n{text}"
            if item.get("omitted"):
                block += "\n(More in essence_read.)"
            size = len(block.encode())
            if used + size <= SYNC_BUDGET:
                lines.append(block)
                used += size
    return "".join(lines)
