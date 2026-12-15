#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""MkDocs hooks for the docs site, so that nothing is written twice.

A page pulls text from the repo with one-line directives:

- ``<!-- readme: Heading -->`` inserts the README's ``## Heading`` section,
  heading included unless the page's own title is the same words;
- ``<!-- readme-intro -->`` inserts the README's text between its title and
  its first ``##`` heading;
- ``<!-- include: CHANGELOG.md -->`` inserts a whole file, path relative to
  the repo root.

Links are then rewritten for the site. A link to a Markdown file under
``docs/`` becomes a link to that page, a link to the README becomes the home
page, and a link to any other file in the repo (an example, the bench) points
at the file on GitHub. An anchor link inside an inserted README section
points at the page that inserts the section it names. A link to a file that
does not exist, or a directive naming a section that does not exist, fails
the build. Loaded by ``mkdocs.yml``.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path

from markdown.extensions.toc import slugify
from mkdocs.exceptions import PluginError

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / "docs"
GITHUB = "https://github.com/daily-co/baresip-python/{kind}/main/{path}"

DIRECTIVE = re.compile(
    r"^<!-- (?:(readme): (.+?)|(readme-intro)|(include): (.+?)) -->$", re.MULTILINE
)
LINK = re.compile(r"(\]\()([^)\s]+)((?:\s+\"[^\"]*\")?\))")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.MULTILINE | re.DOTALL)

# README section slug -> docs-relative path of the page that inserts it.
_section_pages: dict[str, str] = {}


def _readme() -> tuple[str, dict[str, str]]:
    text = (REPO / "README.md").read_text()
    parts = re.split(r"^(?=## )", text, flags=re.MULTILINE)
    intro = parts[0].split("\n", 1)[1].strip() + "\n"
    sections = {part.splitlines()[0][3:].strip(): part.rstrip() + "\n" for part in parts[1:]}
    return intro, sections


def on_files(files, config):
    _, sections = _readme()
    _section_pages.clear()
    for file in files.documentation_pages():
        source = Path(file.abs_src_path).read_text()
        for match in DIRECTIVE.finditer(source):
            if match.group(1):
                heading = match.group(2)
                if heading not in sections:
                    raise PluginError(f"{file.src_uri}: the README has no section '## {heading}'")
                _section_pages[slugify(heading, "-")] = file.src_uri
    return files


def _rewrite_links(text: str, base: Path, page_uri: str, from_readme: bool) -> str:
    page_dir = posixpath.dirname(page_uri)

    def fix(match: re.Match[str]) -> str:
        target = match.group(2)
        if re.match(r"[a-z][a-z0-9+.-]*:", target) or target.startswith("/"):
            return match.group(0)
        path, _, fragment = target.partition("#")
        if not path:
            if not from_readme:
                return match.group(0)
            owner = _section_pages.get(fragment)
            if owner is None or owner == page_uri:
                return match.group(0)
            return (
                f"{match.group(1)}{posixpath.relpath(owner, page_dir)}#{fragment}{match.group(3)}"
            )
        resolved = (base / path).resolve()
        if not resolved.exists():
            raise PluginError(f"{page_uri}: link to a missing file: {target}")
        rel = resolved.relative_to(REPO).as_posix()
        if resolved == REPO / "README.md":
            new = posixpath.relpath("index.md", page_dir)
        elif resolved.is_relative_to(DOCS) and resolved.suffix == ".md":
            new = posixpath.relpath(resolved.relative_to(DOCS).as_posix(), page_dir)
        else:
            kind = "tree" if resolved.is_dir() else "blob"
            new = GITHUB.format(kind=kind, path=rel)
        if fragment:
            new += f"#{fragment}"
        return f"{match.group(1)}{new}{match.group(3)}"

    # Links inside fenced code are code, not links.
    out, last = [], 0
    for fence in FENCE.finditer(text):
        out.append(LINK.sub(fix, text[last : fence.start()]))
        out.append(fence.group(0))
        last = fence.end()
    out.append(LINK.sub(fix, text[last:]))
    return "".join(out)


def on_page_markdown(markdown, page, config, files):
    page_uri = page.file.src_uri
    page_base = (DOCS / page_uri).parent
    intro, sections = _readme()
    title = re.search(r"^# (.+)$", markdown, re.MULTILINE)

    out, last = [], 0
    for match in DIRECTIVE.finditer(markdown):
        out.append(_rewrite_links(markdown[last : match.start()], page_base, page_uri, False))
        if match.group(1):
            inserted, base, from_readme = sections[match.group(2)], REPO, True
            if title and title.group(1).strip() == match.group(2):
                inserted = inserted.split("\n", 1)[1].lstrip("\n")
        elif match.group(3):
            inserted, base, from_readme = intro, REPO, True
        else:
            path = REPO / match.group(5)
            if not path.is_file():
                raise PluginError(f"{page_uri}: include of a missing file: {match.group(5)}")
            inserted, base, from_readme = path.read_text(), path.parent, False
        out.append(_rewrite_links(inserted, base, page_uri, from_readme))
        last = match.end()
    out.append(_rewrite_links(markdown[last:], page_base, page_uri, False))
    return "".join(out)
