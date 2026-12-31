"""Tests for skills/roadmap/roadmap.py: the one layout every session's roadmap is printed in."""

import copy
import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "roadmap"))

import roadmap  # noqa: E402

# The example of the approved layout, with every list out of state order so that the sort shows.
PLAN = {
    "name": "Shop",
    "asked": "Ship the next versions.",
    "items": [
        {"title": "Version 1", "state": "done"},
        {
            "title": "Version 2",
            "state": "now",
            "who": "approve the release",
            "steps": [
                {"title": "Write the release notes", "state": "now"},
                {"title": "Announce it", "state": "todo"},
                {"title": "Publish it", "state": "waiting"},
                {"title": "Build it", "state": "done"},
            ],
        },
        {
            "title": "Version 3",
            "state": "now",
            "who": "the agent is building it",
            "steps": [
                {"title": "Write the code", "state": "now"},
                {"title": "Test it", "state": "todo"},
                {"title": "Design it", "state": "done"},
            ],
        },
        {"title": "Version 4", "state": "todo"},
    ],
}

PRINTED = """# Shop Roadmap

Asked: Ship the next versions.

🔴 = waiting for you · 🟡 = in progress

- ~~Version 1~~
- 🔴 **Version 2: approve the release**
  - ~~Build it~~
  - 🔴 **Publish it**
  - 🟡 Write the release notes
  - Announce it
- 🟡 Version 3: the agent is building it
  - ~~Design it~~
  - 🟡 Write the code
  - Test it
- Version 4
"""


def plan(**changes):
    """Return a deep copy of PLAN with the given top-level keys replaced."""
    copied = copy.deepcopy(PLAN)
    copied.update(changes)
    return copied


class RenderTest(unittest.TestCase):
    def test_the_approved_example_prints_exactly(self):
        self.assertEqual(roadmap.render(PLAN), PRINTED)

    def test_steps_of_one_state_keep_the_order_of_the_plan(self):
        steps = [{"title": title, "state": state} for title, state in (
            ("B", "todo"), ("D", "now"), ("C", "todo"), ("A", "now"),
        )]
        out = roadmap.render(plan(items=[{"title": "Fix it", "state": "now", "who": "testing", "steps": steps}]))
        self.assertEqual(out.splitlines()[7:], ["  - 🟡 D", "  - 🟡 A", "  - B", "  - C"])

    def test_items_are_never_reordered(self):
        items = [{"title": "Later", "state": "todo"}, {"title": "Ship it", "state": "done"}]
        out = roadmap.render(plan(items=items))
        self.assertEqual(out.splitlines()[6:], ["- Later", "- ~~Ship it~~"])

    def test_every_given_step_is_printed_whatever_the_item_state(self):
        items = [
            {"title": "Fix it", "state": "done", "steps": [{"title": "Find it", "state": "done"}]},
            {"title": "Ship it", "state": "todo", "steps": [{"title": "Tag it", "state": "todo"}]},
        ]
        out = roadmap.render(plan(items=items))
        self.assertEqual(out.splitlines()[6:], ["- ~~Fix it~~", "  - ~~Find it~~", "- Ship it", "  - Tag it"])

    def test_a_waiting_item_needs_no_waiting_step(self):
        items = [{"title": "Fix it", "state": "waiting", "who": "approve it", "steps": [{"title": "Test it", "state": "now"}]}]
        out = roadmap.render(plan(items=items))
        self.assertEqual(out.splitlines()[6:], ["- 🔴 **Fix it: approve it**", "  - 🟡 Test it"])


