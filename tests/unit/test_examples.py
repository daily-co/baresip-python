#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The examples that need no server run to the end and say what they did.

Each runs in a process of its own, as a reader would run it. The examples
that call the FreeSWITCH bench are left to a person.
"""

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("baresip._native")

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def run(name: str) -> str:
    result = subprocess.run(
        [sys.executable, str(EXAMPLES / name)],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_transfer_with_context():
    out = run("11_transfer_with_context.py")
    assert "desk: call from the caller, order A-1042" in out
    assert "desk: context: caller=Dana, reason=refund, order=A-1042" in out


def test_amr_wideband():
    built = EXAMPLES.parent / ".native" / "include" / "bp_extra_modules.h"
    if not built.exists() or '"amr"' not in built.read_text():
        pytest.skip("this build has no AMR")
    out = run("13_amr_wideband.py")
    assert "audio: 16000 Hz (wideband, AMR-WB)" in out
    assert "s of the far end's audio" in out and "echoed 0.0 s" not in out


def test_bridged_transfer():
    out = run("12_bridged_transfer.py")
    assert "bot: caller bridged with sip:agent@" in out
    assert "bot: my audio is off while the calls are bridged" in out
    assert "agent: received digits '42#'" in out
    assert "caller's call closed (remote_hangup), agent's call closed (local_hangup)" in out
