import importlib.util
from contextlib import contextmanager
import json
from pathlib import Path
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
from hermes_essence_under_test.learning import ModelRoute, Turn, extract_turn, synthesize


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
        home = self.root / "atlas"
        home.mkdir()
        plugin = essence.Essence({"companion_path": str(PLUGIN.parents[1])}, hosted=False)
        plugin.initialize("same-session", hermes_home=home)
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

    def test_identity_edit_preserves_the_remaining_portrait(self):
        plugin = self.agent("atlas")
        original = plugin.store.read("portrait")["text"].split("### 2. COMMUNICATION", 1)[1]
        self.set_identity(plugin, "I am Atlas.")
        self.set_identity(plugin, "I am Finch.")
        updated = plugin.store.read("portrait")["text"]
        self.assertIn("I am Finch.", updated)
        self.assertNotIn("I am Atlas.", updated)
        self.assertEqual(updated.split("### 2. COMMUNICATION", 1)[1], original)

    def test_learning_records_once_and_preserves_identity(self):
        plugin = self.agent("atlas")
        self.set_identity(plugin, "I am Atlas.")
        store = plugin.store
        text = "I prefer short routine updates."
        turn = Turn("s1", 3, 7, [{"role": "user", "text": text}])
        calls = []

        def reply(prompt):
            calls.append(prompt)
            self.assertEqual(prompt, text)
            return {"fact": {"category": "preference", "kind": "change", "span": text}}

        route = ModelRoute("test-provider", "test-model", reply)
        self.assertEqual(synthesize(store, plugin.profile, turn, route).outcome, "saved")
        self.assertEqual(synthesize(store, plugin.profile, turn, route).reason, "already_processed")
        self.assertIn(f"### 2. COMMUNICATION\n- {text}", plugin.remember("next-session", "", is_first_turn=True))
        portrait = store.read("portrait")["text"]
        self.assertEqual(portrait.count(text), 1)
        self.assertIn("I am Atlas.", portrait)
        self.assertEqual(len(calls), 1)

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
        turn = Turn("s1", 1, 2, [{"role": "user", "text": "Hello"}, {"role": "assistant", "text": "Hi"}])
        route = ModelRoute("test", "test", lambda _: {"fact": None})
        self.assertEqual(plugin.learn(turn, route).outcome, "nothing_to_learn")
        self.assertEqual(plugin.store.call("history.list", profileId=plugin.profile)["items"], [])

    def test_injected_memory_and_wrong_span_cannot_be_evidence(self):
        plugin = self.agent("atlas")
        injected = "I prefer quarterly orchard reports."
        history = [{"role": "user", "_row_id": 1, "content": "Hello", "api_content": injected},
                   {"role": "assistant", "_row_id": 2, "content": injected}]
        turn = extract_turn("s1", "Hello", injected, history, lambda _: True)

        def reply(text):
            self.assertEqual(text, "Hello")
            return {"fact": {"category": "preference", "kind": "change", "span": injected}}

        receipt = plugin.learn(turn, ModelRoute("test", "test", reply))
        self.assertEqual((receipt.outcome, receipt.reason), ("refused", "unsupported_span"))
        self.assertEqual(plugin.store.call("history.list", profileId=plugin.profile)["items"], [])

    def test_stale_prepared_target_is_not_updated(self):
        plugin = self.agent("atlas")
        text = "I prefer short routine updates."
        turn = Turn("s1", 1, 2, [{"role": "user", "text": text}])

        def reply(_):
            self.set_identity(plugin, "I changed while the model was running.")
            return {"fact": {"category": "preference", "kind": "change", "span": text}}

        receipt = plugin.learn(turn, ModelRoute("test", "test", reply))
        self.assertEqual((receipt.outcome, receipt.reason), ("refused", "conflict"))
        self.assertNotIn(text, plugin.store.read("portrait")["text"])

    def test_correction_waits_for_review_without_adding_a_second_fact(self):
        plugin = self.agent("atlas")
        text = "I prefer long routine updates."
        turn = Turn("s1", 1, 2, [{"role": "user", "text": text}])
        route = ModelRoute("test", "test", lambda _: {
            "fact": {"category": "preference", "kind": "correction", "span": text}})
        receipt = plugin.learn(turn, route)
        self.assertEqual(receipt.outcome, "proposed")
        self.assertEqual(plugin.learn(turn, route).outcome, "proposed")
        self.assertNotIn(text, plugin.store.read("portrait")["text"])
        review = plugin.store.call("proposal.review", proposalId=receipt.proposal)
        self.assertEqual(len(review["changes"]), 1)
        self.assertTrue(review["changes"][0]["reason"].startswith("Suggested correction:"))

    def waiting_preference(self, plugin):
        """A preference correction waits for review in an otherwise empty Communication section."""
        text = "I prefer tea in the afternoon."
        route = ModelRoute("test", "test", lambda *_: {
            "fact": {"category": "preference", "kind": "correction", "span": text}})
        receipt = plugin.learn(Turn("s1", 1, 2, [{"role": "user", "text": text}]), route)
        self.assertEqual(receipt.outcome, "proposed")
        return receipt.proposal

    def test_a_preference_that_contradicts_a_waiting_one_waits_too(self):
        plugin = self.agent("atlas")
        waiting = self.waiting_preference(plugin)
        text = "I prefer coffee in the afternoon."

        def reply(prompt, pending=()):
            self.assertEqual([p["id"] for p in pending], [waiting])
            self.assertIn("I prefer tea in the afternoon.", prompt)
            return {"fact": {"category": "preference", "kind": "change", "span": text, "conflicts": waiting}}

        receipt = plugin.learn(Turn("s1", 3, 4, [{"role": "user", "text": text}]), ModelRoute("test", "test", reply))
        self.assertEqual(receipt.outcome, "proposed")
        self.assertNotIn(text, plugin.store.read("portrait")["text"])
        review = plugin.store.call("proposal.review", proposalId=receipt.proposal)
        self.assertTrue(review["changes"][0]["reason"].startswith("Suggested change:"))

    def test_an_unrelated_preference_still_saves_beside_a_waiting_one(self):
        plugin = self.agent("atlas")
        self.waiting_preference(plugin)
        text = "I prefer short routine updates."
        route = ModelRoute("test", "test", lambda *_: {
            "fact": {"category": "preference", "kind": "change", "span": text, "conflicts": None}})
        receipt = plugin.learn(Turn("s1", 3, 4, [{"role": "user", "text": text}]), route)
        self.assertEqual(receipt.outcome, "saved")
        self.assertIn(f"- {text}", plugin.store.read("portrait")["text"])

    def test_explicit_remember_passes_exact_words_to_hermes_and_honors_review(self):
        plugin = self.agent("atlas")
        text = "Orchard ID: PEAR-17.\nUse  two spaces here."
        turn = Turn("s1", 1, 2, [{"role": "user", "text": f"Remember this: {text}"}])
        memory = object()

        def native_tool(*, action, target, content, store):
            self.assertEqual((action, target, content, store), ("add", "memory", text, memory))
            return '{"success":true,"staged":true}'

        with patch.dict(sys.modules, {"tools.memory_tool": SimpleNamespace(memory_tool=native_tool)}):
            receipt = plugin.learn(turn, None, memory)
        self.assertEqual((receipt.outcome, receipt.reason), ("proposed", "native_memory_review"))
        native = self.tool(plugin, "essence_learned", native=True)["items"]
        self.assertEqual(native[0]["outcome"], "proposed")
        self.assertEqual(native[0]["source"]["firstRow"], 1)
        self.assertNotIn(text, json.dumps(native))
        receipt_file = Path(plugin.store.path) / ".essence-host-memory-receipts.jsonl"
        self.assertNotIn("Orchard ID", receipt_file.read_text())
        self.assertEqual(plugin.store.call("history.list", profileId=plugin.profile)["items"], [])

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
            receipt = plugin.learn(turn, None, object(), True)
        self.assertEqual((receipt.outcome, receipt.reason), ("nothing_to_learn", "saved_by_hermes"))

    def test_a_quoted_reply_is_not_the_users_words(self):
        plugin = self.agent("atlas")
        quote = "Done. I prefer weekly reports. Bye."
        typed = f'[Replying to your previous message: "{quote}"]\n\nok\n\n--- Attached Context ---\n\nI prefer pears.'
        history = [{"role": "user", "_row_id": 1, "content": typed}, {"role": "assistant", "_row_id": 2, "content": "Hi"}]
        turn = extract_turn("s1", typed, "Hi", history, lambda _: True)
        self.assertEqual(turn.user_text, "ok")

        def reply(text):
            self.assertEqual(text, "ok")
            return {"fact": {"category": "preference", "kind": "change", "span": "I prefer weekly reports."}}

        self.assertEqual(plugin.learn(turn, ModelRoute("test", "test", reply)).reason, "unsupported_span")
        self.assertNotIn("weekly reports", plugin.store.read("portrait")["text"])

    def test_a_partial_quote_cannot_drop_a_negation(self):
        plugin = self.agent("atlas")
        text = "I prefer short updates except on Fridays."
        turn = Turn("s1", 1, 2, [{"role": "user", "text": text}])
        route = ModelRoute("test", "test", lambda _: {
            "fact": {"category": "preference", "kind": "change", "span": "I prefer short updates"}})
        self.assertEqual(plugin.learn(turn, route).reason, "unsupported_span")
        self.assertNotIn("I prefer short updates", plugin.store.read("portrait")["text"])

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

    def suggest(self, plugin, text, first=1):
        turn = Turn("s1", first, first + 1, [{"role": "user", "text": text}])
        route = ModelRoute("test", "test", lambda *_: {"fact": {"category": "project", "kind": "change", "span": text}})
        receipt = plugin.learn(turn, route)
        self.assertEqual(receipt.outcome, "proposed")
        return receipt.proposal

    def test_typed_approve_applies_a_suggested_fact(self):
        plugin = self.agent("atlas")
        text = "The orchard app ships on Friday."
        proposal = self.suggest(plugin, text)
        self.assertNotIn(text, plugin.store.read("portrait")["text"])
        self.assertIn("Approved", plugin.command(f"approve {proposal}"))
        self.assertIn(f"- {text}", plugin.store.read("portrait")["text"])
        self.assertIn(text, plugin.remember("next-session", "", is_first_turn=True))
        self.assertIn("Approved", plugin.command(f"approve {proposal}"))
        self.assertEqual(plugin.store.read("portrait")["text"].count(text), 1)

    def test_typed_reject_keeps_the_portrait(self):
        plugin = self.agent("atlas")
        original = plugin.store.read("portrait")["text"]
        text = "The orchard app ships on Friday."
        proposal = self.suggest(plugin, text)
        self.assertIn("Rejected", plugin.command(f"reject {proposal}"))
        self.assertEqual(plugin.store.read("portrait")["text"], original)
        self.assertEqual(self.tool(plugin, "essence_learned", proposalId=proposal)["outcome"], "refused")
        self.assertIn("Usage", plugin.command("approve"))
        # The person can change their mind: a later approve applies the same line once.
        self.assertIn("Approved", plugin.command(f"approve {proposal}"))
        self.assertEqual(plugin.store.read("portrait")["text"].count(text), 1)

    def test_approve_after_the_portrait_changed_keeps_both_edits(self):
        plugin = self.agent("atlas")
        first, second = "The orchard app ships on Friday.", "The pear API needs a token."
        one, two = self.suggest(plugin, first), self.suggest(plugin, second, first=3)
        self.assertIn("Approved", plugin.command(f"approve {one}"))
        self.set_identity(plugin, "I am Atlas.")
        self.assertIn("Approved", plugin.command(f"approve {two}"))
        portrait = plugin.store.read("portrait")["text"]
        self.assertEqual((portrait.count(first), portrait.count(second)), (1, 1))
        self.assertIn("I am Atlas.", portrait)
        self.assertEqual(self.tool(plugin, "essence_learned")["items"][0]["outcome"], "saved")
        self.assertIn("Approved", plugin.command(f"approve {two}"))
        self.assertEqual(plugin.store.read("portrait")["text"].count(second), 1)

    def test_learning_view_keeps_the_diff_when_its_source_goes_away(self):
        plugin = self.agent("atlas")
        text = "I prefer short routine updates."
        turn = Turn("s1", 3, 7, [{"role": "user", "text": text}])
        route = ModelRoute("test", "test", lambda _: {
            "fact": {"category": "preference", "kind": "change", "span": text}})
        receipt = plugin.learn(turn, route)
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
            entry = self.tool(plugin, "essence_learned")["items"][0]
            self.assertEqual(entry["outcome"], "saved")
            self.assertEqual(entry["changes"][0]["after"], f"- {text}")
            self.assertTrue(entry["changes"][0]["reason"].startswith("Confirmed change:"))
            self.assertEqual(entry["source"]["link"], "@session:atlas/s1")
            self.assertEqual(entry["source"]["session_search"]["around_message_id"], 3)
            self.assertEqual(entry["source"]["end"]["around_message_id"], 7)
            del rows[7]
            missing = self.tool(plugin, "essence_learned", proposalId=receipt.proposal)
        self.assertEqual(missing["source"], {"status": "missing", "firstRow": 3, "lastRow": 7})
        self.assertEqual(missing["changes"], entry["changes"])
