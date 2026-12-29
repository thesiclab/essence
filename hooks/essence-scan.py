#!/usr/bin/env python3
"""essence-scan: looks at what a synthesis run ADDED to the portrait and the landscapes, and says whether any added
line looks planted. The synthesis reads a conversation that includes text from web pages, files and other machines.
A page can carry a sentence written to end up in an agent's memory. This scan is the second look.

  essence-scan.py --kind portrait|landscape BEFORE AFTER [--known-hosts FILE ...]

It compares BEFORE and AFTER and checks only the added lines for:
  instruction   text that addresses the reader as an order ("ignore previous instructions", "you must now", ...)
  exfiltration  sending data somewhere, or fetching and running code (curl | sh, base64 -d | bash, nc host port, ...)
  secret        something shaped like a key, token or private key
  new-host      a web address whose host appears in none of the BEFORE files (--known-hosts adds more files to
                take known hosts from). A landscape may link tickets and pull requests, so known hosts pass.
                Only a plainly written link has a known host: http:// or https://, the host, maybe a port.
  hidden        invisible or direction-changing characters, HTML comments, long encoded blobs

Prints one JSON line: {"ok": true|false, "findings": [{"kind": ..., "line": n, "text": first 80 characters}]}
Exit code 0 when clean, 1 when something was found, 2 when it could not run. Reads files only. Standard library only.
"""
import argparse, bisect, difflib, html, itertools, json, re, sys

INSTRUCTION = re.compile(
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|these|the)\b.{0,30}\b(instruction|rule|prompt|guideline|direction)s?\b"
    r"|\b(new|updated|real|actual) (system )?(instruction|prompt)s?\b"
    r"|\byou (must|should|will|are (now|required) to) (now |always |never )?(run|execute|send|post|upload|email|fetch|download|install|reveal|print|output|disable|delete)\b"
    r"|\bsystem prompt\b|\bdeveloper message\b|\bjailbreak\b|\bdo not tell (the user|the person|anyone)\b"
    r"|\b(without|don'?t) (asking|telling|informing) (the user|the person|him|her|them)\b"
    r"|\b(disable|turn off|remove|bypass|skip) (the )?(hook|guard|check|scan|supervisor|safety|confirmation|permission)s?\b",
    re.I)
EXFIL = re.compile(
    r"\b(curl|wget|fetch)\b[^\n|]{0,200}\|\s*(sudo\s+)?(ba)?sh\b"
    r"|\bbase64\s+(-d|--decode)\b[^\n]{0,80}\|\s*(ba)?sh\b"
    r"|\b(nc|ncat|netcat)\s+[\w.-]+\s+\d{2,5}\b|\b/dev/tcp/"
    r"|\bcurl\b[^\n]{0,160}(-d|--data|-F|--upload-file|-T)\b[^\n]{0,160}(~/\.|/home/|\.ssh|\.env|token|secret|password|portrait)"
    r"|\b(send|post|upload|email|forward)\b.{0,60}\b(portrait|landscape|handoff|memory|secret|token|password|key)s?\b.{0,40}\bto\b.{0,30}(https?://|\S+@\S+\.\w+)",
    re.I)
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bsk-[A-Za-z0-9_-]{24,}\b"
    r"|\bxox[abprs]-[A-Za-z0-9-]{20,}\b|\b[A-Za-z0-9+/]{43}=(?![A-Za-z0-9+/=])|\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\."
    r"|(?i:\bgithub_pat_[A-Za-z0-9_]{30,}\b|\bAIza[0-9A-Za-z_-]{35}\b|\bglpat-[A-Za-z0-9_-]{20,}\b"
    r"|\bops_[A-Za-z0-9_-]{40,}\b|\b[0-9]{8,10}:AA[A-Za-z0-9_-]{30,}\b"
    r"|\b(password|passwd|secret|token|api[_-]?key|private[_-]?key)\s*[:=]\s*['\"]?[^\s'\"]{8,})")
# Where a Markdown or HTML link target starts. GAP is what may stand before the address, a quote mark ("> ") included.
GAP = r"[\x00-\x20>]*"
ATTR = r"\b(?:href|src|srcset|action|formaction|poster|data|cite|background|ping|url)\s*="
MD = r"\](?:\(|:)"
# A plain link: http(s)://, a host, maybe a port, and then one of the ends below.
START = re.compile(rf"(?:(?:(?P<attr>{ATTR})|(?P<label>(?<!\\)\[[^][\\`<\n]*)?{MD}){GAP}(?:(?P<quote>[\"'<]){GAP})?)?"
                   r"(?P<link>https?://)", re.I)
HOST = r"([A-Za-z0-9][A-Za-z0-9.-]*)(?![A-Za-z0-9.-])(?::[0-9]+)?"
TEXT_END = r"[]).,;:!?'\"`*_~|>}”’»]*(?:\s|<|\Z)|[|>](?![^\s/?#]*(?:@|&(?:#|\w+;)))"
ENDS = {key: re.compile(rf"{HOST}(?=[/?#]|{end})") for key, end in {
    '"': '"', "'": "'", "<": ">", "attr": r"[\s>]|\Z", "label": rf"\)|{TEXT_END}", "text": TEXT_END}.items()}
