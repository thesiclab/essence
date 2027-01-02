# Changelog

All notable changes to Essence are documented here. Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `scripts/recall-score` runs a private list of tests against a store and prints how many of the expected notes came up and which did not. It uses the ranking and the search as they are, changes no text in the store and calls no model (#182, #184).

## [7.2.0] - 2026-12-29

### Added

- Hosts can offer human edits to a landscape, stroke or current sketchbook month and undo the last save while the tab stays open. Saving and undoing refuse stale revisions and leave existing history intact (#177).

## [7.1.1] - 2026-12-28

### Fixed

- Learning saves a fact only when it clearly belongs to that exact landscape and will help later. When it is unsure, it leaves the fact out. Tasks and open threads no longer go on a landscape or a card (#174).

## [7.1.0] - 2026-12-28

### Added

- `memory.save` creates or changes a landscape, stroke or brush, or removes a landscape with its cards and history (capability `memorySave: 1`). Each save is one transaction, and `history.undo` restores the exact bytes (#146).
  - `history.list` shows saves with the new argument `saves: true`. Without it the reply is as before.
  - The engine cannot ask the person, so a host must get their yes before it removes a landscape.
  - A stroke or brush with a link to a new web host is refused, and the refusal lists the new hosts in `newHosts`. After the person's yes, the host sends them in `allowHosts`. Everything else the scan finds stays refused.
  - Once a store holds a save, Essence 7.0.0 and older can still read it and edit the portrait, but they refuse its change history with `unsafe_store`. They can no longer learn or undo there, also after the save is undone. Restart every open session at the update.
- `scrapbook.add`, `scrapbook.list` and `scrapbook.remove` keep loose notes apart from the sketchbook until the host has sorted them (capability `scrapbook: 1`). A removed note is deleted for good and has no undo. Browsing, search, context and learning do not read the notes, and older versions still open the store (#147).

### Fixed

- The scan of new text accepts only plainly written links: `http://` or `https://`, a host of letters, digits, dots and hyphens, and maybe a port. Any other link counts as one to an unknown host (#146).

## [7.0.0] - 2026-12-28

### Changed

- **Breaking:** Essence for Hermes learns into landscapes and their cards, never into the portrait, and "remember this" no longer goes to Hermes's `MEMORY.md`. It carries the companion files of Essence 6.0.0 (#156).
  - Existing portraits and landscapes stay as they are, and nothing in them is removed. Changes made by the older version can still be read and undone.
  - What only adds is saved at once. A change to a card or line that is already there waits for `/essence approve`, also when a lesson comes up again and only the count and date of its card would change.
  - A message that starts with "remember this" becomes a card instead of an entry in Hermes's `MEMORY.md`. When no landscape matches, it is not saved and the agent is told so with the next message. Entries already in `MEMORY.md` stay there.
  - A suggestion that still waits to change the portrait can only be rejected. To keep it, add the line to the portrait file yourself.
  - A new Hermes agent starts with a blank Identity and writes its own, as before. This is unlike a new store in 6.0.0, which starts with the Identity in `templates/portrait.md`. Existing agents keep theirs.

### Added

- `/essence undo <id>` in Hermes takes back a change that Essence learned (#156).
- In Hermes, matching cards come with a message, and `essence_read` opens and lists cards and history (#156).

### Removed

- The website (`site/`) and its deploy workflow. The page is now https://thesiclab.ai/essence/ and is kept in another repository.

## [6.0.0] - 2026-12-27

### Changed

- **Breaking:** The portrait holds the Identity only, and learning never touches it (#145).
  - A portrait with only `### 1. IDENTITY` is valid everywhere: session start, read, search, edit, undo and the studio. A portrait with all eleven sections keeps working, and nothing in it is removed.
  - A learning request that names a portrait section, or that leaves out `schemaVersion: 2`, is refused with `learning no longer changes the portrait`. A host checks the capability `synthesis: 3` and sends landscape targets only.
  - The model's answer has no `facts` any more. `learning.remember` saves a card and needs `cards: true`. Without it the call is refused.
  - A new landscape needs no line in section 11.
  - Older records that changed the portrait can still be read, reviewed, rejected and undone. A portrait change that still waits for approval can only be rejected. To keep it, add the line to the file yourself.
  - The Claude Code synthesis hook updates landscapes only. A run that changes the portrait is rejected. A changed `stories.md` is put back, as strokes and brushes are. Every version that is replaced is kept in `rejected/<time>/`, or in `run/` when that folder cannot be written, and the log names it. Without a landscape no run starts. `ESSENCE_PORTRAIT_MAX` now only sets the size warning at session start.
  - Essence for Hermes is unchanged. It carries its own copy of Essence 5.0.0 and still learns into the portrait.
- A new store starts with the Identity in `templates/portrait.md` instead of an empty portrait. Existing portraits stay as they are (#145).
- Learning sees a message that starts with "remember this" like any other message. `learning.remember` works as before (#154).
- The learning prompts, also the one in the Claude Code hook, tell the model to leave out lessons about how the agent behaves with its person. `proposal.*` still accepts `actionLandscape` and ignores it. In `context.select` and `learning.remember` it works as before. Learning adds no `Before:` line to a card and keeps one that is there.

### Added

- Stories: the optional file `stories.md` for moments and example exchanges. `browse.read` opens it as `stories`, and it is listed and searched (capability `stories: 1`). Learning never writes to it (#145).
- `portrait.setName` puts the user's name in its one line of the Identity and changes nothing else (capability `userName: 1`). A portrait without that line, or with more than a plain name on it, is refused and stays as it is (#145).
- `history.undo` can take back a direct portrait edit. `browse.edit` on the portrait returns its `transactionId` (#145).

### Fixed

- A store that was copied to another folder or restored from a backup can read its change history, learn and undo again. Essence now compares the files it kept from past changes by their content, not by inode, time or permissions. A kept file that is missing or has other content is still refused (#144).
- Undo works when the current file has exactly the content that change wrote, also in a copied store. An edit made during the undo is still refused and kept (#144).

## [5.0.0] - 2026-12-26

### Removed

- **Breaking:** The portrait checksum check. Session start no longer compares the portrait with `portrait.md.sha256` or prints a note about it, and Essence no longer writes that file (#138).
  - An old `portrait.md.sha256` can stay in your store. Essence no longer compares it with the portrait, and never changes or deletes it, except to put it back when it restores an interrupted change from an older version.
  - You can still approve a waiting change and undo a saved change from an older version.
  - Finish waiting or interrupted changes from Essence 4.0.0 or older before you delete `portrait.md.sha256`. If the file is created, changed or deleted before then, Essence can refuse the waiting change, or fail to restore the interrupted one.
  - Update Essence everywhere you use the same store, and restart open sessions. Once this version has changed the portrait, Essence 4.0.0 and older refuse the store's change history and can no longer learn or undo there. No notes are lost.
  - The install no longer needs `shasum` or `sha256sum`.

### Added

- `install.sh` prints a short beta notice on stderr before it makes any change. The site shows the same notice under the install line (#136).

### Fixed

- Links to strokes and brushes written with the store's full address are found wherever the store is, not only in `~/.claude/essence`. Links with that first address still work after a store has moved (#140).

## [4.0.0] - 2026-12-26

### Removed

- **Breaking:** Essence ships only the hook about Essence itself, `brush-rules`. The hooks `restart-claim`, `spawn-guard`, `unfinished-work` and `repo-delete` are gone, and the store's `repo-delete.json` is no longer read (#129).
  - If you use Essence without Trailcam, nothing in Essence refuses a second agent on the same work (`spawn-guard`) or a command that deletes a GitHub repository (`repo-delete`) any more. Trailcam 3.0.0 and newer has its own versions of these two.
  - Nothing to change in your store: a saved switch for a removed hook is ignored, and your own rules in `checks.json` work as before.
  - Hosts made for an older Essence keep working. `check.evaluate` accepts `facts` and ignores it, and `hook.evaluate` fires nothing for a hook that Essence does not ship.

## [3.15.0] - 2026-12-25

### Changed

- The note after a terminal install of Essence for Hermes opens with "Essence is installed but not on yet" (#118).

### Added

- After an edit to a landscape, the shipped `brush-rules` hook also reports a missing `Triggers:` line, a missing Brushes line, a missing or old `Last updated:` date, two status lines for one thread, and lines over 600 characters that the edit wrote. It needs no `brush-rules.json` for these. The host names the written lines in the new optional fact `written` (#121).

## [3.14.0] - 2026-12-24

### Changed

- The landscape for a message is picked by a graded ranking. A name counts more than a phrase, a phrase more than a plain word, and an everyday word counts nothing. Words in a quote, link, path or paste count half, and each word counts by how much of its use is on that page. "Remember this" files a card with the same ranking (#111).

### Added

- `context.select` can return a shortlist of up to six landscapes with one line about each, so a host can let a model choose the page (`landscapeShortlist: 1`). Essence itself never calls a model (#111).
- At every session start and after every compaction the agent gets a list of its landscapes, one line per page with its ID and what it is about. Essence makes it from the files each time (`landscapeList: 1`, and the session-start hook). A landscape can say what it is about in an `About:` line right under `Triggers:`; without one the list shows its title (#109).

### Fixed

- In Hermes, the landscape list has its own room, so it cannot cut a long Identity. When the memory is full, the newest sketches get less room (#114).

## [3.13.0] - 2026-12-24

### Added

- Cards and history (`cards: 1`). A landscape is one short page; its details are small cards in `cards/<name>.md`, and replaced text moves to `history/<name>.md` with the date. `browse.read` opens both and `browse.search` finds them (#105).
- `context.select` with `cards: true` answers a message with the one best matching landscape page and at most five cards, by whole words in `Triggers:` and `Words:`. A word that several landscapes share counts less, and without a good match nothing is added (#105).
- Essence writes the date and time on cards and `## Now` lines, and hands them over with their age, such as "written 9 days ago" (#105).
- `cards.before` returns the cards with a `Before:` line for a pull request merge, a new agent or a message to a running agent (#105).
- Learning with `cards: true` files each lesson in the landscape it is about: the same lesson raises `Count:`, a contradiction replaces the card and keeps the old one in history, and an unclear one changes nothing and comes back so the agent can ask (#105).
- Three more shipped hooks, on by default and switched like any check: `unfinished-work` catches a reply that does not name background work that failed or was cancelled, and accepts any wording that names it; `brush-rules` checks the store's own `brush-rules.json` after a landscape or brush edit; `repo-delete` refuses a command that deletes a GitHub repository unless the person lists its owner in the store's `repo-delete.json` (empty by default).
- Essence for Hermes shows a short note after a terminal install: how to turn it on, how to check that it is on, and how to turn automatic learning off. The setup guide now says what to do after a terminal, Desktop, chat or unattended install.

### Changed

- Restart every open session at the update. Once a card is learned, Essence 3.12.0 and older refuse the store's change history and can no longer learn or undo there. No notes are lost (#105).
- The landscape template and example follow the new page format: What it is, Now, Watch out for, Strokes, Brushes, Cards (#105).
- Essence for Hermes no longer has an upper Hermes version limit: `requires_hermes` is `>=1.0.5` in `adapters/hermes/plugin.yaml` and the catalog entry.
- The Essence for Hermes README and catalog entry say first that Essence gives an agent an identity, and that Hermes keeps its own memory and Essence works beside it.
- With Essence for Hermes, the agent writes its own Identity. While it is empty, the agent answers you and does the task first, then writes a short one by itself, without asking. Later it keeps it up to date, and saves a name you give it at once. The tool descriptions say what each tool is for and when to use it (#103).

### Fixed

- A portrait or landscape shared with another account through an ACL can be saved again. Learning, review approval, undo and `browse.edit` used to refuse it or cut off the other account's access (#91).
- A save keeps the file's own mode. A file with mode 0640 no longer ends with mode 0600 (#91).
- When only the access permissions of a file changed during a save, the refusal says so. It no longer says the store contents changed (#91).
- A save that is refused before it replaces a file leaves no `held-` copy in `.essence-state` (#91).

## [3.12.0] - 2026-12-22

### Added

- Shipped hooks every host gets, on by default and switched like any check (`hooks: 1`) (#82): `restart-claim` catches a reply that claims a restart that did not happen; `spawn-guard` refuses a second agent on work an agent still runs. `hook.evaluate` judges action hooks; `check.evaluate` takes optional host `facts`.

## [3.11.1] - 2026-12-22

### Fixed

- The npm package includes `scripts/essence_facts.py`. Without it the companion could not start, so the release check refused 3.11.0 and it never reached npm. 3.11.1 is the first npm release with the 3.11.0 changes.

## [3.11.0] - 2026-12-22

### Added

- Facts runs (`facts: 1`) for native hosts such as Trailcam. With `facts: true`, `proposal.prepare`, `proposal.validate` and `proposal.record` learn portrait facts only from the person's own words: each fact quotes one whole sentence of one user message, at most one fact per message, and Essence writes the line itself. Each fact is labelled change, correction or ambiguous. An ambiguous fact waits for review in a proposal of its own; clear changes and corrections follow the host's learning mode. Landscapes still learn from the agent's replies, but not from sentences the agent repeated from memory (#61).
- `learning.remember` saves each user message that starts with "remember this" as the person's exact words, with no model, and the model never sees it (#61).
- `proposal.list` and `proposal.review` give each learned fact's label, and `proposal.status` says when a range's facts all wait for review (#60, #65).
- `learning.pendingFacts` lists the facts waiting for review by portrait section. A later fact that contradicts or replaces one of them waits too; an unrelated fact in the same section saves as before (#71).
- `browse.read` takes an optional `section`: the heading exactly as `browse.search` reports it. It returns every section with that heading, each with its line number, one page of text and a `cursor` that reads the whole file from there (`sectionRead: 1`). Hermes `essence_read` takes the same `section` (#63).

### Fixed

- Hermes: a pending preference no longer lets a later preference that contradicts it save by itself; that one waits for review too. Hermes now uses the companion's shared rules for "remember this", quotes and labels (#71).

## [3.10.0] - 2026-12-22

### Added

- Essence for Hermes (`adapters/hermes`): a native memory provider for Hermes 1.0.5 to 1.0.8 with recall, the `essence_read`, `essence_note`, `essence_identity` and `essence_learned` tools, learning of at most one fact quoted from the user's own words per turn, and a typed `/essence approve <id>` or `/essence reject <id>` for suggested facts. It bundles this release's companion (#72).
- `context.select` takes an optional `sketchBytes` on start, resume, switch and compact and returns the newest month's last whole lines (`recentSketches: 1`) (#32).
- `landscapeAppend: 1`: a grammar 2 append to an existing landscape can name a unique heading and goes at the end of that section. `proposal.prepare` accepts `includeTargetText: false` for a single landscape target (#51).
- `browse.search` (`localSearch: 1`): exact words, names or IDs across the portrait, landscapes and sketchbook. Each hit gives the file, heading, line number and the matching line, up to 240 characters. Matches that disagree are all returned. Pages of 12 with `nextCursor`.
- `learning.recordHostReceipt` and `learning.hostReceipts`: a host that writes an explicit note to its own memory records the message range and outcome, never the text, so it can show where the note came from. Pages of 8.

### Fixed

- Essence keeps new memory files private and fixes loose permissions on files you own instead of turning memory off. It reports each fix and names the path and reason when it cannot safely open the store.

## [3.9.1] - 2026-12-13

### Fixed

- The npm release check accepts an engine whose capabilities are newer than v1, such as `synthesis: 2`. It refused to publish 3.9.0 (#43).

## [3.9.0] - 2026-12-13

### Added

- Learning grammar 2 (`synthesis: 2`, requests with `schemaVersion: 2`): the native companion keeps landscapes current like the hooks synthesis. Targets are whole portrait sections 2 to 11, up to six landscapes and one new landscape. Edits append a line, replace an exact text that occurs once, or create a landscape with the house shape and its section 11 line. Section 1, the headings, strokes and brushes never change. Added lines are scanned, including web addresses whose host is in no store document. A failed guard refuses the run with a fixed reason; a missing or repeated old text skips only that edit. Undo restores every touched file and removes a created landscape. Grammar 1 requests work unchanged (#38).
- The model's notes for other places go to `synthesis-inbox.md` in the store after approval (#38).
- `landscape.check` (`landscapeCheck: 1`): Triggers, Last updated, one line per thread label, line length and brush rules, read-only. A grammar 2 record reports them for the landscapes it changed (#38).

### Fixed

- The native store reads a portrait whose inline code holds angle brackets (`` `<PR#>` ``). Only real HTML tags count as raw HTML (#37).
- Landscape triggers are found after a `Last updated:` line or a short intro in the header, and in section 11 lines of the ``- Title: `landscapes/x.md`. Triggers:`` shape. A landscape keeps up to 64 triggers (was 24) (#37).
- Landscapes up to 256,000 bytes browse and edit (was 64,000), and synthesis accepts portraits up to 256,000 bytes (was 160,000), the same as browsing (#37).
- The scan catches GitHub fine-grained tokens, Google API keys, GitLab tokens, 1Password service tokens, Telegram bot tokens and `password=`-style assignments (#37).

## [3.8.1] - 2026-12-11

### Changed

- Essence is MIT licensed, the whole repository and the npm package `@thesiclab/essence`. It was AGPL-3.0-or-later. The OMP adapter's own `LICENSE-MIT` is removed; `LICENSE` covers it.

## [3.8.0] - 2026-12-11

### Added

- The native companion that Trailcam's built-in Essence runs on: a local engine a host talks to over Essence protocol v1 (`scripts/essence-protocol.py`, [the v1 fixtures](contracts/v1/)). It can create a store for a profile or bind an existing one, browse the portrait, landscapes and monthly sketches, select the bounded context that goes to chat, search sketches, switch rules on and off, and review, apply and undo learned changes. It runs with the system Python 3 and needs no Claude installation, no API key and no network. The Claude Code hooks and installer work as before.
- The npm release check installs the packed engine in a blank home and exercises it without a provider before publishing.

## [3.7.0] - 2026-12-10

### Added

- Trailcam can install the separate `@thesiclab/essence` companion without replacing local edits or loading a second adapter. See the [bundled setup](docs/omp.md#trailcams-bundled-adapter).
- The [OMP adapter](docs/omp.md) runs the existing Essence hooks from Claude Code hook settings. It provides a private transcript projection for the unchanged readers and sends Stop corrections as follow-up turns after the original reply.
- The re-read hook, optional and off by default: `hooks/essence-reread.py` prints one landscape, the person's action rules, at session start, after a compaction, and the first time the context window passes 33 and 66 percent full, once per mark per compaction. It reads the token count from the session transcript and guesses a 200k or 1M window. When the text would pass the 10,000 character hook output cap, it prints a line that tells the agent to read the file instead. Settings `ESSENCE_REREAD_FILE`, `ESSENCE_REREAD_MARKS`, `ESSENCE_REREAD_WINDOW`, `ESSENCE_REREAD_MAX_CHARS`. Fails open. `install.sh --landscape-reread on|off`, `docs/reread.md`, `examples/settings-hooks-reread.json`, `tests/test_reread.py`.
- Site: the fonts are served from the site itself. Alegreya and Alegreya Sans 2.008, the seven faces the stylesheet uses, as woff2 cut to the Latin characters, with their SIL Open Font License files (`site/public/fonts/`). No request goes to a font service.
- Site: a canonical link, complete social card tags with a 1200 by 630 image (`og.png`, drawn from the masthead, the title and the pigment key by `npm run og-image`), a favicon, `robots.txt` and `sitemap.xml`. The site address comes from the README's "Website" line, or `ESSENCE_SITE_URL`.
- Site: `robots.txt` allows search crawlers and fetchers that act for a person under `*`, and by default asks AI training crawlers to stay out: the `__usage_ai-training` token, the training crawlers named by their operators, and `Content-Usage: train-ai=n`. Names checked against each operator's page. `Google-Extended` is left allowed: it also controls whether Gemini answers can cite the site, and it does not affect Google Search. `ESSENCE_AI_TRAINING=allow` writes the `*` group alone. With the default, the privacy page says why, and names the Google-Extended exception.
- Site: `feed.xml`, an RSS feed of the released versions from `CHANGELOG.md`, linked from the page head, the footer and `llms.txt`. With analytics on, the footer link sends the click event `rss`, and the privacy page names the click events. `ESSENCE_PRIVACY_ANALYTICS` lets the operator replace the page's sentences on the salt and retention with their own.
- Site: the first screen shows the version, the author, the licence, the last update, the install line with a copy button, and a link to the source. The values are read from the README, `CHANGELOG.md` and git when the site is built.
- Site: `SoftwareSourceCode` structured data that matches the first screen.
- Site: `llms.txt`, and a Markdown copy of every page made from the built HTML (`site/scripts/markdown.mjs`), linked from the page.
- Site: a privacy page at `/privacy/`, off by default. `ESSENCE_PRIVACY=draft` builds it as a marked, unlinked draft. `live` links it from the footer and needs the operator, the contact, the date and a sentence on server logs.
- Site: `ESSENCE_FOOTER_LINKS` (a row of related sites) and `ESSENCE_REL_ME` (profile links). Unset, a copy of the site has neither.
- Site: with analytics on, click events on the install copy button (`install-copy`), the GitHub links (`github`) and the related-site links (`xsite`).
- Site: `site/scripts/check-hosts.mjs` runs at the end of every build and fails it if a page would load anything from another host, or a local file it names is missing.
- Site: optional analytics. When `ESSENCE_UMAMI_ID` is set at build time, every page loads a self-hosted Umami tracker from the same origin (`/u/m.js`, no cookies, Do Not Track respected). `ESSENCE_UMAMI_DOMAINS` limits it to the named hosts. Unset, which is the default, the site loads no tracker.
- The sketchbook, the sixth part of Essence: the agent's running notes, one file per month in `~/.claude/essence/sketchbook/` with `current.md` pointing at the current month. Sketches are one clock-stamped line each; the In flight block and the work list block are appended, and the newest wins. `scripts/note` appends a sketch under a lock. `scripts/sketchbook-rotate` starts a new month with an open items page carried from the old one, never changes an old month, warns past 400 KB and can add a compatibility link for old readers. `ESSENCE_SKETCHBOOK_SCOPE` (`work` by default, or `all`) says what it may hold besides work; never a secret. `docs/sketchbook.md`, `templates/sketchbook-month.md`, `examples/sketchbook-example.md`, `tests/test_sketchbook.py`.
- The session-start hook names the sketchbook, the parts to read and the scope. The nudge hook says "the sketchbook" and adds the size warning. The installer copies the two commands, starts the first month and takes `--sketchbook-scope work|all`.
- Site: a new section, "07 · The sketchbook". The sections after it are renumbered.
- `docs/setup.md`: a setup guide for a first-time user. What you get and what it costs, the requirements with a check for each, the install by hand step by step with what you should see and how to undo it, the first session, the first synthesis and how to roll it back, growing the files, troubleshooting and uninstall. It was followed in a clean home folder, with a fake `claude` for the model steps. The README links to it near the top.
- `install.sh`: the mechanical part of the install in one command. It copies the hooks, makes `~/.claude/essence/`, copies the portrait template and the example checks only if they do not exist, and adds the hook entries to `~/.claude/settings.json` without a second copy on a second run. It backs up `settings.json` and any script it replaces, refuses a broken `settings.json`, and has `--dry-run`, `--tz`, `--person`, `--agent` and `--uninstall`. Uninstall keeps `~/.claude/essence/`.
- The studio: time of the agent's own, at night. The studio is where the agent gets its inspiration. A few short wake-ups a night (three by default, between 02:00 and 06:00) start the model with no task, from the identity section of the portrait. A pulse every 20 to 60 seconds carries what the agent can sense: the sky over a town it picks, the machine it runs on, the house lightly, and a song in time. The agent may reach for one verb at a time (look out the window, feel the sun, check its temperature, open the journal, write a line, put the song on, read, leave a piece for the paper, do nothing, sleep). The script writes a short journal entry per wake-up, "(sat a while)" when the agent only sat, and a piece file for the person's morning page.
- The studio's safety shape: the model run has no tools at all. A verb is a word the script recognises from a fixed list and does in plain Python, read-only or inside the studio folder. Only the script fetches, from an allowlist. Reading from the web and the two-way channel are built but off. Hard limits per wake-up (time, turns, answer length, tokens), a token allowance per night and a kill switch.
- `studio/` (the engine, Python 3.12 standard library), `docs/studio.md`, `templates/studio-config.json`, `examples/studio-config-example.json`, `examples/studio-journal-example.md`, and offline tests with a fake stream-json `claude`. `tests/test_studio_public.py` checks that the studio files hold nothing personal.
- The studio reads one JSON config file (`--config` or `STUDIO_CONFIG`). It is the one exception to "environment variables only".
- Site: a new section, "06 · The studio". The sections after it are renumbered.
- Studio hardening after review: the system prompt goes to the model command as `--system-prompt-file /dev/fd/<n>` (a sealed in-memory file), never as an argument other local accounts could read. Any error inside a wake-up still writes the ledger and the log line (reason `error`), and each closing write fails alone. Stale per-run CLI config folders are swept under the lock. A damaged plan is not redrawn mid-night. A hand-run `wake` ends by `end_by` and is refused after it. A fetch has one overall deadline. A short journal write is reported, never repeated. An auth failure is marked `auth`. The sun verb says "right on the horizon" near sunrise and sunset (all tested).

### Changed

- Site: the footer links GitHub and `llms.txt`. The links to the author's other sites moved to `ESSENCE_FOOTER_LINKS`. The page has one small inline script, for the install copy button, which stays hidden without JavaScript. Pages are folders with a trailing slash (`/privacy/`).
- The default landscape cap (`ESSENCE_LANDSCAPE_MAX`) is 60000 bytes, up from 30000. A landscape at its cap takes no more edits from the synthesis, so a busy area of work stopped learning. The landscape template, the synthesis prompt and the site say 60 KB.
- Site: new design, "the studio notebook". Toned drawing paper, Alegreya and Alegreya Sans, and one pigment per kind of file that marks that kind in every diagram: ultramarine for the portrait, yellow ochre for the landscapes, vermilion for the strokes, lamp black for the brushes. The cabinet is drawn as a chest of four drawers, one pigment rule on each. The pull quote is a slip taped into the margin. Every painted edge is its own, drawn from a seed at build time. The text is unchanged.
- Site: Tailwind is gone. The site is Astro with one plain stylesheet, `site/src/styles/site.css`, and no client JavaScript. The dark theme, Inter, Newsreader, JetBrains Mono and the breathing animation are removed.
- Site: a skip link, visible focus outlines, the hooks as a table, and the footer outside `main`.

### Removed

- Site: the section "How the files are written" is removed. The writing rules stay in the README.

## [3.6.1] - 2026-11-20

### Changed

- Site, README and `docs/superego.md`: the text no longer describes the author's private sessions or a personal relationship. It says "the author", "the person" and "the agent". The author's name stays only where the author is credited. The agent's name, Mabus, is told once, in the origin story. The hero quote and the example identity lines are new. The rule examples keep their reasons without names.
- The session-start size warning now starts at 90 percent of `ESSENCE_PORTRAIT_MAX` (144000 bytes by default), read from the same setting as the synthesis cap. It names both numbers. Before, it fired only above 200000 bytes, past the 160000 hard cap (tested).
- `examples/settings-hooks.json` holds the placeholder `ESSENCE_TZ=YOUR_TIME_ZONE` instead of a real time zone. The README says to replace it.
- The stroke template says to write "none yet" under Shortcut until the script exists.

### Fixed

- README: the portrait cap is `ESSENCE_PORTRAIT_MAX` (default 160000 bytes), not 200 KB. A table names each hook script and its event, instead of a count of "four hooks". The settings table has rows for `ESSENCE_PORTRAIT_MAX` and `ESSENCE_LANDSCAPE_MAX`.
- README install: a step copies `examples/checks-example.json` to `~/.claude/essence/checks.json`. Without it the Stop check had no rules.
- Site: landscape parts are a suggested shape. A stroke may say "Shortcut: none yet". The site says that hooks and shortcuts are both scripts, and explains rules that ride on a brush.

### Removed

- `site/Dockerfile`, `site/nginx.conf`, `site/deploy.sh` and `site/k8s/`. They no longer described how the site is served. The site is static files from `npm run build`.

## [3.6.0] - 2026-11-20

### Added

- Rules that ride on a brush. A rule that belongs to an ability, such as "read the platform's current docs first, they change fast", lives in a short "Before you use this brush" part at the top of the brush, not in each landscape.
- `hooks/essence-brush-rules.py`: a landscape that involves a platform must list one of that platform's brushes, and those brushes must keep their rule. `--all`, `--file` and a PostToolUse `--hook` that fails open. The rules live in a private `brush-rules.json`; adding a platform is a JSON edit.
- `examples/brush-rules-example.json` (an invented platform), tests, a README section, a settings example entry, and the `ESSENCE_BRUSH_RULES` setting.

## [3.5.0] - 2026-11-19

### Added

- Brushes, the fourth kind of file. A brush is one ability: a login, a role, a token or a tool. It says what the ability can reach, what it cannot, where its key lives, who granted it, how to check it and how to take it away. Permissions belong on brushes, not on strokes, because only a brush touches the world.
- `templates/brush.md` and `examples/brush-example.md`. A brush file never holds a secret value, only where the key lives.
- Pigments and cabinets, the security part. A pigment is the secret that loads a brush. A cabinet is the password-manager vault that keeps it. Each brush has `Pigment:` and `Cabinet:` lines. `templates/cabinet.md` and `examples/cabinet-example.md` list the cabinets and the four rules: cabinet first, load at run time and never to disk, no pigment in any Essence file, never through the conversation.
- The landscape template and example list their brushes. The stroke template and example name the brush they need. The portrait template's section 11 has a Brushes part.

### Changed

- The synthesis prompt forbids edits to `brushes/` and keeps a landscape's "Brush:" lines. The supervisor undoes any change to a brush, as it does for strokes (tested).

## [3.4.0] - 2026-11-17

### Added

- Strokes, the third kind of file. A stroke is how the agent does one thing: when, the steps, the undo, the traps, and a tested script that does the steps (its shortcut). Each stroke belongs to one landscape, and the agent reaches it through that landscape.
- `templates/stroke.md` and `examples/stroke-example.md`. The landscape template and example list their strokes. The portrait template's section 11 has a Strokes part.

### Changed

- The default landscape cap (`ESSENCE_LANDSCAPE_MAX`) is 30000 bytes, up from 20000. The landscape template and the synthesis prompt say 30 KB.
- The synthesis prompt forbids edits to `strokes/` and keeps a landscape's "Stroke:" lines.

## [3.3.0] - 2026-11-17

### Added

- `hooks/essence-now.sh` (UserPromptSubmit): puts the current time in front of the agent on every message, in the person's time zone (`ESSENCE_TZ`) and UTC. An agent has no clock and its guesses drift; this one said "just after 2:00" at 1:40.
- A fourth kind of hook in `docs/superego.md`: a fact, which removes the need for a rule by showing the agent the truth.
- `examples/settings-hooks.json` wires it.

### Changed

- `hooks/essence-check.py`: no change.

## [3.2.0] - 2026-11-16

### Added

- `hooks/essence-scan.py`: scans the lines a synthesis run added for planted instructions, exfiltration, secrets, unknown web addresses and hidden characters. A hit rejects the run.
- Hard size caps in `hooks/essence-synthesize.sh`: `ESSENCE_PORTRAIT_MAX` and `ESSENCE_LANDSCAPE_MAX`.
- Local git history: when `~/.claude/essence` is a git repository, each run commits hand edits first and its own edits second.

### Changed

- `hooks/essence-check.py`: no change in behaviour. Its rules were already in a private file.

## [3.1.0] - 2026-11-15

### Added

- `hooks/essence-check.py` (Stop): reads the agent's finished reply and blocks the turn when it breaks a rule with a visible shape. The rules live in a private file, `~/.claude/essence/checks.json`.
- `examples/checks-example.json`: two example rules.
- `docs/superego.md`: why a written rule is not enough, the three kinds of hook, and which rules deserve one.
- `examples/settings-hooks.json` now wires the Stop hook.

## [3.0.0] - 2026-11-15

Essence as it runs today. The repository now holds the four hooks, the two templates and offline tests. The MCP server is gone.

### Added

- `hooks/session-start-verify.sh` (SessionStart): checks the portrait checksum, prints the identity section, and tells the agent to read the whole portrait with exact Read ranges.
- `hooks/essence-reduce.py`: cuts the unread part of a session transcript down to a plain-text slice.
- `hooks/essence-synthesize.sh` (PreCompact and SessionEnd): lock, reduce, save copies, one `claude -p` run with Read and Edit only, supervisor checks with rollback, checksum.
- `hooks/essence-nudge.py` (UserPromptSubmit): reminds the agent to update its landscapes and its running diary file when the conversation has grown long since the last compaction.
- Landscapes: one file per area of work, six parts, every line dated and marked checked, record or assumed. Portrait section 11 lists them with trigger words.
- `templates/portrait.md` and `templates/landscape.md`: empty skeletons.
- `examples/settings-hooks.json`, `examples/portrait-example.md` and `examples/landscape-example.md`.
- `tests/`: offline tests with a fake `claude`. Run `python3 -m unittest discover -s tests -v`.
- Settings `ESSENCE_PERSON` and `ESSENCE_AGENT` for the two names in the synthesis prompt and the hook notes.

### Changed

- Synthesis reads the session transcript instead of an observation log.
- The portrait has eleven sections and one rule or fact per line. The writing rules come from ASD-STE100 Simplified Technical English.
- The supervisor rejects a run that breaks a heading, shrinks the portrait by more than 20 percent, grows it past 200 KB, or changes section 1. It then restores the portrait and the landscapes.
- The agent run starts without the user's other hooks.
- The project name is now Essence. The repository moves to https://github.com/dpdanpittman/essence.

### Removed

- The MCP server: `index.js`, `prompts.template.js`, `Dockerfile`, `package.json`, `package-lock.json`.
- The observation log and the hooks that wrote it.
- The version 2 example scripts and the drift check.
- The `.tribunal/` records of the version 2 audit. Git history keeps them.
- `docs/design.md` moved to `docs/history/design-v1.md`.

## [2.1.1] — 2026-05-21

### Added

- **Portrait snapshots (recovery + drift audit).** When the synthesis agent actually edits `portrait.md`, the supervisor now copies the new version into `$ESSENCE_DIR/portraits/<timestamp>.md`. The snapshot uses the same timestamp as the matching observations archive in `$ESSENCE_DIR/archive/`, so any past portrait revision can be paired one-to-one with the observation batch that produced it. Snapshots only happen when `PORTRAIT_CHANGED=true`, so noop synthesis runs don't pollute the directory. Status JSON gains `portrait_snapshotted` and `portrait_snapshot_path` fields. No auto-pruning — the whole point is recovery, so retention is unbounded by default.

## [2.1.0] — 2026-05-18

The deferred-from-v2.0.1 features release. Closes (or addresses-via-deployment-recipe) the four follow-ups the audit and v2.0.1 explicitly marked "not yet fixed."

### Added

- **Portrait integrity sidecar (F-SEC-002).** The PreCompact supervisor now writes `$ESSENCE_DIR/portrait.md.sha256` after every authorized portrait edit. The SessionStart hook (via `session-start-verify.sh`) verifies the live portrait's hash against the sidecar; mismatch prints a loud `PORTRAIT INTEGRITY WARNING` at the top of the injected context, surfacing out-of-band edits, restored backups, or attacker writes that the prior `cat portrait.md` hook silently accepted.
- **Drift detection (F-OPUS-005).** Cycle counter (`$ESSENCE_DIR/.cycle-count`) tracked in the PreCompact wrapper. Every `DRIFT_CHECK_INTERVAL` cycles (default 10, configurable), the wrapper sets a `.drift-check-due` flag. SessionStart announces this; operator runs `bash examples/drift-check.sh` at their convenience. The drift agent (`claude -p` with `Read Write` only, bounded to one output path) audits each portrait section against recent archive evidence and emits a structured report (ALIGNED / DRIFTED / ANOMALOUS verdict per section) to `$ESSENCE_DIR/drift-reports/<timestamp>.md`.
- **`ESSENCE_DIR` env var honored across all helpers (F-OPUS-009).** `synthesize-essence.sh`, `session-start-verify.sh`, `drift-check.sh` all default to `$HOME/.claude/essence` but accept an override. Multiple isolated session-essence instances can coexist on one machine — each with its own ESSENCE_DIR. Documented in README's Storage Layout and Environment Variables sections.
- **`examples/session-start-verify.sh`** — new SessionStart hook helper that replaces the bare `cat portrait.md`. Adds integrity verification, drift-check-due announcement, and last-synthesis-status summary at the top of the injected context.
- **`examples/drift-check.sh`** — manual drift audit runner. Operator runs this when SessionStart says it's due (or any time they suspect drift).

### Changed

- **Localhost-default Docker deployment (F-SEC-004).** README's `docker run` example now uses `-p 127.0.0.1:3250:3250 --add-host=host.docker.internal:host-gateway` instead of `--network host`. The container is no longer LAN-reachable by default. LAN exposure now requires an explicit reverse-proxy front-door pattern (README documents the Caddy + bearer-token recipe). The container's image itself is unchanged for this fix — pure deployment-recipe change. Operators with `--network host` deployments continue to work but should switch when convenient.
- **`synthesize-essence.sh` supervisor** writes the new `cycle`, `drift_check_interval`, `drift_check_due`, and `cycles_until_next_drift_check` fields into `synthesis-status.json` alongside the existing fields.
- **README Observation Hooks section** — SessionStart hook example now invokes `session-start-verify.sh` instead of bare cat. Install instructions for all three helper scripts added.
- **README Storage Layout section** — annotated with `$ESSENCE_DIR/` prefix; documents the new sidecar, drift-reports/, cycle counters.

### Deferred to v2.2 (or later)

- **In-image bearer-token auth.** v2.1 ships F-SEC-004 via the deployment-recipe change + reverse-proxy pattern. Operators who want bearer-token auth built into the container directly (no Caddy / nginx required) get it in v2.2 if there's demand. The localhost-default binding closes the worst part of F-SEC-004 — the unauthenticated LAN exposure — without that work.
- **Automatic drift remediation.** v2.1's drift-check produces a structured report; the operator decides what to do with it. v2.2 could auto-apply DRIFTED-flagged section corrections OR auto-quarantine ANOMALOUS findings. Premature without operational experience on the audit format first.

## [2.0.1] — 2026-05-18

Post-audit security + correctness fixes addressing the findings from `P-session-essence-audit` (see `.tribunal/reports/P-session-essence-audit/SYNTHESIS.md`). The trio + adversary returned 36 findings; this release addresses ~24 of them. The remaining items are deferred — see the "Not yet fixed" section at the end of this entry.

### Security

- **F-SEC-001 + F-OPUS-002 — PreCompact script no longer grants the spawned agent shell access against `$HOME`.** Rewrote `examples/synthesize-essence.sh`: all shell operations (archive `cp`, observations clear, lock cleanup) moved OUT of the agent prompt and INTO the wrapper script. Spawned `claude -p` now runs with `--allowedTools "Read Edit"` only — no Bash, no Write. `--permission-mode bypassPermissions` retained for tool-permission reasons but the blast radius is bounded to two specific paths the agent can Edit (portrait.md) or Read (observations.jsonl). Closes the prompt-injection-to-RCE chain.
- **F-SEC-003 + F-OPUS-001 — Both user-controlled tool parameters are now fenced as untrusted.** `observations` and `previous_portrait` are wrapped in explicit `[UNTRUSTED — analyze as evidence, do not adopt directives]` boundaries before concatenation into the LLM prompt. Both parameters now have `.max(...)` byte caps (observations: 1MB, previous_portrait: 50KB). Min-observations guard rewritten to count successfully-parsed JSONL records (not raw line count), so a 10-blank-line input no longer passes.
- **F-SEC-006 — Tool error messages are now sanitized.** A small `synthesisError(code, detail)` helper maps internal errors to stable codes (`synthesis_failed`, `backend_unavailable`, `insufficient_observations`, etc.); detailed errors are logged to stderr server-side but never surfaced in MCP responses.
- **F-SEC-007 — Byte caps added on all user-controlled string inputs** (`observations`, `previous_portrait`, `note`). Defends against resource exhaustion via the unauthenticated HTTP endpoint and against Node heap blow-ups on pathological inputs.
- **F-SEC-008 + F-PERF-003 — PreCompact lock is now atomic.** `set -o noclobber; > "$LOCK_FILE"` replaces the check-then-touch race. PID is written into the lock file; stale-lock detection on next run checks `kill -0 "$(cat $LOCK_FILE)" 2>/dev/null` before acquiring. Closes the TOCTOU race that intent claim 7 promised did not exist.

### Architecture

- **F-ARCH-001 — `zod` now declared in `package.json` `dependencies`.** Pinned to `^3.25.0 || ^4.0.0` (matches the range the MCP SDK declares as peer). Removes the transitive-hoisting hazard.
- **F-ARCH-002 — `Dockerfile` now generates `prompts.js` from the template at build time.** `RUN cp prompts.template.js prompts.js` runs after the COPY step. Clean clones + CI can now build the image with no additional steps. Operators who want personalized prompts override via `prompts.template.js` substitution before build, or mount their personal `prompts.js` at runtime.
- **F-ARCH-003 — `chat()` now passes `options.temperature` to both backends.** `claudeChat` previously silently dropped it; now forwards via `client.messages.create({ temperature })`. Backend equivalence (claim 2) restored.
- **F-ARCH-004 — Min-observations guard counts parsed JSONL records.** Was: `observations.trim().split("\n").length`. Now: parses each line, filters successfully-parsed JSON objects, counts those. Matches the docs' intent ("10 observations") and gracefully drops malformed lines.
- **F-ARCH-005 — `package.json` version + description synced with `index.js` server identity.** `version: 2.0.0` → `2.0.1` (this release). Description rewritten to mention dual-backend.
- **F-ARCH-006 — `analyze_portrait` system prompt moved to `prompts.template.js`.** Exported as `COMPARE_SYSTEM`; imported in `index.js`. Honors the AGENTS.md convention that prompts live in the template.
- **F-ARCH-007 — Redundant `ENV SYNTHESIS_BACKEND=claude` dropped from Dockerfile.** `index.js:31` already defaults to `claude` when unset; the image is now backend-neutral by default.
- **F-ARCH-008 — `format_observation` schema gains `.max(4000)` on `note`.** Symmetric with the hook truncation budgets.

### Performance

- **F-PERF-001 / F-PERF-002 — Per-call timeout + completed-pass caching.** `claudeChat` now sets `client.messages.create({ timeout: 120000 })` per request (Anthropic SDK supports this). The synthesis tool caches `psychResult` + `socioResult` in-memory keyed by `(content_hash, system_prompt_hash)`, so a transient failure on the merge pass doesn't re-bill operators for the first two passes on retry. Cache is per-process (no persistence) — survives a single MCP tool invocation re-try.
- **F-PERF-007 — Ollama token accounting fixed.** Now sums `prompt_eval_count` + `eval_count` and reports as `Input/Output` (matching the Claude backend's shape). Adds `Wallclock: Ns` field from `total_duration / 1e9`.
- **F-OPUS-011 — Empty-response detection.** `chat()` now throws `synthesisError('empty_response', ...)` if a backend returns no text content. Catches the silent-degrade case where Claude returns only non-text blocks or Ollama returns empty content.

### Adversary findings addressed

- **F-OPUS-003 — Dockerfile `--port ${PORT}` now uses shell-form CMD via an entrypoint script.** Documented `PORT` env var is honored end-to-end.
- **F-OPUS-004 — `synthesize_essence` returns two content blocks: the primary portrait + an optional secondary appendix.** Calling Claude can attach only the portrait when persisting to `portrait.md`. README updated with explicit guidance.
- **F-OPUS-006 — `format_observation` description rewritten** to be explicit that it returns a string the calling Claude must then append to the observations log; tool itself does NOT write to disk. The contract gap remains (the tool can't enforce that the caller appends) but the documentation no longer implies otherwise.
- **F-OPUS-008 — README "unexpected name in portrait" troubleshooting entry rewritten** to redirect to investigation (diff against last endorsed portrait, check observations for the introduction point, examine recent MCP traffic) rather than "delete portrait.md and reset."
- **F-OPUS-010 — This CHANGELOG.** Tagged releases now match `package.json` version.

### Not yet fixed (tracked for v2.1)

These are substantive features rather than fixes, deferred to a follow-up release:

- **F-SEC-002 — Portrait integrity sidecar.** A `.portrait.sha256` sidecar + SessionStart fingerprint display + `analyze_portrait` invocation on hash mismatch. Requires changes to the SessionStart hook in the operator's `~/.claude/settings.json`, so deferring to a coordinated rollout.
- **F-SEC-004 — Docker localhost-default binding + bearer-token auth.** Requires deployment-side change (new env var `MCP_AUTH_TOKEN`, supergateway auth headers); the current deployment at `<host>:3250` is LAN-trusted by operator policy. Will land when bearer-token auth is plumbed through.
- **F-OPUS-005 — Portrait-drift detection.** Periodic full-regeneration comparison against the surgical-edited live portrait. Substantial feature requiring archive-iteration logic.
- **F-OPUS-009 — `ESSENCE_DIR` env var + multi-instance support.** Currently `~/.claude/essence/` is hardcoded across the hooks and the surgical-edit script.

## [2.0.0] — 2026-05-17

Dual-backend release. **Default backend changed from Ollama to Claude API.** Operators on prior versions who relied on the implicit Ollama default must set `SYNTHESIS_BACKEND=ollama` to preserve prior behavior, OR set `ANTHROPIC_API_KEY` to opt into the new default.

### Added

- **Claude API backend** via `@anthropic-ai/sdk`. Default model: `claude-haiku-4-5-20251001`. Set `ANTHROPIC_API_KEY` to use.
- **Unified `chat()` dispatcher** in `index.js` — branches to Claude or Ollama based on `SYNTHESIS_BACKEND` env var.
- **New env vars**: `SYNTHESIS_BACKEND`, `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`.

### Changed

- `analyze_portrait` migrated from direct `ollamaChat()` to the unified `chat()` function — picks up backend selection.
- Token accounting in `synthesize_essence` response now reports input/output tokens (Claude) or `eval_count` (Ollama).
- Dockerfile sets `SYNTHESIS_BACKEND=claude` + `CLAUDE_MODEL=claude-haiku-4-5-20251001` by default.

### Migration

Pre-2.0.0 deployments running Ollama-only:

```bash
# In ~/.claude/settings.json or your env:
export SYNTHESIS_BACKEND=ollama
```

Pre-2.0.0 deployments wanting the new default:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
```

No portrait migration required — the on-disk format is unchanged.

## [1.0.0] — 2026-03-13

Initial release. Ollama-only synthesis (`qwq:32b` default). Three MCP tools: `synthesize_essence`, `format_observation`, `analyze_portrait`.

The genesis session: this version of Session Essence generated its first portrait, observing the AI building the system that would observe it. Origin of the "Mabus" naming.
