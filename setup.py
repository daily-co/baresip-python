#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Wheel-build entry point.

All project metadata lives in pyproject.toml; this file exists only because
``cffi_modules`` is a setup() keyword (registered by cffi through the
setuptools plugin mechanism) with no pyproject equivalent.

The extension is declared only when BARESIP_BUILD_EXT=1. Wheel builds set it
(see [tool.cibuildwheel] in pyproject.toml) after their before-all step has
produced the static libraries. Development installs leave it unset — a fresh
clone must `uv sync` before `make native` has ever run — and compile the
extension in place with `make ext` instead.

The README is also the PyPI page, where links relative to the repository go
nowhere. The long description is the README with those links pointing at the
release's tag on GitHub; the README itself keeps relative links, which GitHub
and the docs site resolve.
"""

import os
import re
from pathlib import Path

from setuptools import setup

HERE = Path(__file__).resolve().parent
GITHUB = "https://github.com/daily-co/baresip-python"
LINK = re.compile(r"(\]\()([^)\s]+)")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.MULTILINE | re.DOTALL)


def pypi_readme() -> str:
    """The README with relative links made absolute, for the PyPI page."""
    init = (HERE / "src" / "baresip" / "__init__.py").read_text()
    tag = "v" + re.search(r'^__version__ = "([^"]+)"', init, re.MULTILINE).group(1)

    def fix(match: re.Match[str]) -> str:
        target = match.group(2)
        if re.match(r"[a-z][a-z0-9+.-]*:", target):
            return match.group(0)
        path, _, fragment = target.partition("#")
        path = path or "README.md"
        kind = "tree" if (HERE / path).is_dir() else "blob"
        url = f"{GITHUB}/{kind}/{tag}/{path.lstrip('/')}"
        return f"{match.group(1)}{url}{'#' + fragment if fragment else ''}"

    text = (HERE / "README.md").read_text()
    out, last = [], 0
    for fence in FENCE.finditer(text):
        out.append(LINK.sub(fix, text[last : fence.start()]))
        out.append(fence.group(0))
        last = fence.end()
    out.append(LINK.sub(fix, text[last:]))
    return "".join(out)


kwargs = {
    "long_description": pypi_readme(),
    "long_description_content_type": "text/markdown",
}
if os.environ.get("BARESIP_BUILD_EXT") == "1":
    kwargs["cffi_modules"] = ["src/_native/build_ffi.py:ffi"]

setup(**kwargs)
