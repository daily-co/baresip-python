#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Griffe extension: the package's public names, and Sphinx roles as links.

The docstrings refer to other API objects with Sphinx roles
(``:meth:`UserAgent.dial <baresip.ua.UserAgent.dial>```), which mkdocstrings
would show as raw text. This turns each role into a Markdown cross-reference
(``[`UserAgent.dial`][baresip.ua.UserAgent.dial]``) that the docs site
resolves to the object's entry, relative to the docstring's own scope when
the target is not a full path. Loaded by ``mkdocs.yml``.
"""

from __future__ import annotations

import re
from typing import Any

import griffe

ROLE = re.compile(r":(?:class|meth|func|attr|mod|exc|data|obj):`(~?)([^`<]+?)(?:\s*<([^>]+)>)?`")


class SphinxRoles(griffe.Extension):
    """Rewrites Sphinx roles in every docstring of the loaded package.

    The site documents each public object under the name it is imported by
    (``baresip.UserAgent``), so a target spelled with its defining module
    (``baresip.ua.UserAgent``) is shortened to that name. A target outside
    ``baresip.__all__`` has no entry on the site and stays plain code.
    """

    def on_package(self, *, pkg: griffe.Module, **kwargs: Any) -> None:
        exports = set(pkg.exports or ())

        # The package imports some public names lazily, through a module-level
        # __getattr__ that static analysis cannot follow: give each one an alias
        # to its definition, as an eager import would.
        for name in sorted(exports - set(pkg.members)):
            for module in pkg.modules.values():
                if name in module.members:
                    pkg.set_member(name, griffe.Alias(name, module.members[name], parent=pkg))
                    break

        def target_of(path: str, scope: griffe.Object) -> str | None:
            parts = path.split(".")
            if parts[0] != pkg.name:
                try:
                    parts = [*scope.resolve(parts[0]).split("."), *parts[1:]]
                except (griffe.NameResolutionError, KeyError):
                    return path
            if len(parts) > 2 and parts[1] in pkg.modules and parts[2] in exports:
                return ".".join([pkg.name, *parts[2:]])
            if len(parts) > 1 and parts[1] in exports:
                return ".".join(parts)
            return None

        def walk(obj: griffe.Object) -> None:
            def link(match: re.Match[str]) -> str:
                tilde, text, target = match.group(1), match.group(2).strip(), match.group(3)
                target = (target or text).strip()
                if tilde:
                    text = text.rsplit(".", 1)[-1]
                resolved = target_of(target, obj)
                return f"[`{text}`][{resolved}]" if resolved else f"`{text}`"

            if obj.docstring is not None:
                obj.docstring.value = ROLE.sub(link, obj.docstring.value)
            for member in obj.members.values():
                if not member.is_alias:
                    walk(member)

        walk(pkg)
