"""Run the commands the docs tell a reader to run, and check what they print.

Every step names the page that shows its command, and the lines it must print.
A step passes only when its command appears on that page word for word, the
expected lines appear in the output, and (for a success) on the page too, so
the page and the program cannot drift apart. Failure steps check that a
mistake ends with the one-line hint the examples print, and a non-zero exit.

Run from the repository root, with uv on the PATH:

    python3 scripts/check_docs_commands.py              # needs `make bench-up`
    python3 scripts/check_docs_commands.py --no-bench   # what runs without it
    python3 scripts/check_docs_commands.py --remote     # fetch examples from main

Commands that name an example by its GitHub URL run the local file instead,
unless --remote is given, so a pull request checks its own examples.
"""

import argparse
import os
import platform
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = "https://raw.githubusercontent.com/daily-co/baresip-python/main/"
TIMEOUT = 120


@dataclass
class Step:
    name: str
    cmd: str
    page: str | None = None  # the page that shows cmd, word for word
    expect: list[str] = field(default_factory=list)  # lines in the output
    shown: bool = True  # the page shows those lines too (successes only)
    exit_code: int = 0
    bench: bool = True  # needs the local test switch
    # A second command run while this one is up (the other terminal), and
    # the line this one prints once it is ready for it.
    then: str | None = None
    ready: str | None = None
    then_expect: list[str] = field(default_factory=list)
    no_sound_card: bool = False  # runs only on a machine without one
    # Run from a folder outside the clone, as a reader without one does: uv then
    # ignores the repository's .python-version and picks a Python by itself.
    outside_clone: bool = False


CALLS = "docs/tutorials/calls.md"
IVR = "docs/tutorials/ivr.md"
START = "docs/get-started.md"
ORIGINATE = 'docker exec baresip-bench-freeswitch fs_cli -x "originate user/1001 &echo()"'

STEPS = [
    Step(
        "bridged transfer, no server",
        f"uv run {RAW}examples/12_bridged_transfer.py",
        page=START,
        expect=["bot: caller's call closed (remote_hangup), agent's call closed (local_hangup)"],
        bench=False,
        outside_clone=True,
    ),
    Step(
        "dial",
        "uv run examples/02_dial.py",
        page=CALLS,
        expect=["hung up", "9486 is busy — as expected"],
    ),
    Step(
        "answer with a greeting",
        "uv run examples/04_answer_wav_bot.py",
        page=CALLS,
        ready="waiting for a call",
        then=ORIGINATE,
        expect=["greeting finished — still recording the caller", "time is up, hanging up"],
    ),
    Step(
        "IVR",
        "uv run examples/05_dtmf_ivr.py",
        page=IVR,
        ready="IVR ready",
        then="SIP_USER=1002 uv run examples/05_dtmf_ivr.py sip:1001@127.0.0.1:15060",
        expect=["caller pressed 1 (", "caller pressed 2 (", "call finished"],
        then_expect=["connected to sip:1001@127.0.0.1:15060; pressing 1, then 2"],
    ),
    Step(
        "a Python the wheels cover",
        "uv run --python 3.13 examples/02_dial.py",
        page=START,
        expect=["hung up"],
        shown=False,
    ),
    # Mistakes: each ends with what to check, and exit status 1.
    Step(
        "test switch not running",
        "SIP_DOMAIN=127.0.0.1:15999 uv run examples/02_dial.py",
        expect=["could not register with 127.0.0.1:15999", "make bench-up"],
        exit_code=1,
        bench=False,
    ),
    Step(
        "unknown host",
        "SIP_DOMAIN=no-such-host.invalid SIP_DIAL=sip:x@no-such-host.invalid"
        " uv run examples/02_dial.py",
        expect=["could not register with no-such-host.invalid", "check SIP_DOMAIN"],
        exit_code=1,
        bench=False,
    ),
    Step(
        "own domain, nobody to call",
        "SIP_DOMAIN=sip.example.com uv run examples/02_dial.py",
        expect=["set SIP_DIAL to the address to call"],
        exit_code=1,
        bench=False,
    ),
    Step(
        "wrong password",
        "SIP_PASS=wrong uv run examples/02_dial.py",
        expect=["403 Forbidden", "check SIP_USER and SIP_PASS"],
        exit_code=1,
    ),
    Step(
        "nobody at that address",
        "SIP_DIAL=sip:5555@127.0.0.1:15060 uv run examples/02_dial.py",
        expect=["the call to sip:5555@127.0.0.1:15060 failed", "404 Not Found"],
        exit_code=1,
    ),
    Step(
        "softphone without a sound card",
        "SIP_DIAL=sip:9196@127.0.0.1:15060 uv run examples/06_softphone.py",
        expect=["this machine has no sound card"],
        exit_code=1,
        no_sound_card=True,
    ),
    Step(
        "TLS without the bench certificate",
        "uv run examples/10_encrypted_call.py",
        expect=["set SIP_CA_FILE=bench/certs/cert.pem"],
        exit_code=1,
        bench=False,
    ),
]


