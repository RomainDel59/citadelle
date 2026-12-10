"""Steps of the release workflow that are worth testing: version and release notes.

Usage:
    release.py version <last tag> [labels...]   print the next version
    release.py notes                            read the pull request description on stdin and print
                                                the release notes
"""

from __future__ import annotations

import re
import sys

FIRST_VERSION = "1.0.0"
DEFAULT_NOTES = "Maintenance release."
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
HEADING = re.compile(r"^#{1,6}\s")
# Lines that link the pull request to the issues it closes: they are for GitHub, not for the notes.
CLOSING = re.compile(
    r"^\s*(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#\d+\s*$", re.IGNORECASE
)


def next_version(last_tag: str, labels: list[str]) -> str:
    """The version after the last tag: a `major` or `minor` label chooses the bump, a patch
    otherwise."""
    if not last_tag:
        return FIRST_VERSION
    major, minor, patch = (int(part) for part in last_tag.removeprefix("v").split("."))
    if "major" in labels:
        return f"{major + 1}.0.0"
    if "minor" in labels:
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def release_notes(description: str) -> str:
    """The pull request description without the comments of its template, its links to the
    issues it closes, and the sections left empty."""
    text = COMMENT.sub("", description.replace("\r\n", "\n"))
    lines = [line for line in text.split("\n") if not CLOSING.match(line)]
    while True:
        kept = [
            line
            for index, line in enumerate(lines)
            if not empty_section(line, lines[index + 1 :])
        ]
        if kept == lines:
            break
        # Removing a section can leave its parent heading empty in turn.
        lines = kept
    notes = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return notes or DEFAULT_NOTES


def empty_section(line: str, following_lines: list[str]) -> bool:
    """A heading followed by nothing, or by a heading of the same or a higher level, has an
    empty section."""
    if not HEADING.match(line):
        return False
    following = next((item for item in following_lines if item.strip()), None)
    return following is None or bool(
        HEADING.match(following) and heading_level(following) <= heading_level(line)
    )


def heading_level(line: str) -> int:
    return len(line) - len(line.lstrip("#"))


def main(arguments: list[str]) -> None:
    command, *rest = arguments
    if command == "version":
        print(next_version(rest[0] if rest else "", rest[1:]))
    elif command == "notes":
        print(release_notes(sys.stdin.read()))
    else:
        raise SystemExit(f"Unknown command: {command}")


if __name__ == "__main__":
    main(sys.argv[1:])
