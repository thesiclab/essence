"""The header of a landscape page: its trigger line, its one-line description, and the list made from them.

    # Title
    Triggers: words, that, bring, the, page
    About: One line that says what the page is about.   (optional; without it the title is used)

Standard library only and no other module of ours: the session-start hook runs this file as a command,
`python3 essence_pages.py <store folder> <bytes>`, and prints the same list the native companion returns.
"""
from pathlib import Path
import re
import sys

# Metadata belongs in the header, before document prose. Never scan Markdown
# bodies for authorization: a fenced, commented or quoted example is just text.
# Up to eight plain header lines (Last updated:, a one-line intro) may come before Triggers:, as the hooks
# write it, a > note included. A heading, list, fence or markup line ends the header.
TRIGGER_LINE = re.compile(r'\A(?:[ \t]*\r?\n)*(?:#{1,2} [^<`\r\n]+\r?\n(?:[ \t]*\r?\n)*)?'
                          r'(?:(?!Triggers:)[^\s#<`~*+|-][^<`\r\n]*\r?\n(?:[ \t]*\r?\n)*){0,8}'
                          r'(Triggers:[ \t]*([^<`>\r\n]*))(?=\r?\n|\Z)')
ABOUT_LINE = re.compile(r'(?:[ \t]*\r?\n)+About:[ \t]*([^<`>\r\n]*[^<`>\s])[ \t]*(?=\r?\n|\Z)')
TITLE_LINE = re.compile(r'^#{1,2} (.+)$', re.M)
SLUG = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}\Z')
ABOUT_CHARS = 120


def title(text):
    heading = TITLE_LINE.search(text)
    return heading[1].strip()[:160] if heading else ''


def description(text):
    """The page's About: line, else its title."""
    # A page copied from the template starts with the template's comment.
    text = re.sub(r'\A\s*<!--.*?-->\s*', '', text, count=1, flags=re.S)
    triggers = TRIGGER_LINE.match(text)
    about = triggers and ABOUT_LINE.match(text, triggers.end())
    return about[1] if about else title(text)


def summary(text, slug):
    """What the page is about on one clean line, clipped: no markup or control characters reach the session."""
    line = ' '.join(description(text).split())
    about = ' '.join(''.join(c for c in line if c.isprintable() and c not in '<>`').split()) or slug
    return about if len(about) <= ABOUT_CHARS else about[:ABOUT_CHARS - 1].rstrip() + '…'


def listing(pages, room, rest='essence_read without an id lists them all'):
    """One line per landscape of {slug: text}, in at most `room` bytes; what does not fit is counted."""
    lines = []
    for slug in sorted(pages):
        if slug != 'INDEX':
            lines.append(f'- landscape:{slug}: {summary(pages[slug], slug)}\n')
    if not lines:
        return ''
    head = 'Your landscapes, one page per area of work:\n'
    room -= len(head.encode())
    if sum(len(line.encode()) for line in lines) > room:
        def more(count):
            return f'({count} more left out here; {rest}.)\n'
        room -= len(more(len(lines)).encode())
        kept = 0
        while (room := room - len(lines[kept].encode())) >= 0:
            kept += 1
        lines[kept:] = [more(len(lines) - kept)]
    return head + ''.join(lines)


def main(folder, room):
    pages = {}
    for file in Path(folder, 'landscapes').glob('*.md'):
        if SLUG.match(file.stem):
            try:
                pages[file.stem] = file.read_text(encoding='utf-8', errors='replace')
            except OSError:
                pages[file.stem] = ''
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stdout.write(listing(pages, int(room), 'they are all in the landscapes folder'))


if __name__ == '__main__':
    main(*sys.argv[1:])
