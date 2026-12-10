"""Release workflow tests: version and release notes."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "release.py"
SPEC = importlib.util.spec_from_file_location("release", SCRIPT)
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)

TEMPLATE = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")


class ReleaseTests(unittest.TestCase):
    def test_the_labels_of_the_pull_request_choose_the_version(self) -> None:
        for labels, expected in (
            ([], "1.3.2"),
            (["minor"], "1.4.0"),
            (["major"], "2.0.0"),
            (["dependencies", "minor"], "1.4.0"),
        ):
            with self.subTest(labels=labels):
                self.assertEqual(release.next_version("v1.3.1", labels), expected)

    def test_the_first_release_is_1_0_0(self) -> None:
        self.assertEqual(release.next_version("", []), "1.0.0")
        self.assertEqual(release.next_version("", ["minor"]), "1.0.0")

    def test_the_notes_keep_only_the_sections_that_were_written(self) -> None:
        description = TEMPLATE.replace("### Fixed\n", "### Fixed\n\n- Fix a bug.\n")

        self.assertEqual(release.release_notes(description), "### Fixed\n\n- Fix a bug.")

    def test_a_heading_left_without_any_written_section_is_removed(self) -> None:
        description = "## Changes\n\n### New\n\n### Fixed\n\n## Upgrade notes\n\n- Migrated."

        self.assertEqual(
            release.release_notes(description), "## Upgrade notes\n\n- Migrated."
        )

    def test_the_links_to_the_closed_issues_stay_out_of_the_notes(self) -> None:
        description = "### Fixed\n\n- Fix a bug.\n\nCloses #16\nfixes #22\n\nIt closes #23 too."

        self.assertEqual(
            release.release_notes(description),
            "### Fixed\n\n- Fix a bug.\n\nIt closes #23 too.",
        )

    def test_windows_line_endings_are_normalized(self) -> None:
        self.assertEqual(
            release.release_notes("### New\r\n\r\n- Something new.\r\n"),
            "### New\n\n- Something new.",
        )

    def test_an_unwritten_description_gives_a_maintenance_release(self) -> None:
        self.assertEqual(release.release_notes(TEMPLATE), release.DEFAULT_NOTES)
        self.assertEqual(release.release_notes(""), release.DEFAULT_NOTES)


if __name__ == "__main__":
    unittest.main()
