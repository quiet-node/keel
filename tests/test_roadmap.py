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

PLAN = {
    "name": "Slow login",
    "asked": "Find why login takes 8 seconds and fix it.",
    "items": [
        {"title": "Reproduce the 8 seconds", "state": "done", "steps": [{"title": "Run the login twice", "state": "done"}]},
        {
            "title": "Find the cause",
            "state": "now",
            "who": "waiting on you for production timings",
            "steps": [
                {"title": "Time each login stage", "state": "done"},
                {"title": "Read the session lookup", "state": "todo"},
            ],
        },
        {"title": "Fix it", "state": "todo", "steps": [{"title": "Cache the lookup", "state": "todo"}]},
        {"title": "Prove it with before and after timings", "state": "todo"},
    ],
}

DEFAULT = """# Slow login: roadmap

Asked: Find why login takes 8 seconds and fix it.

- ~~Reproduce the 8 seconds~~
- **Find the cause (now): waiting on you for production timings**
  - ~~Time each login stage~~
  - Read the session lookup
- Fix it
- Prove it with before and after timings
"""

DETAIL = """# Slow login: roadmap

Asked: Find why login takes 8 seconds and fix it.

- ~~Reproduce the 8 seconds~~
  - ~~Run the login twice~~
- **Find the cause (now): waiting on you for production timings**
  - ~~Time each login stage~~
  - Read the session lookup
- Fix it
  - Cache the lookup
- Prove it with before and after timings
"""


def plan(**changes):
    """Return a deep copy of PLAN with the given top-level keys replaced."""
    copied = copy.deepcopy(PLAN)
    copied.update(changes)
    return copied


class RenderTest(unittest.TestCase):
    def test_default_shows_steps_of_the_open_item_only(self):
        self.assertEqual(roadmap.render(PLAN, detail=False), DEFAULT)

    def test_detail_shows_every_items_steps_with_done_struck(self):
        self.assertEqual(roadmap.render(PLAN, detail=True), DETAIL)

    def test_no_open_item_shows_no_steps(self):
        items = [dict(item, state="todo") for item in PLAN["items"]]
        for item in items:
            item.pop("who", None)
        out = roadmap.render(plan(items=items), detail=False)
        self.assertNotIn("  - ", out)
        self.assertNotIn("(now)", out)

    def test_every_item_done_is_all_struck(self):
        items = [{"title": "Fix it", "state": "done"}, {"title": "Ship it", "state": "done"}]
        out = roadmap.render(plan(items=items), detail=False)
        self.assertEqual(out.splitlines()[4:], ["- ~~Fix it~~", "- ~~Ship it~~"])

    def test_output_ends_with_one_newline(self):
        out = roadmap.render(PLAN, detail=False)
        self.assertTrue(out.endswith("\n"))
        self.assertFalse(out.endswith("\n\n"))

    def test_no_icons_or_counts_in_the_output(self):
        out = roadmap.render(PLAN, detail=True)
        self.assertEqual(out, out.encode("ascii").decode("ascii"))
        self.assertNotRegex(out, r"\d+ of \d+|\[.\]")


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
        bad["items"][0]["steps"][0]["state"] = "done"
        bad["items"][0]["steps"][0]["who"] = "x"
        self.assertIn("items[0].steps[0]: unknown key 'who'", self.errors(bad))

    def test_name_and_asked_are_required_text(self):
        self.assertIn("name: must be a non-empty string", self.errors(plan(name="")))
        self.assertIn("asked: must be a non-empty string", self.errors(plan(asked=7)))

    def test_items_must_be_a_non_empty_list(self):
        self.assertIn("items: must be a non-empty list", self.errors(plan(items=[])))
        self.assertIn("items: must be a non-empty list", self.errors(plan(items="x")))

    def test_state_must_be_known(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["state"] = "blocked"
        self.assertIn("items[0].state: must be done, now, or todo", self.errors(bad))

    def test_a_step_is_done_or_todo(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][1]["steps"][0]["state"] = "now"
        self.assertIn("items[1].steps[0].state: must be done or todo", self.errors(bad))

    def test_only_one_item_is_open(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][2].update(state="now", who="the agent is fixing it")
        self.assertIn("items: only one item may be open now", self.errors(bad))

    def test_open_item_needs_who_and_others_must_not_have_one(self):
        bad = copy.deepcopy(PLAN)
        del bad["items"][1]["who"]
        self.assertIn("items[1].who: the open item needs a who-acts-next clause", self.errors(bad))
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["who"] = "waiting on you"
        self.assertIn("items[0].who: only the open item has one", self.errors(bad))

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

    def test_open_line_stays_within_the_line_limit(self):
        bad = copy.deepcopy(PLAN)
        bad["items"][1].update(title="t" * 120, who="w" * 120)
        self.assertIn("items[1]: the open line is longer than 120 characters", self.errors(bad))
        ok = copy.deepcopy(PLAN)
        ok["items"][1].update(title="t" * 55, who="w" * 51)
        self.assertEqual(self.errors(ok), [])
        self.assertLessEqual(max(map(len, roadmap.render(ok, detail=False).splitlines())), 120)

    def test_every_printed_line_stays_within_the_line_limit(self):
        full = {
            "name": "n" * 109,
            "asked": "a" * 113,
            "items": [
                {"title": "d" * 114, "state": "done", "steps": [{"title": "s" * 112, "state": "done"}]},
                {"title": "t" * 114, "state": "todo", "steps": [{"title": "u" * 112, "state": "todo"}]},
            ],
        }
        self.assertEqual(self.errors(full), [])
        self.assertLessEqual(max(map(len, roadmap.render(full, detail=True).splitlines())), 120)
        for path, change in (
            ("name", lambda p: p.update(name="n" * 110)),
            ("asked", lambda p: p.update(asked="a" * 114)),
            ("items[0].title", lambda p: p["items"][0].update(title="d" * 115)),
            ("items[0].steps[0].title", lambda p: p["items"][0]["steps"][0].update(title="s" * 113)),
        ):
            with self.subTest(path=path):
                over = copy.deepcopy(full)
                change(over)
                self.assertTrue(any(error.startswith(f"{path}: longer than") for error in self.errors(over)))

    def test_a_name_may_start_with_a_hash_but_a_title_may_not(self):
        self.assertEqual(self.errors(plan(name="#12 Export notes")), [])
        bad = copy.deepcopy(PLAN)
        bad["items"][0]["steps"][0]["title"] = "#12 first"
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
    def run_main(self, text, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = roadmap.main(list(args), io.StringIO(text))
        return code, out.getvalue(), err.getvalue()

    def test_prints_the_layout_and_exits_0(self):
        code, out, err = self.run_main(json.dumps(PLAN))
        self.assertEqual((code, out, err), (0, DEFAULT, ""))

    def test_detail_flag(self):
        code, out, _ = self.run_main(json.dumps(PLAN), "--detail")
        self.assertEqual((code, out), (0, DETAIL))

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
