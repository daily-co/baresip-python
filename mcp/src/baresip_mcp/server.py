#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The MCP server: the phone's tools, as an AI assistant calls them."""

import logging
import os
import signal
import sys
from contextlib import asynccontextmanager
from typing import Any

import anyio
from baresip import BaresipError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from baresip_mcp.phone import Phone, PhoneError
from baresip_mcp.settings import Settings, SettingsError

INSTRUCTIONS = """\
A real phone line on a SIP account: place and answer calls, play test tones or WAV files,
record what the other side sends, press keys, transfer and hang up. Use it to test voice
apps, IVRs and SIP trunks.

Typical checks:
- Audio both ways: dial, then play_tone; "heard_meanwhile" lists the tones that came back
  (an echo service returns the same frequency).
- What a bot or IVR says: dial, then record_wav with stop_after_silence; "sound_s" and
  "first_sound_s" show whether and when it answered. The WAV path is in the result.
- An IVR menu: stay on one call and try the keys in turn: send_dtmf, then record_wav with
  stop_after_silence to hear what each key does. A key that should end the call shows up
  as an "ended" event from wait_for_event with cause "remote_hangup". Hanging up and
  dialing again tests a new session, not the same menu.
- Incoming calls: wait_for_event reports "incoming"; answer picks it up. If it times out
  more than once, tell the person the "callers_dial" address and ask whether to keep
  waiting.

Calls are named c1, c2, ... Hang up calls you placed when you are done.
"""

# The longest a tool waits for the phone, inside the 60 s many MCP clients
# allow a call; dial keeps a few seconds for hanging up an unanswered call.
MAX_WAIT_S = 55
MAX_RING_S = 50

_READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
_REACHES_OUT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
_IN_CALL = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
_ENDS_CALL = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)


