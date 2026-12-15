"""Tests for issue-forms/: one GitHub issue form per ticket type, in step with the section table."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ticket_sections  # noqa: E402

FORMS = ROOT / "issue-forms"
CONFIG = {"tickets": {"types": dict.fromkeys(ticket_sections.EXTRA)}}
LABEL = re.compile(r"^\s*label:\s*(.+?)\s*$", re.MULTILINE)


def labels_of(ticket_type):
    """Return the textarea labels of a form, in file order."""
    return LABEL.findall((FORMS / f"{ticket_type}.yml").read_text(encoding="utf-8"))


class FormTest(unittest.TestCase):
    def test_one_form_per_type(self):
        self.assertEqual(sorted(p.stem for p in FORMS.glob("*.yml")), sorted(ticket_sections.EXTRA))

    def test_labels_match_section_table(self):
        for ticket_type in ticket_sections.EXTRA:
            with self.subTest(type=ticket_type):
                want = ticket_sections.required_sections(ticket_type, CONFIG)
                self.assertEqual(sorted(labels_of(ticket_type)), sorted(want))

    def test_type_first_and_common_sections_in_table_order(self):
        for ticket_type in ticket_sections.EXTRA:
            with self.subTest(type=ticket_type):
                labels = labels_of(ticket_type)
                self.assertEqual(labels[0], "Type")
                self.assertEqual(
                    [name for name in labels if name in ticket_sections.COMMON],
                    list(ticket_sections.COMMON),
                )

    def test_every_section_is_a_required_textarea(self):
        for ticket_type in ticket_sections.EXTRA:
            with self.subTest(type=ticket_type):
                text = (FORMS / f"{ticket_type}.yml").read_text(encoding="utf-8")
                count = len(labels_of(ticket_type))
                self.assertEqual(len(re.findall(r"^\s*- type: textarea\s*$", text, re.M)), count)
                self.assertEqual(len(re.findall(r"^\s*required: true\s*$", text, re.M)), count)
                self.assertNotRegex(text, r"type: (input|dropdown|checkboxes)")

    def test_type_textarea_is_prefilled_with_the_type_name(self):
        for ticket_type in ticket_sections.EXTRA:
            with self.subTest(type=ticket_type):
                text = (FORMS / f"{ticket_type}.yml").read_text(encoding="utf-8")
                block = text.split("- type: textarea")[1]
                self.assertRegex(block, r"label:\s*Type\s*\n")
                self.assertRegex(block, rf"(?m)^\s*value:\s*{re.escape(ticket_type)}\s*$")


if __name__ == "__main__":
    unittest.main()
