#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""What the extension under test was built with."""

from pathlib import Path

_EXTRA = Path(__file__).resolve().parents[2] / ".native" / "include" / "bp_extra_modules.h"

HAS_AMR = _EXTRA.exists() and '"amr"' in _EXTRA.read_text()
