#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Print one version's section of CHANGELOG.md, for its GitHub Release notes.

The section is everything under the ``## [X.Y.Z]`` heading up to the next
``## `` heading, without the heading itself. Fails if the version has no
section, or an empty one, so a release never goes out with blank notes.

Usage: changelog_section.py VERSION [--changelog PATH]
VERSION may carry the tag's leading ``v`` (``v0.8.1`` and ``0.8.1`` both work).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def section(text: str, version: str) -> str:
    """Return the body of ``version``'s section of a Keep a Changelog file."""
    heading = f"## [{version}]"
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(heading)), None)
    if start is None:
        raise ValueError(f"CHANGELOG has no section for {version}")
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    body = "\n".join(lines[start + 1 : end]).strip()
    if not body:
        raise ValueError(f"CHANGELOG section for {version} is empty")
    return body + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version")
    parser.add_argument("--changelog", type=Path, default=REPO_ROOT / "CHANGELOG.md")
    args = parser.parse_args()
    try:
        sys.stdout.write(section(args.changelog.read_text(), args.version.removeprefix("v")))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