def build_server(phone: Phone) -> MCPServer:
    """The MCP server for one phone; its lifespan starts and stops the phone."""

    @asynccontextmanager
    async def lifespan(_server):
        await phone.start()
        try:
            yield {}
        finally:
            await phone.close()

    server = MCPServer(name="baresip-mcp", instructions=INSTRUCTIONS, lifespan=lifespan)

    async def run(coro):
        try:
            return await coro
        except PhoneError as exc:
            raise ToolError(phone.scrub(str(exc))) from None
        except (BaresipError, OSError, ValueError, EOFError) as exc:
            # Anything else reaches the client as a bare "Error executing
            # tool", with no reason; say what went wrong instead.
            raise ToolError(phone.scrub(f"{type(exc).__name__}: {exc}")) from None

    @server.tool(annotations=_REACHES_OUT)
    async def dial(
        to: str, headers: dict[str, str] | None = None, timeout_s: float = 30
    ) -> dict[str, Any]:
        """Place a call and wait until it is answered or fails.

        Args:
            to: Who to call: a SIP URI (sip:bot@example.com), user@host, or an extension
                or phone number on the account's own server (1001, +15551234567).
            headers: Extra SIP headers for the INVITE, such as {"X-Test-Case": "refund"}.
            timeout_s: How long to let it ring, in seconds, up to 50.

        Returns the call id and the outcome: answered, busy, declined, no_answer or failed.
        """
        return await run(phone.dial(to, headers, min(max(timeout_s, 1), MAX_RING_S)))

    @server.tool(annotations=_REACHES_OUT)
    async def answer(call_id: str | None = None) -> dict[str, Any]:
        """Answer an incoming call.

        Args:
            call_id: The call to answer; the one ringing longest when omitted.
        """
        return await run(phone.answer(call_id))

    @server.tool(annotations=_ENDS_CALL)
    async def hangup(call_id: str) -> dict[str, Any]:
        """End a call. Returns how long it lasted and why it ended."""
        return await run(phone.hangup(call_id))

    @server.tool(annotations=_IN_CALL)
    async def send_dtmf(call_id: str, digits: str) -> dict[str, Any]:
        """Press keypad keys on a connected call.

        Args:
            call_id: The call.
            digits: The keys, from 0-9, *, # and A-D, for example "1" or "4321#".
        """
        return await run(phone.send_dtmf(call_id, digits))

    @server.tool(annotations=_IN_CALL)
    async def play_tone(
        call_id: str, frequency_hz: float = 1004, seconds: float = 2, level_dbfs: float = -13
    ) -> dict[str, Any]:
        """Play a sine wave into a connected call, and report what came back meanwhile.

        The result's "heard_meanwhile" lists the tones received while playing and just
        after, with their frequencies: dialing an echo service and seeing the same
        frequency come back proves audio flows both ways.

        Args:
            call_id: The call.
            frequency_hz: The tone's frequency: 1004 Hz is the usual telephone test tone.
                From 200 Hz up to 3440 Hz on an ordinary (8 kHz) phone call.
            seconds: How long to play it, up to 45.
            level_dbfs: Its RMS level in dB below full scale, from -60 to -3. Levels in
                the result are RMS too, so a tone that comes back unchanged reads the same.
        """
        return await run(phone.play_tone(call_id, frequency_hz, seconds, level_dbfs))

    @server.tool(annotations=_IN_CALL)
    async def play_wav(call_id: str, path: str) -> dict[str, Any]:
        """Play a WAV file into a connected call, and report what came back meanwhile.

        Any PCM WAV file works; it is converted to the call's audio format. Returns when
        it has been played. The longest file is 45 seconds.

        Args:
            call_id: The call.
            path: The WAV file's path on this machine.
        """
        return await run(phone.play_wav(call_id, path))

    @server.tool(annotations=_IN_CALL)
    async def record_wav(
        call_id: str, seconds: float = 10, stop_after_silence: float | None = None
    ) -> dict[str, Any]:
        """Record what the far end sends, from now on, to a WAV file.

        Returns the file's path and what it holds: "sound_s" (seconds louder than line
        noise), "first_sound_s" (when sound began), and "tones" (pure tones, with their
        frequencies).

        Args:
            call_id: The call.
            seconds: The longest to record, up to 45. Record again to keep listening.
            stop_after_silence: Stop early once the far end has made a sound and then
                been quiet this many seconds: right for recording one reply.
        """
        return await run(phone.record_wav(call_id, seconds, stop_after_silence))

    @server.tool(annotations=_ENDS_CALL)
    async def transfer(call_id: str, target: str) -> dict[str, Any]:
        """Hand a connected call over to another destination (a blind transfer).

        On success this phone leaves the call. Whether the target answers is up to the
        far end's switch.

        Args:
            call_id: The call.
            target: Where to send it, written as for dial.
        """
        return await run(phone.transfer(call_id, target))

    @server.tool(annotations=_READ_ONLY)
    async def list_calls() -> dict[str, Any]:
        """Every call since the server started, with its state, oldest first."""
        return phone.list_calls()

    @server.tool(annotations=_READ_ONLY)
    async def call_status(call_id: str) -> dict[str, Any]:
        """One call's state, duration, digits received and audio quality.

        Quality (packets, loss, jitter, round trip) comes from the RTCP reports the far
        end sends, every few seconds, so it is missing early in a call.
        """
        try:
            return phone.status(call_id)
        except PhoneError as exc:
            raise ToolError(str(exc)) from None

    @server.tool(annotations=_READ_ONLY)
    async def wait_for_event(call_id: str | None = None, timeout_s: float = 30) -> dict[str, Any]:
        """Wait for the next event not yet returned: incoming, ringing, answered, digit,
        ended or time_limit.

        Args:
            call_id: Only this call's events; any call's when omitted.
            timeout_s: How long to wait, up to 55 seconds.
        """
        return await run(phone.wait_for_event(call_id, min(max(timeout_s, 0), MAX_WAIT_S)))

    return server


def main() -> None:
    """Run the server over stdio, configured from the environment."""
    logging.basicConfig(
        stream=sys.stderr,  # stdout carries the MCP messages and nothing else
        level=os.environ.get("BARESIP_MCP_LOG", "WARNING").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        phone = Phone(Settings.from_env())
    except SettingsError as exc:
        phone = Phone(None, str(exc))
    anyio.run(serve, build_server(phone), phone)
    sys.stdout.flush()
    # The SDK's stdin reader thread may still be blocked in a read; the phone
    # is closed, so nothing is left to wait for.
    os._exit(0)


async def serve(server: MCPServer, phone: Phone) -> None:
    """Serve over stdio until stdin closes or a stop signal arrives.

    MCP clients stop a server by closing its stdin or by signalling it. Closing
    stdin ends the server through its lifespan. A signal closes the phone
    directly, then exits: the SDK reads stdin in a thread that a cancellation
    cannot stop. Either way the phone unregisters, so the provider does not go
    on ringing a dead address.
    """
    async with anyio.create_task_group() as tasks:

        async def stop_on_signal() -> None:
            with anyio.open_signal_receiver(
                signal.SIGTERM, signal.SIGINT, signal.SIGHUP
            ) as signals:
                async for _ in signals:
                    await phone.close()
                    sys.stdout.flush()
                    os._exit(0)

        tasks.start_soon(stop_on_signal)
        await server.run_stdio_async()
        tasks.cancel_scope.cancel()
