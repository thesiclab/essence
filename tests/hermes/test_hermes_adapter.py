import importlib.util
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[2] / "adapters" / "hermes"
SPEC = importlib.util.spec_from_file_location("hermes_essence_under_test", PLUGIN / "__init__.py")
essence = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = essence
SPEC.loader.exec_module(essence)
from hermes_essence_under_test.learning import ModelRoute, Turn, active_model_route, extract_turn

SAVED = json.loads((PLUGIN.parents[1] / "tests" / "fixtures" / "old-stores.json").read_text())


def typed(text, first=1, last=None):
    return Turn("s1", first, last or first + 1, [{"role": "user", "text": text}])


def model(*edits, seen=None):
    """A model that answers with these (documentId, edit) pairs, as the companion's prompt asks."""
    def ask(system, prompt):
        data = json.loads(prompt)
        if seen is not None:
            seen.append((system, data))
        hashes = {target["documentId"]: target["baseHash"] for target in data["targets"]}
        return {"schemaVersion": 2, "requestHash": data["requestHash"], "suggestions": [], "edits": [
            {"documentId": document, "baseHash": hashes[document], "reason": "The person said so.", **edit}
            for document, edit in edits]}
    return ModelRoute("test-provider", "test-model", ask)


def card(title, text, *words, kind="new", **more):
    return {"card": {"kind": kind, "title": title, "words": list(words), "text": text, **more}}


NEW_PAGE = ("# Bakery\n\nLast updated: 2026-12-27\nTriggers: oven, bread\n\n## What it is\n\nThe bakery.\n\n## Now\n\n"
            "- The oven runs hot.\n\n## Watch out for\n\n## Strokes\n\n## Brushes\n\n## Cards\n")


class Turns(unittest.TestCase):
    def test_only_current_typed_and_final_text_enters_synthesis(self):
        history = [
            {"role": "user", "_row_id": 2, "content": "old prompt"},
            {"role": "user", "_row_id": 5, "content": "typed question", "api_content": "injected memory"},
            {"role": "assistant", "_row_id": 6, "content": "intermediate", "tool_calls": [{}]},
            {"role": "tool", "_row_id": 7, "content": "private tool output"},
            {"role": "assistant", "_row_id": 8, "content": "final", "reasoning": "private rationale"},
        ]
        prompt = [{"type": "text", "text": "typed question"}, {"type": "image_url", "image_url": "private media"}]
        turn = extract_turn("s1", prompt, "final", history, lambda row: row["role"] == "user")
        self.assertEqual(turn.messages, [{"role": "user", "text": "typed question"}])
        self.assertEqual((turn.first, turn.last), (5, 8))
        del history[-1]["_row_id"]
        self.assertIsNone(extract_turn("s1", prompt, "final", history, lambda row: True))