def has_sound_card() -> bool:
    return platform.system() == "Darwin" or os.path.exists("/dev/snd")


def page_text(page: str) -> str:
    # Pages wrap long commands with a trailing backslash; join them back.
    return re.sub(r"\\\n\s*", "", (ROOT / page).read_text())


def localize(cmd: str, remote: bool, outside: str | None = None) -> str:
    if outside and not remote:
        # A copy of the example, away from the clone's .python-version.
        for name in re.findall(re.escape(RAW) + r"(examples/\S+\.py)", cmd):
            shutil.copy(ROOT / name, outside)
            cmd = cmd.replace(RAW + name, Path(name).name)
        return cmd
    return cmd if remote else cmd.replace(RAW, "")


class Running:
    """A command in its own process group, its output read as it comes."""

    def __init__(self, cmd: str, cwd: Path | str = ROOT):
        self.proc = subprocess.Popen(
            cmd, shell=True, cwd=cwd, text=True, start_new_session=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )  # fmt: skip
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.seen: list[str] = []
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def wait_for(self, text: str) -> bool:
        """Wait until the command prints a line containing ``text``."""
        deadline = time.monotonic() + TIMEOUT
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = self.lines.get(timeout=left)
            except queue.Empty:
                break
            if line is None:
                return False
            self.seen.append(line)
            if text in line:
                return True
        return False

    def finish(self) -> tuple[str, int]:
        """Wait for the command to end, or kill it: its output and exit status."""
        try:
            self.proc.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            self.seen.append(f"[still running after {TIMEOUT} s, killed]\n")
        # The shell may have left its children running; they hold the output open.
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()
        self.reader.join(timeout=5)
        while not self.lines.empty():
            line = self.lines.get_nowait()
            if line is not None:
                self.seen.append(line)
        return "".join(self.seen), self.proc.returncode


def run(step: Step, remote: bool) -> list[str]:
    problems = []
    if step.page:
        text = page_text(step.page)
        for shown in [step.cmd, step.then] if step.then else [step.cmd]:
            if shown not in text:
                problems.append(f"{step.page} does not show `{shown}`")
        if step.exit_code == 0 and step.shown:
            for line in step.expect:
                if line not in text:
                    problems.append(f"{step.page} does not show the output line {line!r}")

    outside = tempfile.mkdtemp() if step.outside_clone else None
    main = Running(localize(step.cmd, remote, outside), cwd=outside or ROOT)
    other = ""
    if step.then:
        if not main.wait_for(step.ready):
            problems.append(f"never printed {step.ready!r}")
        else:
            other, code = Running(localize(step.then, remote)).finish()
            if code != 0:
                problems.append(f"`{step.then}` exited {code}:\n{other}")
    output, code = main.finish()
    if outside:
        shutil.rmtree(outside, ignore_errors=True)

    if code != step.exit_code:
        problems.append(f"exit status {code}, expected {step.exit_code}")
    for line in step.expect:
        if line not in output:
            problems.append(f"output lacks {line!r}")
    if step.exit_code == 0 and "no audio arrived" in output + other:
        problems.append("a call carried no audio")
    for line in step.then_expect:
        if line not in other:
            problems.append(f"the second command's output lacks {line!r}")
    if problems:
        problems.append(f"output:\n{output}{other}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-bench", action="store_true", help="skip steps that need the switch")
    parser.add_argument("--remote", action="store_true", help="fetch examples by their URLs")
    parser.add_argument("-k", help="run only steps whose name contains this")
    parser.add_argument("--skip", action="append", default=[], help="skip this step by name")
    args = parser.parse_args()

    failed = 0
    for step in STEPS:
        if (
            (args.no_bench and step.bench)
            or (args.k and args.k not in step.name)
            or step.name in args.skip
            or (step.no_sound_card and has_sound_card())
        ):
            continue
        began = time.monotonic()
        problems = run(step, args.remote)
        took = time.monotonic() - began
        print(f"{'FAIL' if problems else 'ok  '} {step.name} ({took:.0f} s)", flush=True)
        for problem in problems:
            print("     " + problem.replace("\n", "\n     "), flush=True)
        failed += bool(problems)
    print(f"{failed} failed" if failed else "all passed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(main())