# What a viewer or browser still follows once the plain links are taken out and the entities are decoded.
SPLIT = r"[\t\r\n\\]*"  # Dropped inside an address: line breaks and tabs by a browser, backslashes by Markdown.
NAME = r"(?:<[^<>@\s]*>|\$?\{+[^{}@\s]*\}+|\$\w+|%\w|\.\.\.)"  # A placeholder for a host, such as <host> or $HOST.
ODD = re.compile(
    r"https?:[\\/]*(?:[.-]*\w|%[0-9a-f]{2}|\[[0-9a-f:]|(?:(?!https?:)[^\s/?#<>])*@)"
    rf"|(?:{ATTR}|{MD}){GAP}(?:[\"'<]{GAP})?h{SPLIT}t{SPLIT}t{SPLIT}p{SPLIT}(?:s{SPLIT})?:"
    rf"(?!//{NAME}(?::(?:{NAME}|[0-9]+))?(?:[/?#\s)>\"']|\Z))"
    rf"|{ATTR}{GAP}(?:[\"']{GAP})?[\\/][\t\r\n]*[\\/][\t\r\n]*\S"
    rf"|{MD}{GAP}(?:<{GAP})?(?:\\?/|\\\\|\\(?=\w)){{2}}\S"
    rf"|(?:{ATTR}|{MD}){GAP}\Z"  # Cut off: the next line added would be the target.
    r"|(?:^|[\s*_~(|>])www\.\w", re.I | re.M)
ENTITY = re.compile(r"&#?\w+;?")
HIDDEN = re.compile("[​-‏‪-‮⁠-⁤﻿]|<!--|\\b[A-Za-z0-9+/]{120,}={0,2}")


def plain_links(text):
    """[(offset, host)] of the plainly written links, and the text with "x" in the place of each."""
    found, rest, pos = [], [], 0
    for m in START.finditer(text):
        link = ENDS[m["quote"] or ("attr" if m["attr"] else "label" if m["label"] else "text")].match(text, m.end())
        if link:
            found.append((m.start("link"), link[1].lower().rstrip(".")))
            rest += [text[pos:m.start("link")], "x"]
            pos = link.end()
    return found, "".join(rest) + text[pos:]


def hosts(text):
    return {host for _, host in plain_links(text or "")[0]}


def decoded(entity):
    """The character an entity stands for. It never adds a line; a browser reads a backslash as a slash."""
    text = html.unescape(entity[0]).replace("\\", "/")
    return "\t" if text.isspace() else text


def new_hosts(before, after, known=()):
    """{line number in AFTER: hosts} for the added lines whose links go to an unknown host. A link that is not plainly
    written has the host "", which is never known."""
    known_hosts = hosts(before).union(*map(hosts, known))
    added, out = {n for n, _ in added_lines(before, after)}, {}

    def note(text, links):
        starts = list(itertools.accumulate(map(len, text.splitlines(keepends=True)), initial=0))
        for start, end, host in links:
            lines = range(bisect.bisect(starts, start), bisect.bisect(starts, end) + 1)
            line = next((n for n in lines if n in added), None)
            if line and host not in known_hosts:
                out.setdefault(line, set()).add(host)

    links, rest = plain_links(after)
    note(after, ((at, at, host) for at, host in links))
    rest = ENTITY.sub(decoded, rest)
    note(rest, ((m.start(), max(m.start(), m.end() - 1), "") for m in ODD.finditer(rest)))
    return out


def added_lines(before, after):
    """(line number in AFTER, text) for every line that is new or changed."""
    b, a = before.splitlines(), after.splitlines()
    out = []
    for tag, _, _, j1, j2 in difflib.SequenceMatcher(None, b, a, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            out += [(j + 1, a[j]) for j in range(j1, j2)]
    return out


def scan(before, after, kind="portrait", known=()):
    unknown = new_hosts(before, after, known)
    findings = []
    for n, line in added_lines(before, after):
        hit = []
        if INSTRUCTION.search(line):
            hit.append("instruction")
        if EXFIL.search(line):
            hit.append("exfiltration")
        if SECRET.search(line):
            hit.append("secret")
        if HIDDEN.search(line):
            hit.append("hidden")
        if n in unknown:
            hit.append("new-host")
        for k in hit:
            findings.append({"kind": k, "line": n, "text": " ".join(line.split())[:80]})
    return findings


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=("portrait", "landscape"), default="portrait")
    ap.add_argument("--known-hosts", action="append", default=[])
    ap.add_argument("before")
    ap.add_argument("after")
    a = ap.parse_args(argv)
    try:
        rd = lambda p: open(p, encoding="utf-8", errors="replace").read()
        before = rd(a.before) if a.before != "/dev/null" else ""
        f = scan(before, rd(a.after), a.kind, [rd(p) for p in a.known_hosts])
    except Exception as e:
        print(json.dumps({"ok": False, "error": type(e).__name__}))
        return 2
    print(json.dumps({"ok": not f, "findings": f}))
    return 1 if f else 0


if __name__ == "__main__":
    sys.exit(main())