class ValidateTest(unittest.TestCase):
    def errors(self, value):
        return roadmap.validate(value)

    def test_valid_plan_has_no_errors(self):
        self.assertEqual(self.errors(PLAN), [])

    def test_plan_without_open_item_is_valid(self):
        items = [{"title": "Fix it", "state": "todo"}]
        self.assertEqual(self.errors(plan(items=items)), [])

    def test_plan_must_be_an_object(self):
        self.assertEqual(self.errors([]), ["plan: must be an object"])

    def test_unknown_keys_are_refused(self):
        self.assertIn("plan: unknown key 'whom'", self.errors(plan(whom="x")))
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["whom"] = "x"
        self.assertIn("items[0]: unknown key 'whom'", self.errors(bad))
        bad = copy.deepcopy(PLAN)
        bad["items"][1]["steps"][0]["who"] = "x"
        self.assertIn("items[1].steps[0]: unknown key 'who'", self.errors(bad))

    def test_name_and_asked_are_required_text(self):
        self.assertIn("name: must be a non-empty string", self.errors(plan(name="")))
        self.assertIn("asked: must be a non-empty string", self.errors(plan(asked=7)))

    def test_items_must_be_a_non_empty_list(self):
        self.assertIn("items: must be a non-empty list", self.errors(plan(items=[])))
        self.assertIn("items: must be a non-empty list", self.errors(plan(items="x")))

    def test_state_must_be_known(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["state"] = "blocked"
        self.assertIn("items[0].state: must be done, waiting, now, or todo", self.errors(bad))

    def test_a_step_state_must_be_known(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][1]["steps"][0]["state"] = "blocked"
        self.assertEqual(self.errors(bad), ["items[1].steps[0].state: must be done, waiting, now, or todo"])

    def test_a_done_or_todo_item_has_no_active_step(self):
        for item_state in ("done", "todo"):
            for step_state in ("waiting", "now"):
                with self.subTest(item=item_state, step=step_state):
                    items = [{"title": "Fix it", "state": item_state, "steps": [{"title": "Test it", "state": step_state}]}]
                    self.assertEqual(
                        self.errors(plan(items=items)), ["items[0].state: must be waiting or now, because a step is"]
                    )

    def test_waiting_and_now_items_need_who_and_others_must_not_have_one(self):
        for state in ("waiting", "now"):
            with self.subTest(state=state):
                items = [{"title": "Fix it", "state": state}]
                self.assertEqual(self.errors(plan(items=items)), ["items[0].who: a waiting or now item needs a who clause"])
        for state in ("done", "todo"):
            with self.subTest(state=state):
                items = [{"title": "Fix it", "state": state, "who": "approve it"}]
                self.assertEqual(self.errors(plan(items=items)), ["items[0].who: only a waiting or now item has one"])

    def test_text_must_be_one_clean_line(self):
        for title in (
            "two\nlines",
            "tab\there",
            "line\u2028sep",
            "a" * 121,
            " padded",
            "",
            "bidi\u202eoverride",
            "zero\u200bwidth",
            "isolate\u2066x",
            "private\ue000use",
            "unassigned\U000e0fff",
            "lone\ud800surrogate",
            "tone\U0001F3FBmodifier",
        ):
            with self.subTest(title=title):
                bad = copy.deepcopy(PLAN)
                bad["items"][0]["title"] = title
                self.assertTrue(self.errors(bad))

    def test_markup_icons_dates_and_counts_are_refused(self):
        for title in (
            "Use **bold**",
            "Cross ~~out~~",
            "[x] Done",
            "\u2705 Done",
            "\u2610 Todo",
            "Due 2026-12-20",
            "Step 3 of 5",
            "Step 3/5",
            "Use _emphasis_",
            "Some <b>html</b>",
            "A | pipe",
            "A `code` word",
            "A back\\slash",
            "# heading",
        ):
            with self.subTest(title=title):
                bad = copy.deepcopy(PLAN)
                bad["items"][3]["title"] = title
                self.assertIn(
                    "items[3].title: must be plain words, with no markup, icon, checkbox, date, or count",
                    self.errors(bad),
                )

    def test_the_line_limit_counts_the_whole_printed_line(self):
        def titled(state, size, **extra):
            return {"title": "t" * size, "state": state, **extra}

        cases = [
            ("name", lambda n: plan(name="n" * n), 120 - len("#  Roadmap")),
            ("asked", lambda n: plan(asked="a" * n), 120 - len("Asked: ")),
        ]
        for state, marks in (("done", "- ~~~~"), ("todo", "- ")):
            cases.append(("items[0]", lambda n, s=state: plan(items=[titled(s, n)]), 120 - len(marks)))
        for state, marks in (("waiting", "- 🔴 ****: w"), ("now", "- 🟡 : w")):
            cases.append(("items[0]", lambda n, s=state: plan(items=[titled(s, n, who="w")]), 120 - len(marks)))
        for state, marks in (("done", "  - ~~~~"), ("waiting", "  - 🔴 ****"), ("now", "  - 🟡 "), ("todo", "  - ")):
            cases.append((
                "items[0].steps[0]",
                lambda n, s=state: plan(items=[{"title": "a", "state": "now", "who": "w", "steps": [titled(s, n)]}]),
                120 - len(marks),
            ))
        for path, build, longest in cases:
            with self.subTest(path=path, longest=longest):
                self.assertEqual(self.errors(build(longest)), [])
                self.assertEqual(max(map(len, roadmap.render(build(longest)).splitlines())), 120)
                self.assertEqual(self.errors(build(longest + 1)), [f"{path}: the printed line is longer than 120 characters"])

    def test_a_now_item_with_a_waiting_step_is_measured_as_waiting(self):
        item = {"title": "t" * 111, "state": "now", "who": "w", "steps": [{"title": "Approve", "state": "waiting"}]}
        self.assertEqual(self.errors(plan(items=[item])), ["items[0]: the printed line is longer than 120 characters"])

    def test_a_name_may_start_with_a_hash_but_a_title_may_not(self):
        self.assertEqual(self.errors(plan(name="#12 Export notes")), [])
        bad = copy.deepcopy(PLAN)
        bad["items"][1]["steps"][0]["title"] = "#12 first"
        self.assertTrue(self.errors(bad))

    def test_errors_never_quote_the_input(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["title"] = "evil\x1b[31m"
        self.assertFalse(any("\x1b" in error for error in self.errors(bad)))

    def test_size_is_bounded(self):
        many = [{"title": f"Item {chr(97 + n % 26)}{chr(97 + n // 26)}", "state": "todo"} for n in range(21)]
        self.assertIn("items: at most 20 items", self.errors(plan(items=many)))
        steps = [{"title": f"Step {chr(97 + n % 26)}", "state": "todo"} for n in range(21)]
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["steps"] = steps
        self.assertIn("items[0].steps: at most 20 steps", self.errors(bad))

    def test_steps_must_be_a_list(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["steps"] = "x"
        self.assertIn("items[0].steps: must be a list", self.errors(bad))


class MainTest(unittest.TestCase):
    def run_main(self, text):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = roadmap.main(io.StringIO(text))
        return code, out.getvalue(), err.getvalue()

    def test_prints_the_layout_and_exits_0(self):
        code, out, err = self.run_main(json.dumps(PLAN))
        self.assertEqual((code, out, err), (0, PRINTED, ""))

    def test_invalid_plan_exits_1_with_errors_on_stderr_only(self):
        code, out, err = self.run_main(json.dumps(plan(asked="")))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("asked: must be a non-empty string", err)

    def test_invalid_json_exits_1(self):
        code, out, err = self.run_main("{not json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("plan: not valid JSON", err)

    def test_oversized_input_exits_1(self):
        code, out, err = self.run_main(" " * (roadmap.MAX_INPUT + 1))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("plan: larger than", err)

    def test_empty_input_exits_1(self):
        code, _, err = self.run_main("")
        self.assertEqual(code, 1)
        self.assertIn("plan: not valid JSON", err)


if __name__ == "__main__":
    unittest.main()