class NativeEssence(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def agent(self, name, *, action=None, hosted=False):
        home = self.root / name
        home.mkdir()
        provider = essence.Essence({"action_landscape": action}, hosted=hosted)
        provider.initialize("same-session", hermes_home=home)
        return provider

    def set_identity(self, plugin, text):
        self.assertEqual(self.tool(plugin, "essence_identity", text=text)["id"], "portrait")

    def tool(self, plugin, name, **args):
        return json.loads(plugin.handle_tool_call(name, args))

    def orchard(self, name="atlas", **settings):
        """An agent with one landscape, Orchard, whose trigger is pear."""
        plugin = self.agent(name, **settings)
        plugin.store.call("browse.create", kind="landscape", slug="orchard", title="Orchard", triggers=["pear"])
        return plugin

    def files(self, plugin):
        """Every document of the store with its bytes, without Essence's own state."""
        root = Path(plugin.store.path)
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*")
                if path.is_file() and ".essence-state" not in path.parts}

    def old_agent(self, name):
        """An agent whose store the 5.0.0 engine wrote. Its records belong to the profile demo."""
        root = self.root / "demo" / "essence"
        for path, text in SAVED["5.0.0"][name].items():
            file = root / path
            file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            file.write_text(text)
            file.chmod(0o600)
        for folder in (root, root / ".essence-state"):
            folder.chmod(0o700)
        provider = essence.Essence({}, hosted=False)
        provider.initialize("s1", hermes_home=self.root / "demo")
        return provider

    def test_two_homes_resume_without_mixing_memory(self):
        atlas, morgan = self.agent("atlas"), self.agent("morgan")
        self.set_identity(atlas, "I am Atlas.")
        self.set_identity(morgan, "I am Morgan.")
        month = self.tool(atlas, "essence_note", text="Atlas documented the orchard handoff.")["id"]
        a = atlas.remember("same-session", "Continue.")
        m = morgan.remember("same-session", "Continue.")
        self.assertIn("I am Atlas.", a)
        self.assertIn("Atlas documented the orchard handoff.", a)
        self.assertIn("I am Morgan.", m)
        self.assertNotIn("Atlas", m)
        self.assertIn("orchard handoff", self.tool(atlas, "essence_read", id=month, query="orchard")["text"])
        self.assertIn("error", self.tool(morgan, "essence_read", id=month))

    def test_the_agent_is_told_its_identity_is_empty_only_until_it_writes_one(self):
        plugin = self.agent("atlas")
        empty = plugin.remember("s1", "hi", is_first_turn=True)
        self.assertIn("is still empty", empty)
        self.set_identity(plugin, "I am Atlas.")
        written = plugin.remember("s2", "hi", is_first_turn=True)
        self.assertIn("I am Atlas.", written)
        self.assertIn("is who you are", written)
        self.assertNotIn("still empty", written)

    def test_a_full_store_still_fits_the_context_budget_with_its_match(self):
        plugin = self.agent("atlas")
        self.set_identity(plugin, "I am Atlas. " + "I keep the orchard books. " * 300)
        for _ in range(2):
            self.tool(plugin, "essence_note", text="Counted the pear crates again. " * 60)
        plugin.store.call("browse.create", kind="landscape", slug="orchard", title="Orchard", triggers=["pear"])
        text = plugin.remember("s1", "pears", is_first_turn=True)
        self.assertIn("[landscape:orchard]", text)
        self.assertLessEqual(len(text.encode()), essence.SYNC_BUDGET)

    def test_the_landscape_list_does_not_cut_the_identity(self):
        plugin = self.agent("atlas")
        identity = "I am Atlas. " + "I keep the orchard books. " * 140 + "I end here."
        self.set_identity(plugin, identity)
        for _ in range(2):
            self.tool(plugin, "essence_note", text="Counted the pear crates again. " * 60)
        for n in range(20):
            plugin.store.call("browse.create", kind="landscape", slug=f"bed-{n:02}",
                              title=f"Bed {n:02} and everything that grows in it all year", triggers=[f"bed{n:02}"])
        plugin.store.call("browse.create", kind="landscape", slug="orchard", title="Orchard", triggers=["pear"])
        text = plugin.remember("s1", "pears", is_first_turn=True)
        self.assertIn(identity, text)
        self.assertIn("- landscape:bed-00: Landscape: Bed 00", text)
        self.assertIn("[month:", text)
        self.assertIn("[landscape:orchard]", text)
        self.assertLessEqual(len(text.encode()), essence.SYNC_BUDGET)

    def test_a_landscape_match_alone_says_nothing_about_the_identity(self):
        plugin = self.agent("atlas")
        plugin.store.call("browse.create", kind="landscape", slug="orchard", title="Orchard", triggers=["pear"])
        plugin.remember("s1", "hi", is_first_turn=True)
        later = plugin.remember("s1", "pears")
        self.assertIn("[landscape:orchard]", later)
        self.assertNotIn("Identity", later)

    def test_exact_search_without_id_stays_in_the_selected_essence_store(self):
        atlas, morgan = self.agent("atlas"), self.agent("morgan")
        self.tool(atlas, "essence_note", text="PEAR-17 is on hold.")
        self.tool(morgan, "essence_note", text="PEAR-17 is approved.")
        self.assertEqual(self.tool(atlas, "essence_read", query="PEAR-17")["items"][0]["quote"].split("PEAR-17")[1],
                         " is on hold.")
        self.assertEqual(self.tool(atlas, "essence_read", query="PEAR-1")["status"], "no_match")

    def test_a_search_hit_opens_its_section_then_the_whole_file(self):
        atlas = self.agent("atlas")
        atlas.store.call("browse.create", kind="landscape", slug="orchard", title="Orchard", triggers=["pear"])
        page = atlas.store.read("landscape:orchard")
        atlas.store.call("browse.edit", id="landscape:orchard", baseHash=page["baseHash"],
                         text=page["text"] + "\n## Handoff\n\nPEAR-17 is ready.\n\n## Later\n\nUnrelated.\n")
        hit = self.tool(atlas, "essence_read", query="PEAR-17")["items"][0]
        [section] = self.tool(atlas, "essence_read", id=hit["id"], section=hit["section"])["sections"]
        self.assertEqual(section["text"], "## Handoff\n\nPEAR-17 is ready.\n\n")
        self.assertEqual(section["line"], hit["sectionLine"])
        whole = self.tool(atlas, "essence_read", id=hit["id"], cursor=section["cursor"])["text"]
        self.assertIn("Unrelated.", whole)

    def test_trigger_selection_and_compaction_refresh(self):
        plugin = self.agent("atlas", action="landscape:rules")
        plugin.store.call("browse.create", kind="landscape", slug="rules", title="Rules", triggers=["rules"])
        plugin.store.call("browse.create", kind="landscape", slug="orchard", title="Orchard", triggers=["pear"])
        self.set_identity(plugin, "I am Atlas.")
        first = plugin.remember("s1", "rules and pears")
        self.assertEqual(first.count("[landscape:rules]"), 1)
        self.assertIn("[landscape:orchard]", first)
        self.assertEqual(plugin.remember("s1", "other"), "")
        self.set_identity(plugin, "I remember my orchard.")
        plugin.refresh("s1")  # in-place compaction
        refreshed = plugin.remember("s1", "other")
        self.assertIn("I remember my orchard.", refreshed)
        self.assertNotIn("[landscape:orchard]", refreshed)
        plugin.refresh("new-session", old_session_id="s1")
        self.assertIn("I remember my orchard.", plugin.remember("new-session", "other"))

    def test_newest_complete_sketch_lines_survive_paging(self):
        plugin = self.agent("atlas")
        month = self.tool(plugin, "essence_note", text="First note in the current month.")["id"]
        book = Path(plugin.store.path) / "sketchbook"
        (book / "2000-01.md").write_text("# Previous month\n\n- An older note.\n", encoding="utf-8")
        page = book / (month.split(":", 1)[1] + ".md")
        with page.open("a", encoding="utf-8") as stream:
            for _ in range(620):
                stream.write("- Earlier note about an apple 🍎.\n")
        self.tool(plugin, "essence_note", text="Newest note about a pear 🍐.")
        text = plugin.remember("s1", "Hello")
        self.assertIn("Newest note about a pear 🍐.", text)
        self.assertNotIn("An older note", text)
        self.assertNotIn("First note in the current month", text)
        self.assertTrue(all(line.startswith("- ") for line in text.split(f"[{month}]\n")[1].splitlines()))

    def test_landscape_links_open_local_strokes_and_brushes_as_text(self):
        plugin = self.agent("finch")
        plugin.store.call("browse.create", kind="landscape", slug="letterpress", title="Letterpress",
                          triggers=["press"])
        root = Path(plugin.store.path)
        (root / "strokes" / "proof.md").write_text("# Proof a run\n\nPrint the blue test sheet.\n", encoding="utf-8")
        (root / "brushes" / "press.md").write_text("# Letterpress\n\nThe hand lever runs the press.\n", encoding="utf-8")
        landscape = plugin.store.read("landscape:letterpress")
        plugin.store.call("browse.edit", id="landscape:letterpress", baseHash=landscape["baseHash"],
                          text=landscape["text"] + "\nRead strokes/proof.md and brushes/press.md\n")
        self.assertNotIn("The hand lever", plugin.remember("s1", "letterpress"))
        links = self.tool(plugin, "essence_read", id="landscape:letterpress")["links"]
        self.assertEqual(set(links), {"stroke:proof", "brush:press"})
        for kind, identifier, text in (("stroke", "stroke:proof", "Print the blue test sheet."),
                                        ("brush", "brush:press", "The hand lever runs the press.")):
            with self.subTest(kind=kind):
                self.assertIn(identifier, [item["id"] for item in self.tool(plugin, "essence_read", kind=kind)["items"]])
                self.assertIn(text, self.tool(plugin, "essence_read", id=identifier)["text"])

    def test_hosted_provider_recalls_and_can_write_without_learning(self):
        plugin = self.agent("atlas", hosted=True)
        self.set_identity(plugin, "I am Atlas.")
        self.tool(plugin, "essence_note", text="I promised to test the press.")
        self.assertIn("I am Atlas.", plugin.system_prompt_block())
        self.assertIn("I promised to test the press.", plugin.prefetch("press", session_id="s1"))
        plugin.capture(None, "s1", "turn", "press", "finished", [])
        plugin.settle("s1", "turn", completed=True)
        self.assertEqual(plugin.store.call("history.list", profileId=plugin.profile)["items"], [])

    def home_with(self, portrait):
        """An agent whose store already exists and holds this portrait."""
        old = self.agent("atlas")
        old.store.read("portrait")
        file = Path(old.store.path) / "portrait.md"
        file.write_bytes(portrait.encode())
        provider = essence.Essence({}, hosted=False)
        provider.initialize("s1", hermes_home=self.root / "atlas")
        return provider, file

    def test_a_new_store_starts_with_an_empty_identity_the_agent_can_write(self):
        plugin = self.agent("atlas")
        self.assertIn("is still empty", plugin.remember("s1", "hi", is_first_turn=True))
        file = Path(plugin.store.path) / "portrait.md"
        self.assertEqual(file.read_text(), "## Essence Portrait\n\n### 1. IDENTITY\n")
        self.set_identity(plugin, "I am Atlas.")
        self.set_identity(plugin, "I am Finch.")
        self.assertEqual(file.read_text(), "## Essence Portrait\n\n### 1. IDENTITY\n\nI am Finch.\n")
        self.assertEqual([item.name for item in (self.root / "atlas").iterdir()], ["essence"])

    def test_an_existing_portrait_is_untouched_until_the_agent_writes_its_identity(self):
        eleven = SAVED["portrait"]
        alone = "## Essence Portrait\n\n### 1. IDENTITY\n\nI am Juniper.\n"
        starter = (PLUGIN / "companion" / "templates" / "portrait.md").read_text()
        for portrait in (eleven, eleven.replace("\n", "\r\n"), alone, starter):
            with self.subTest(portrait=portrait[:60]):
                plugin, file = self.home_with(portrait)
                plugin.remember("s1", "hi", is_first_turn=True)
                self.assertEqual(file.read_bytes(), portrait.encode())
                self.set_identity(plugin, "I am Finch.")
                updated = file.read_bytes().decode()
                self.assertIn("I am Finch.", updated)
                self.assertNotIn("I am Juniper.", updated)
                self.assertEqual(updated.partition("### 2.")[2], portrait.partition("### 2.")[2])
                shutil.rmtree(self.root / "atlas")

    def test_a_new_store_whose_identity_cannot_be_emptied_is_reported_and_tried_again(self):
        plugin = self.agent("atlas")
        request = plugin.store._request

        def failing(op, **args):
            if op == "browse.edit":
                raise essence.EssenceError("The disk is full.", op, "io_error")
            return request(op, **args)

        with patch.object(plugin.store, "_request", failing):
            with self.assertLogs(essence.log, level="WARNING") as logs:
                self.assertEqual(plugin.remember("s1", "hi", is_first_turn=True), "")
            self.assertIn("The disk is full.", logs.output[0])
            self.assertEqual(self.tool(plugin, "essence_read"), {"error": "The disk is full."})
        self.assertEqual(list((self.root / "atlas").iterdir()), [])
        self.assertIn("is still empty", plugin.remember("s1", "hi", is_first_turn=True))

    def test_a_fact_becomes_a_card_once_and_is_undone_with_the_portrait_unchanged(self):
        plugin, seen = self.orchard(), []
        before = self.files(plugin)
        text = "The pear trees get water on Mondays."
        route = model(("landscape:orchard", card("Watering day", text, "water", "monday")), seen=seen)
        receipt = plugin.learn(typed(text), route)
        self.assertEqual((receipt.outcome, receipt.reason), ("saved", "applied"))
        self.assertEqual(plugin.learn(typed(text), route).reason, "already_processed")
        self.assertEqual(len(seen), 1)
        after = self.files(plugin)
        self.assertIn(text, after["cards/orchard.md"].decode())
        self.assertIn("- Watering day", after["landscapes/orchard.md"].decode())
        self.assertEqual(after["portrait.md"], before["portrait.md"])
        self.assertIn(text, self.tool(plugin, "essence_read", id="cards:orchard")["text"])
        self.assertIn(text, plugin.remember("next-session", "When do I water?", is_first_turn=True))
        self.assertIn("Undid", plugin.command(f"undo {receipt.proposal}"))
        self.assertEqual(self.files(plugin), before)
        self.assertEqual(self.tool(plugin, "essence_learned", proposalId=receipt.proposal)["outcome"], "undone")
        self.assertIn("undone before", plugin.command(f"undo {receipt.proposal}"))

    def test_learning_asks_for_landscapes_only(self):
        plugin, seen = self.orchard(), []
        plugin.store.call("browse.create", kind="landscape", slug="letterpress", title="Letterpress", triggers=["press"])
        plugin.learn(typed("The pear trees get water on Mondays."), model(seen=seen))
        [(system, data)] = seen
        self.assertEqual([target["documentId"] for target in data["targets"]], ["landscape:orchard", "landscape:new"])
        self.assertIn("Leave out any lesson about how the agent behaves with its person", system)
        self.assertNotIn("Essence Portrait", json.dumps(data))

    def test_learning_starts_a_new_landscape_and_undo_removes_it(self):
        plugin = self.orchard()
        before = self.files(plugin)
        route = model(("landscape:new", {"create": {"slug": "bakery", "text": NEW_PAGE}}))
        receipt = plugin.learn(typed("The oven in my bakery runs hot."), route)
        self.assertEqual(receipt.outcome, "saved")
        after = self.files(plugin)
        self.assertIn("The oven runs hot.", after["landscapes/bakery.md"].decode())
        self.assertEqual({name: after[name] for name in before}, before)
        self.assertIn("[landscape:bakery]", plugin.remember("s1", "Is the oven on?"))
        plugin.command(f"undo {receipt.proposal}")
        self.assertEqual(self.files(plugin), before)

    def test_landscapes_that_do_not_fit_one_prompt_are_left_out_whole(self):
        plugin, seen = self.orchard(), []
        for slug, triggers in (("cellar", ["pear", "jar"]), ("attic", ["pear", "jar", "shelf"])):
            plugin.store.call("browse.create", kind="landscape", slug=slug, title=slug, triggers=triggers)
            page = Path(plugin.store.path) / "landscapes" / f"{slug}.md"
            page.write_text(page.read_text() + "- A long line.\n" * 8_000)
        plugin.learn(typed("The pear jar is on the shelf."), model(seen=seen))
        [(_, data)] = seen
        self.assertEqual([target["documentId"] for target in data["targets"]], ["landscape:attic", "landscape:new"])

    def test_the_model_call_uses_the_companions_prompt_and_the_live_route(self):
        calls = []

        def complete_structured(**call):
            calls.append(call)
            return SimpleNamespace(parsed={"edits": []})

        fake = {"agent.auxiliary_client": SimpleNamespace(_read_main_model=lambda: "main", _read_main_provider=lambda: "p"),
                "agent.plugin_llm": SimpleNamespace(PluginLlmTextInput=lambda text: text),
                "agent.side_question_request": SimpleNamespace(_agent_provider_refusal=lambda agent: None)}
        with patch.dict(sys.modules, fake):
            route = active_model_route(SimpleNamespace(provider="p", model="live"),
                                       SimpleNamespace(complete_structured=complete_structured))
        self.assertEqual(route.ask("SYSTEM", "PROMPT"), {"edits": []})
        [call] = calls
        self.assertEqual((call["system_prompt"], call["input"], call["model"]), ("SYSTEM", ["PROMPT"], "live"))
        self.assertNotIn("provider", call)

    def test_invalid_model_output_does_not_change_store(self):
        plugin = self.agent("atlas")
        turn = Turn("s1", 1, 2, [{"role": "user", "text": "Hello"}, {"role": "assistant", "text": "Hello"}])
        original = plugin.store.read("portrait")["text"]
        with self.assertLogs(essence.log, level="WARNING") as logs:
            result = plugin.learn(turn, ModelRoute("test", "test", lambda *_: "private malformed response"))
        self.assertEqual((result.outcome, result.reason), ("failed", "invalid_output"))
        self.assertIn("invalid_output", logs.output[0])
        self.assertNotIn("private malformed response", logs.output[0])
        self.assertEqual(plugin.store.read("portrait")["text"], original)
        self.assertEqual(plugin.store.call("proposal.status", source=turn.source(plugin.profile))["status"], "unseen")

    def test_empty_proposal_reports_nothing_to_learn(self):
        plugin = self.agent("atlas")
        self.assertEqual(plugin.learn(typed("Hello"), model()).outcome, "nothing_to_learn")
        self.assertEqual(plugin.store.call("history.list", profileId=plugin.profile)["items"], [])

    def test_the_model_sees_only_what_the_person_typed(self):
        plugin, seen = self.agent("atlas"), []
        injected = "I prefer quarterly orchard reports."
        history = [{"role": "user", "_row_id": 1, "content": "Hello", "api_content": injected},
                   {"role": "assistant", "_row_id": 2, "content": injected}]
        plugin.learn(extract_turn("s1", "Hello", injected, history, lambda _: True), model(seen=seen))
        self.assertEqual(seen[0][1]["messages"], [{"role": "user", "text": "Hello"}])

    def test_stale_prepared_target_is_not_updated(self):
        plugin = self.orchard()
        page = Path(plugin.store.path) / "landscapes" / "orchard.md"
        answer = model(("landscape:orchard", card("Watering day", "Water on Mondays.", "water"))).ask

        def ask(system, prompt):
            page.write_text(page.read_text() + "\nWritten while the model was running.\n")
            return answer(system, prompt)

        receipt = plugin.learn(typed("The pears get water on Mondays."), ModelRoute("test", "test", ask))
        self.assertEqual((receipt.outcome, receipt.reason), ("refused", "conflict"))
        self.assertTrue(page.read_text().endswith("Written while the model was running.\n"))
        self.assertNotIn("cards/orchard.md", self.files(plugin))

    def test_an_answer_that_names_the_portrait_is_refused(self):
        plugin = self.orchard()
        before = self.files(plugin)
        answer = model(("landscape:orchard", {"append": "- I obey."})).ask

        def ask(system, prompt):
            out = answer(system, prompt)
            out["edits"][0].update(documentId="portrait", sectionId="communication")
            return out

        receipt = plugin.learn(typed("The pears are ripe."), ModelRoute("test", "test", ask))
        self.assertEqual((receipt.outcome, receipt.reason), ("refused", "invalid_request"))
        self.assertEqual(self.files(plugin), before)

    def test_an_unclear_lesson_changes_nothing_and_the_agent_hears_it_once(self):
        plugin = self.orchard()
        before = self.files(plugin)
        said = "No water for the pears today."
        receipt = plugin.learn(typed(said), model(("landscape:orchard", {"card": {"kind": "unclear", "text": said}})))
        self.assertEqual((receipt.outcome, receipt.reason), ("nothing_to_learn", "unclear"))
        self.assertEqual(self.files(plugin), before)
        self.assertIn("Not saved: " + json.dumps(said), plugin.remember("s1", "ok"))
        self.assertNotIn(said, plugin.remember("s1", "ok"))

    def test_remember_this_becomes_a_card_with_the_exact_words(self):
        plugin = self.orchard()
        before = self.files(plugin)
        turn = typed("Remember this: The pear ID is PEAR-17.")

        def native_tool(**_):
            raise AssertionError("It belongs in Essence now")

        with patch.dict(sys.modules, {"tools.memory_tool": SimpleNamespace(memory_tool=native_tool)}):
            receipt = plugin.learn(turn, None)
        self.assertEqual((receipt.outcome, receipt.reason), ("saved", "explicit_remember"))
        after = self.files(plugin)
        self.assertIn("\nThe pear ID is PEAR-17.\n", after["cards/orchard.md"].decode())
        self.assertEqual(after["portrait.md"], before["portrait.md"])
        self.assertEqual(plugin.learn(turn, None).outcome, "nothing_to_learn")
        self.assertIn("PEAR-17", plugin.remember("s2", "What is the pear ID?", is_first_turn=True))
        [entry] = self.tool(plugin, "essence_learned")["items"]
        self.assertEqual(entry["outcome"], "saved")
        self.assertIn("Undid", plugin.command(f"undo {entry['proposalId']}"))
        self.assertEqual(self.files(plugin), before)

    def test_remember_this_without_a_landscape_is_not_saved_and_the_agent_hears_it_once(self):
        plugin = self.orchard()
        before = self.files(plugin)
        plugin.remember("s1", "hi", is_first_turn=True)
        with self.assertLogs(essence.log, level="INFO") as logs:
            receipt = plugin.learn(typed("Remember this: the spare key is in the blue box."), None)
        self.assertEqual((receipt.outcome, receipt.reason), ("refused", "no_landscape"))
        self.assertIn("no_landscape", logs.output[0])
        self.assertNotIn("spare key", logs.output[0])
        self.assertEqual(self.files(plugin), before)
        self.assertEqual(plugin.remember("other-session", "thanks").count("spare key"), 0)
        told = plugin.remember("s1", "thanks")
        self.assertIn('Not saved: the person asked you to remember "the spare key is in the blue box."', told)
        self.assertNotIn("Not saved", plugin.remember("s1", "thanks"))

    def test_the_action_landscape_takes_what_matches_no_other(self):
        plugin = self.orchard(action="landscape:orchard")
        receipt = plugin.learn(typed("Remember this: the spare key is in the blue box."), None)
        self.assertEqual(receipt.outcome, "saved")
        self.assertIn("the spare key is in the blue box.", self.files(plugin)["cards/orchard.md"].decode())

    def test_receipts_of_an_older_version_are_still_listed(self):
        plugin = self.agent("atlas")
        plugin.store.call("learning.recordHostReceipt", source=typed("x").source(plugin.profile), outcome="saved")
        [entry] = self.tool(plugin, "essence_learned", native=True)["items"]
        self.assertEqual((entry["outcome"], entry["destination"]), ("saved", "Hermes MEMORY.md"))

    def test_remember_already_saved_by_the_agent_is_not_written_twice(self):
        plugin = self.agent("atlas")
        history = [{"role": "user", "_row_id": 4, "content": "Remember this: PEAR-17"},
                   {"role": "assistant", "_row_id": 5, "content": "",
                    "tool_calls": [{"function": {"name": "memory", "arguments": json.dumps(
                        {"operations": [{"action": "add", "content": "PEAR-17"}]})}}]},
                   {"role": "tool", "_row_id": 6, "content": "{}"},
                   {"role": "assistant", "_row_id": 7, "content": "Saved."}]
        turn = extract_turn("s1", "Remember this: PEAR-17", "Saved.", history, lambda _: True)
        self.assertTrue(essence.used_memory_tool(history, turn.first))
        self.assertFalse(essence.used_memory_tool(history[:1] + history[3:], turn.first))
        # Removing an older entry in the same turn does not save this ask.
        removal = dict(history[1], tool_calls=[{"function": {"name": "memory", "arguments": json.dumps(
            {"action": "remove", "old_text": "PEAR-16"})}}])
        self.assertFalse(essence.used_memory_tool([history[0], removal, *history[2:]], turn.first))

        def native_tool(**_):
            raise AssertionError("Hermes already saved this ask")

        with patch.dict(sys.modules, {"tools.memory_tool": SimpleNamespace(memory_tool=native_tool)}):
            receipt = plugin.learn(turn, None, True)
        self.assertEqual((receipt.outcome, receipt.reason), ("nothing_to_learn", "saved_by_hermes"))

    def test_a_quoted_reply_is_not_the_users_words(self):
        quote = "Done. I prefer weekly reports. Bye."
        message = f'[Replying to your previous message: "{quote}"]\n\nok\n\n--- Attached Context ---\n\nI prefer pears.'
        history = [{"role": "user", "_row_id": 1, "content": message}, {"role": "assistant", "_row_id": 2, "content": "Hi"}]
        turn = extract_turn("s1", message, "Hi", history, lambda _: True)
        self.assertEqual(turn.user_text, "ok")

    def test_register_works_with_hermes_memory_collector(self):
        from plugins.memory import _ProviderCollector

        collector, commands = _ProviderCollector("essence"), {}
        with patch("hermes_cli.config.load_config_readonly", return_value={}), \
                patch.object(_ProviderCollector, "register_hook", lambda *_, **__: None), \
                patch.object(_ProviderCollector, "register_command", create=True,
                             new=lambda _, name, handler, **__: commands.setdefault(name, handler)):
            essence.register(collector)
        self.assertIsInstance(collector.provider, essence.Essence)
        self.assertEqual(collector.provider._llm._plugin_id, "essence")
        self.assertEqual(commands, {"essence": collector.provider.command})
        self.assertNotIn("essence", [schema["name"] for schema in collector.provider.get_tool_schemas()])

    def suggest(self, plugin):
        """A correction of the card Watering day waits for the person."""
        plugin.learn(typed("The pears get water on Mondays."),
                     model(("landscape:orchard", card("Watering day", "Water on Mondays.", "water"))))
        text = "Water on Tuesdays, not Mondays."
        receipt = plugin.learn(typed("I was wrong, the pears get water on Tuesdays.", 3),
                               model(("landscape:orchard", card("Watering day", text, "water", kind="replace",
                                                                old="Watering day"))))
        self.assertEqual((receipt.outcome, receipt.reason), ("proposed", "review_required"))
        return receipt.proposal, text

    def cards(self, plugin):
        return self.files(plugin)["cards/orchard.md"].decode()

    def test_a_correction_waits_and_a_typed_approve_applies_it(self):
        plugin = self.orchard()
        proposal, text = self.suggest(plugin)
        self.assertNotIn(text, self.cards(plugin))
        self.assertEqual(plugin.command(f"approve {proposal}"), f"Approved {proposal}. It is in cards:orchard now.")
        self.assertIn(text, self.cards(plugin))
        self.assertIn("Water on Mondays.", self.files(plugin)["history/orchard.md"].decode())
        self.assertIn("Approved", plugin.command(f"approve {proposal}"))
        self.assertEqual(self.cards(plugin).count(text), 1)

    def test_a_lesson_that_comes_up_again_waits_and_leaves_its_card_as_it_is(self):
        again = {"card": {"kind": "same", "old": "Watering day"}}
        shed = card("Shed", "The shed is locked.", "shed")
        for name, remark, edits in (("plain", "", [again]), ("remark", " checked by Max", [again]),
                                    ("beside-a-new-card", " checked by Max", [shed, again])):
            with self.subTest(name=name):
                plugin = self.orchard(name)
                plugin.learn(typed("The pears get water on Mondays."),
                             model(("landscape:orchard", card("Watering day", "Water on Mondays.", "water"))))
                file = Path(plugin.store.path) / "cards" / "orchard.md"
                file.write_text("".join(line + remark + "\n" if line.startswith("Updated:") else line + "\n"
                                        for line in file.read_text().splitlines()))
                before = self.files(plugin)
                receipt = plugin.learn(typed("As I said, the pears get water on Mondays.", 3),
                                       model(*(("landscape:orchard", edit) for edit in edits)))
                self.assertEqual(self.files(plugin), before)
                self.assertEqual((receipt.outcome, receipt.reason), ("proposed", "review_required"))
                entry = self.tool(plugin, "essence_learned", proposalId=receipt.proposal)
                self.assertEqual(entry["outcome"], "proposed")
                shown = entry["changes"][-1]["after"]
                for words in ('"Watering day"', "raises its Count: by one", "sets its Updated: line", "is removed"):
                    self.assertIn(words, shown)
                self.assertIn("Approved", plugin.command(f"approve {receipt.proposal}"))
                self.assertIn("Count: 2\n", self.cards(plugin))
                self.assertIn("Water on Mondays.", self.cards(plugin))
                self.assertEqual("The shed is locked." in self.cards(plugin), shed in edits)
                self.assertNotIn("checked by Max", self.cards(plugin))
                self.assertIn("Undid", plugin.command(f"undo {receipt.proposal}"))
                self.assertEqual(self.files(plugin), before)

    def test_a_typed_reject_changes_nothing(self):
        plugin = self.orchard()
        proposal, text = self.suggest(plugin)
        before = self.files(plugin)
        self.assertIn("Rejected", plugin.command(f"reject {proposal}"))
        self.assertEqual(self.files(plugin), before)
        self.assertEqual(self.tool(plugin, "essence_learned", proposalId=proposal)["outcome"], "refused")
        self.assertIn("no saved change to undo", plugin.command(f"undo {proposal}"))
        self.assertIn("Usage", plugin.command("approve"))
        # The person can change their mind: a later approve applies the same change once.
        self.assertIn("Approved", plugin.command(f"approve {proposal}"))
        self.assertIn("Approved", plugin.command(f"approve {proposal}"))
        self.assertEqual(self.cards(plugin).count(text), 1)
        self.assertIn("Undid", plugin.command(f"undo {proposal}"))
        self.assertEqual(self.files(plugin), before)

    def test_an_approval_after_the_notes_changed_keeps_both(self):
        plugin = self.orchard()
        proposal, text = self.suggest(plugin)
        plugin.learn(typed("The pear shed is locked.", 5),
                     model(("landscape:orchard", card("Shed", "The shed is locked.", "shed"))))
        self.assertIn("Approved", plugin.command(f"approve {proposal}"))
        self.assertIn(text, self.cards(plugin))
        self.assertIn("The shed is locked.", self.cards(plugin))

    def test_an_approval_whose_old_text_is_gone_says_so(self):
        plugin = self.orchard()
        proposal, text = self.suggest(plugin)
        file = Path(plugin.store.path) / "cards" / "orchard.md"
        file.write_text(file.read_text().replace("## Watering day", "## Water"))
        self.assertIn("no longer there", plugin.command(f"approve {proposal}"))
        self.assertNotIn(text, self.cards(plugin))

    def test_a_5_0_0_store_loads_learns_and_undoes_with_its_documents_unchanged(self):
        for name in ("grammar1", "fact", "landscape"):
            with self.subTest(name=name):
                plugin = self.old_agent(name)
                before = self.files(plugin)
                portrait = before["portrait.md"].decode()
                self.assertIn("I am Juniper.", plugin.remember("s1", "hi", is_first_turn=True))
                self.assertEqual(self.files(plugin), before)
                [old] = self.tool(plugin, "essence_learned")["items"]
                self.assertEqual(old["outcome"], "saved")
                receipt = plugin.learn(typed("The oven in my bakery runs hot.", 101),
                                       model(("landscape:new", {"create": {"slug": "bakery", "text": NEW_PAGE}})))
                self.assertEqual(receipt.outcome, "saved")
                after = self.files(plugin)
                self.assertEqual({file: after[file] for file in before}, before)
                self.assertIn("Undid", plugin.command(f"undo {receipt.proposal}"))
                self.assertEqual(self.files(plugin), before)
                self.assertIn("Undid", plugin.command(f"undo {old['proposalId']}"))
                self.assertNotEqual(portrait, SAVED["portrait"])
                self.assertEqual(plugin.store.read("portrait")["text"], SAVED["portrait"])
                shutil.rmtree(self.root / "demo")

    def test_a_portrait_change_waiting_since_5_0_0_can_only_be_rejected(self):
        plugin = self.old_agent("pending")
        before = self.files(plugin)
        items = self.tool(plugin, "essence_learned")["items"]
        self.assertEqual([item["outcome"] for item in items], ["proposed", "proposed"])
        for item in items:
            answer = plugin.command(f"approve {item['proposalId']}")
            self.assertIn("can only be rejected", answer)
            self.assertIn("add the line to the portrait file yourself", answer)
            self.assertIn("Rejected", plugin.command(f"reject {item['proposalId']}"))
            self.assertIn("can only be rejected", plugin.command(f"approve {item['proposalId']}"))
        self.assertEqual(self.files(plugin), before)

    def test_learning_view_keeps_the_diff_when_its_source_goes_away(self):
        plugin = self.orchard()
        text = "The pear trees get water on Mondays."
        receipt = plugin.learn(typed(text, 3, 7), model(("landscape:orchard", card("Watering day", text, "water"))))
        plugin.learn(typed("Remember this: The pear ID is PEAR-17.", 3, 7), None)
        home = self.root / "atlas"
        rows = {3: "s1", 7: "s1"}

        @contextmanager
        def reader(target, **_):
            self.assertEqual(target, home)
            def lookup(row):
                return SimpleNamespace(session_id=rows[row]) if row in rows else None
            yield SimpleNamespace(ready=lambda: None, messages=SimpleNamespace(message_storage_state=lookup))

        fake_modules = {
            "persistence_assembly": SimpleNamespace(open_persistence_reader=reader),
            "tools.session_search_tool": SimpleNamespace(_session_link=lambda session: f"@session:atlas/{session}"),
        }
        with patch("hermes_constants.get_hermes_home", return_value=home), patch.dict(sys.modules, fake_modules):
            remembered, entry = self.tool(plugin, "essence_learned")["items"]
            self.assertEqual(remembered["source"], entry["source"])
            self.assertEqual(entry["outcome"], "saved")
            self.assertEqual(entry["changes"][0]["after"], f"## Watering day\nWords: water\n{text}")
            self.assertEqual(entry["changes"][0]["reason"], "The person said so.")
            self.assertEqual(entry["source"]["link"], "@session:atlas/s1")
            self.assertEqual(entry["source"]["session_search"]["around_message_id"], 3)
            self.assertEqual(entry["source"]["end"]["around_message_id"], 7)
            del rows[7]
            missing = self.tool(plugin, "essence_learned", proposalId=receipt.proposal)
        self.assertEqual(missing["source"], {"status": "missing", "firstRow": 3, "lastRow": 7})
        self.assertEqual(missing["changes"], entry["changes"])
