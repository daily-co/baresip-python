#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The phone the tools drive: one SIP account, its calls, and their events.

One :class:`Phone` lives for the whole server process. It starts the
baresip-python runtime on the server's own event loop, which is the loop the
binding delivers call events to.

Every established call gets a receive reader: a task that drains the call's
received audio into a rolling buffer of the last two minutes. Audio the far
end sends while a tone is playing (an echo, say) is then still there to
analyze when the playing ends, and the binding's own receive buffer, which
keeps less than a second, never overflows.
"""

import asyncio
import logging
import os
import re
import stat
import time
from array import array
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from baresip import (
    Account,
    AudioNotActive,
    AudioRestarted,
    BaresipError,
    CallBusy,
    CallDeclined,
    CallFailed,
    CallState,
    CallTimeout,
    Config,
    Event,
    StaleHandleError,
    TransferFailed,
)

from baresip_mcp import audio
from baresip_mcp.settings import Settings, SettingsError

logger = logging.getLogger("baresip_mcp")

# Received audio kept per call, in seconds: the longest recording plus a margin.
RX_KEEP_S = 130

# The longest recording, and the longest file or tone that is played. With
# the work around them, a tool call still finishes within 55 s, inside the
# 60 s that many MCP clients allow one.
MAX_RECORD_S = 45
MAX_PLAY_S = 45

# After playing, how long received audio is still collected: long enough for
# an echo or a reply tone to come back over a slow path.
PLAY_TAIL_S = 0.6

# How much longer than the audio itself playing may take before the call is
# taken to have stopped accepting audio.
SEND_MARGIN_S = 5

# How many events are kept for wait_for_event when nobody collects them.
MAX_EVENTS = 1000

_DIGITS = re.compile(r"^[0-9A-D*#]+$")
_HEADER_NAME = re.compile(r"^[A-Za-z0-9!%'*+._`~-]+$")

# Headers that decide where a call goes or what it is; dial refuses them, so
# a header cannot route a call past the allowlist.
_CALL_DEFINING_HEADERS = frozenset(
    h.lower()
    for h in (
        "Via",
        "v",
        "From",
        "f",
        "To",
        "t",
        "Call-ID",
        "i",
        "CSeq",
        "Contact",
        "m",
        "Route",
        "Record-Route",
        "Max-Forwards",
        "Content-Length",
        "l",
        "Content-Type",
        "c",
        "Content-Encoding",
        "e",
        "Refer-To",
        "r",
        "Referred-By",
        "b",
        "Replaces",
        "Authorization",
        "Proxy-Authorization",
        "Require",
        "Proxy-Require",
        "Expires",
    )
)


class _Closed:
    """Stands in for the CALL_CLOSED event of a call that ended before it was recorded."""

    event = Event.CALL_CLOSED


class PhoneError(Exception):
    """A tool cannot do what it was asked; the message says why and what to do."""


@dataclass
class CallRecord:
    """One call, as the tools see it."""

    id: str
    call: object
    direction: str  # "outbound" or "inbound"
    peer: str | None
    started: float = field(default_factory=time.monotonic)
    answered: float | None = None
    ended: float | None = None
    end_cause: str | None = None
    end_reason: str | None = None
    stats: object | None = None  # the latest CallStats
    digits: list[str] = field(default_factory=list)
    rx: array = field(default_factory=lambda: array("h"))
    rx_rate: int = 0
    rx_base: int = 0  # absolute index of rx[0] in the call's received samples
    rx_seconds: float = 0.0  # all audio received, at whatever rates it came
    playing: bool = False
    answering: bool = False
    reader: asyncio.Task | None = None
    timer: asyncio.TimerHandle | None = None
    closed: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def rx_end(self) -> int:
        return self.rx_base + len(self.rx)

    @property
    def state(self) -> str:
        if self.ended is not None:
            return "ended"
        if self.answered is not None:
            return "connected"
        return "ringing" if self.direction == "inbound" else "calling"

    def received_since(self, start: int) -> array:
        """The mono samples received from absolute index ``start`` on."""
        return self.rx[max(0, start - self.rx_base) :]


class Phone:
    """One SIP account and its calls.

    Args:
        settings: The configuration, or None when it could not be read.
        settings_error: Why the configuration could not be read.
        runtime_factory: Builds the runtime; the binding's ``Runtime`` by
            default. Tests pass a fake.
        ua_factory: Creates the user agent; ``UserAgent.create`` by default.
    """

    def __init__(
        self,
        settings: Settings | None,
        settings_error: str | None = None,
        *,
        runtime_factory=None,
        ua_factory=None,
    ):
        self.settings = settings
        self._error = settings_error
        self._runtime_factory = runtime_factory
        self._ua_factory = ua_factory
        self._runtime = None
        self._ua = None
        self._calls: dict[str, CallRecord] = {}
        self._next_id = 1
        self._events: list[dict] = []
        self._event_seq = 0
        self._changed = asyncio.Event()
        self._closing = False
        self._dialing = 0
        self._background: set[asyncio.Task] = set()
        self._recording_seq = 0

    # -- life ------------------------------------------------------------

    async def start(self) -> None:
        """Start the SIP stack and register the account.

        A failure is kept, not raised: the server stays up, and every tool
        answers with the reason, which an MCP client shows far better than a
        server that would not start.
        """
        if self._error:
            logger.error("%s", self._error)
            return
        s = self.settings
        try:
            if self._runtime_factory is None:
                from baresip import Runtime, UserAgent

                self._runtime_factory = Runtime
                self._ua_factory = UserAgent.create
            self._runtime = self._runtime_factory()
            await self._runtime.start(
                Config(net_interface=s.net_interface, max_concurrent_calls=s.max_calls)
            )
            nat = ("medianat=stun", f"stunserver={s.stun_server}") if s.stun_server else ()
            account = Account(
                user=s.user,
                password=s.password,
                domain=s.domain,
                registrar=s.registrar,
                reg_interval=s.reg_interval,
                transport=s.transport,
                auth_user=s.auth_user,
                extra_params=nat,
            )
            # "reject": a REFER from the far end must not be able to steer
            # this phone into calling numbers nobody asked it to.
            self._ua = await self._ua_factory(self._runtime, account, transfer_policy="reject")
            self._ua.on_incoming(self._on_incoming)
            if s.reg_interval > 0:
                await self._ua.register()
                logger.info("registered %s@%s", s.user, s.domain)
        except (BaresipError, ValueError, OSError) as exc:
            self._error = self.scrub(
                f"The phone could not start ({type(exc).__name__}: {exc}). Check the SIP_* "
                "settings in the MCP client's configuration for this server, then restart it."
            )
            logger.error("%s", self._error)

    async def close(self) -> None:
        """Hang up every call and stop the SIP stack."""
        self._closing = True
        for rec in list(self._calls.values()):
            if rec.ended is None:
                try:
                    await rec.call.hangup()
                except BaresipError as exc:
                    logger.debug("hanging up %s on close: %s", rec.id, exc)
            self._stop_reader(rec)
        if self._ua is not None and self.settings.reg_interval > 0:
            try:
                await asyncio.wait_for(self._ua.unregister(), 3)
            except (BaresipError, TimeoutError) as exc:
                logger.debug("unregistering on close: %s", exc)
        if self._runtime is not None:
            try:
                await self._runtime.close()
            except Exception:
                logger.exception("closing the runtime")

    def scrub(self, text: str) -> str:
        """Remove the account password from text that leaves the server."""
        if self.settings and self.settings.password:
            text = text.replace(self.settings.password, "********")
        return text

    def _ready(self) -> None:
        if self._error:
            raise PhoneError(self._error)
        if self._ua is None:
            raise PhoneError("The phone is still starting; try again in a moment.")

    # -- calls -----------------------------------------------------------

    def _record(self, call, direction: str, peer: str | None) -> CallRecord:
        rec = CallRecord(id=f"c{self._next_id}", call=call, direction=direction, peer=peer)
        self._next_id += 1
        self._calls[rec.id] = rec
        call.on(lambda ev, rec=rec: self._on_call_event(rec, ev))
        call.on_dtmf(lambda d, rec=rec: self._on_digit(rec, d))
        call.on_rtcp(lambda st, rec=rec: setattr(rec, "stats", st))
        loop = asyncio.get_running_loop()
        rec.timer = loop.call_later(
            self.settings.max_call_s, lambda: loop.create_task(self._expire(rec))
        )
        if call.state is CallState.CLOSED:  # ended before it reached us
            self._on_call_event(rec, _Closed)
        return rec

    def _get(self, call_id: str) -> CallRecord:
        rec = self._calls.get(call_id)
        if rec is None:
            known = ", ".join(self._calls) or "none"
            raise PhoneError(
                f"No call {call_id!r}. Known calls: {known}. Call ids look like c1; "
                "to call a number or address, use dial."
            )
        return rec

    def _connected(self, call_id: str) -> CallRecord:
        rec = self._get(call_id)
        if rec.ended is not None:
            raise PhoneError(f"Call {call_id} has ended ({rec.end_cause}).")
        if rec.answered is None:
            raise PhoneError(f"Call {call_id} is not connected yet.")
        return rec

    def _open_calls(self) -> list[CallRecord]:
        return [r for r in self._calls.values() if r.ended is None]

    def _on_incoming(self, call) -> None:
        if self._closing:
            return
        rec = self._record(call, "inbound", call.peer)
        self._emit("incoming", rec, peer=call.peer, headers=dict(call.headers or {}))

    def _on_call_event(self, rec: CallRecord, ev) -> None:
        if ev.event is Event.CALL_RINGING and rec.direction == "outbound":
            self._emit("ringing", rec)
        elif ev.event is Event.CALL_ESTABLISHED and rec.answered is None:
            rec.answered = time.monotonic()
            rec.reader = asyncio.get_running_loop().create_task(self._read_audio(rec))
            self._emit("answered", rec)
        elif ev.event is Event.CALL_CLOSED and rec.ended is None:
            rec.ended = time.monotonic()
            cause = rec.call.close_cause
            rec.end_cause = cause.value if cause is not None else "unknown"
            rec.end_reason = rec.call.close_reason
            if rec.call.final_stats is not None:
                rec.stats = rec.call.final_stats
            if rec.timer is not None:
                rec.timer.cancel()
            self._stop_reader(rec)
            rec.closed.set()
            self._emit(
                "ended",
                rec,
                cause=rec.end_cause,
                reason=self.scrub(rec.end_reason) if rec.end_reason else None,
            )

    def _on_digit(self, rec: CallRecord, digit_event) -> None:
        rec.digits.append(digit_event.digit)
        self._emit("digit", rec, digit=digit_event.digit, duration_ms=digit_event.duration_ms)

    async def _expire(self, rec: CallRecord) -> None:
        if rec.ended is None:
            logger.warning("call %s reached BARESIP_MCP_MAX_CALL_SECS; hanging up", rec.id)
            self._emit("time_limit", rec, max_call_s=self.settings.max_call_s)
            await self._hangup(rec)

    async def _hangup(self, rec: CallRecord) -> None:
        try:
            await rec.call.hangup()
        except StaleHandleError:
            pass  # the far end ended it at the same moment
        try:
            await asyncio.wait_for(rec.closed.wait(), 3)
        except TimeoutError:
            pass

    async def dial(self, to: str, headers: dict | None = None, timeout: float = 30) -> dict:
        """Place a call and wait for its outcome."""
        self._ready()
        uri = self._allowed_uri(to)
        for name, value in (headers or {}).items():
            if not _HEADER_NAME.match(name) or any(c in str(value) for c in "\r\n"):
                raise PhoneError(f"Header {name!r} is not one header name with a one-line value.")
            if name.lower() in _CALL_DEFINING_HEADERS:
                raise PhoneError(f"The {name} header cannot be set: it decides where a call goes.")
        if len(self._open_calls()) + self._dialing >= self.settings.max_calls:
            raise PhoneError(
                f"Already {self.settings.max_calls} calls at once (BARESIP_MCP_MAX_CALLS); "
                "hang one up first."
            )
        self._dialing += 1
        try:
            call = await self._ua.dial(uri, headers or None)
        finally:
            self._dialing -= 1
        rec = self._record(call, "outbound", uri)
        outcome, reason = "answered", None
        try:
            await call.wait_established(timeout=timeout)
        except asyncio.CancelledError:
            # The client gave up on the tool call; a call left ringing would
            # hold a slot, and could be answered with nobody to use it.
            task = asyncio.get_running_loop().create_task(self._hangup(rec))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            raise
        except CallBusy as exc:
            outcome, reason = "busy", str(exc)
        except CallDeclined as exc:
            outcome, reason = "declined", str(exc)
        except CallTimeout:
            outcome, reason = "no_answer", f"not answered within {timeout:g} s"
            await self._hangup(rec)
        except CallFailed as exc:
            outcome, reason = "failed", str(exc)
        self._seen(rec)
        result = {
            "call_id": rec.id,
            "to": uri,
            "connected": outcome == "answered",
            "outcome": outcome,
        }
        if reason:
            result["reason"] = self.scrub(reason)
        return result

    def _allowed_uri(self, to: str) -> str:
        try:
            uri = self.settings.target_uri(to)
        except SettingsError as exc:
            raise PhoneError(str(exc)) from None
        if not self.settings.allows(uri):
            raise PhoneError(
                f"{uri} is not allowed: it matches no pattern in BARESIP_MCP_ALLOW "
                f"({', '.join(self.settings.allow)}). The person running this server can add it "
                "to that comma-separated list and restart the server."
            )
        return uri

    async def answer(self, call_id: str | None = None) -> dict:
        """Answer a ringing call: the one named, or the one ringing longest."""
        self._ready()
        if call_id is None:
            ringing = [
                r
                for r in self._open_calls()
                if r.direction == "inbound" and r.answered is None and not r.answering
            ]
            if not ringing:
                raise PhoneError("No call is ringing. wait_for_event reports incoming calls.")
            rec = ringing[0]
        else:
            rec = self._get(call_id)
            if rec.direction != "inbound" or rec.answered is not None or rec.ended is not None:
                raise PhoneError(f"Call {call_id} is not an incoming call that is ringing.")
            if rec.answering:
                raise PhoneError(f"Call {call_id} is already being answered.")
        rec.answering = True
        try:
            await rec.call.answer()
            await rec.call.wait_established(timeout=10)
        except StaleHandleError:
            raise PhoneError(f"The caller hung up call {rec.id} before it was answered.") from None
        except CallFailed as exc:
            raise PhoneError(f"Could not answer call {rec.id}: {exc}") from None
        finally:
            rec.answering = False
        self._seen(rec)
        return self.status(rec.id)

    async def hangup(self, call_id: str) -> dict:
        """End a call."""
        rec = self._get(call_id)
        if rec.ended is None:
            await self._hangup(rec)
        self._seen(rec)
        return self.status(call_id)

    async def send_dtmf(self, call_id: str, digits: str) -> dict:
        """Send keypad digits."""
        rec = self._connected(call_id)
        digits = digits.strip().upper()
        if not _DIGITS.match(digits):
            raise PhoneError("Digits must be 0-9, *, # or A-D, for example '1234#'.")
        await rec.call.send_dtmf(digits)
        return {"call_id": call_id, "sent": digits}

    async def transfer(self, call_id: str, target: str) -> dict:
        """Hand a connected call over to another destination (a blind transfer)."""
        rec = self._connected(call_id)
        uri = self._allowed_uri(target)
        try:
            await rec.call.transfer(uri)
        except TransferFailed as exc:
            return {
                "call_id": call_id,
                "target": uri,
                "transferred": False,
                "reason": self.scrub(str(exc)),
            }
        return {"call_id": call_id, "target": uri, "transferred": True}

    # -- status ----------------------------------------------------------

    def status(self, call_id: str) -> dict:
        """Everything known about one call."""
        rec = self._get(call_id)
        now = time.monotonic()
        out = {
            "call_id": rec.id,
            "direction": rec.direction,
            "peer": rec.peer,
            "state": rec.state,
            "seconds_since_start": round((rec.ended or now) - rec.started, 1),
        }
        if rec.answered is not None:
            out["connected_seconds"] = round((rec.ended or now) - rec.answered, 1)
        if rec.ended is not None:
            out["ended_because"] = rec.end_cause
            if rec.end_reason and rec.end_cause != "local_hangup":
                out["end_reason"] = self.scrub(rec.end_reason)
        if rec.digits:
            out["digits_received"] = "".join(rec.digits)
        if rec.rx_seconds:
            out["audio_received_seconds"] = round(rec.rx_seconds, 1)
        st = rec.stats
        if st is not None:
            out["quality"] = {
                "packets_sent": st.tx_packets,
                "packets_received": st.rx_packets,
                "packets_lost_by_far_end": st.tx_lost,
                "packets_lost_here": st.rx_lost,
                "jitter_ms_here": round(st.rx_jitter_ms, 1),
                "jitter_ms_far_end": round(st.tx_jitter_ms, 1),
                "round_trip_ms": round(st.rtt_ms, 1),
            }
        return out

    def list_calls(self) -> dict:
        """Every call of this server's life, oldest first."""
        out = {"calls": [self.status(cid) for cid in self._calls]}
        if self._error:
            out["phone_error"] = self._error
        return out

    # -- events ----------------------------------------------------------

    def _emit(self, kind: str, rec: CallRecord, **data) -> None:
        self._event_seq += 1
        event = {
            "event": kind,
            "call_id": rec.id,
            "seconds_since_call_start": round(time.monotonic() - rec.started, 2),
        }
        event.update({k: v for k, v in data.items() if v is not None})
        self._events.append({"seq": self._event_seq, "delivered": False, "body": event})
        del self._events[:-MAX_EVENTS]
        self._changed.set()
        self._changed = asyncio.Event()

    def _seen(self, rec: CallRecord) -> None:
        """Count a call's events so far as returned: a tool's result just covered them."""
        for item in self._events:
            if item["body"]["call_id"] == rec.id:
                item["delivered"] = True

    async def wait_for_event(self, call_id: str | None = None, timeout: float = 30) -> dict:
        """The next event not yet returned, for one call or for any."""
        if call_id is not None:
            self._get(call_id)
        deadline = time.monotonic() + timeout
        while True:
            for item in self._events:
                if not item["delivered"] and (
                    call_id is None or item["body"]["call_id"] == call_id
                ):
                    item["delivered"] = True
                    return item["body"]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                result = {"event": None, "timed_out": True, "waited_s": timeout}
                if call_id is None and self.settings and self.settings.reg_interval > 0:
                    # Lets the assistant tell the person what to dial to reach it.
                    result["callers_dial"] = f"sip:{self.settings.user}@{self.settings.domain}"
                return result
            try:
                await asyncio.wait_for(self._changed.wait(), remaining)
            except TimeoutError:
                pass

    # -- audio -----------------------------------------------------------

    def _stop_reader(self, rec: CallRecord) -> None:
        if rec.reader is not None and not rec.reader.done():
            rec.reader.cancel()

    async def _read_audio(self, rec: CallRecord) -> None:
        """Drain the call's received audio into its rolling buffer."""
        call = rec.call
        while rec.ended is None:
            try:
                info = call.audio.info()
                if info.rx_ready:
                    if info.rx_sample_rate != rec.rx_rate:
                        rec.rx_base, rec.rx = rec.rx_end, array("h")
                        rec.rx_rate = info.rx_sample_rate
                    data = call.audio.read(64000)
                    if data:
                        samples = array("h")
                        samples.frombytes(data[: len(data) - len(data) % 2])
                        mono = audio.to_mono(samples, info.rx_channels)
                        rec.rx.extend(mono)
                        rec.rx_seconds += len(mono) / rec.rx_rate
                        excess = len(rec.rx) - RX_KEEP_S * rec.rx_rate
                        if excess > 0:
                            del rec.rx[:excess]
                            rec.rx_base += excess
            except (AudioNotActive, AudioRestarted):
                pass
            except Exception:
                logger.exception("reading audio of call %s", rec.id)
            await asyncio.sleep(audio.FRAME_S)

    async def _tx_format(self, rec: CallRecord) -> tuple[int, int]:
        """The call's transmit rate and channels, waiting briefly for its audio."""
        for _ in range(250):
            try:
                info = rec.call.audio.info()
                if info.tx_ready and info.tx_sample_rate:
                    return info.tx_sample_rate, info.tx_channels
            except (AudioNotActive, AudioRestarted):
                pass
            if rec.ended is not None:
                break
            await asyncio.sleep(audio.FRAME_S)
        raise PhoneError(f"Call {rec.id} has no audio to play into.")

    async def _send(self, rec: CallRecord, pcm: bytes, rate: int, channels: int) -> None:
        """Write PCM at the call's own pace, then wait for it to go out."""
        call = rec.call
        # Writes stall when the call stops taking audio (held, or media
        # turned off); past the audio's own length plus a margin, give up.
        deadline = time.monotonic() + len(pcm) / (2 * rate * channels) + SEND_MARGIN_S
        while pcm:
            if rec.ended is not None:
                raise PhoneError(f"Call {rec.id} ended while playing ({rec.end_cause}).")
            if time.monotonic() > deadline:
                raise PhoneError(f"Call {rec.id} stopped taking audio; it may be on hold.")
            try:
                pcm = pcm[call.audio.write(pcm) :]
            except (AudioNotActive, AudioRestarted):
                pass  # streams renegotiated; the next write uses the new ones
            await asyncio.sleep(audio.FRAME_S)
        for _ in range(100):
            try:
                if call.audio.info().tx_buffered == 0:
                    break
            except (AudioNotActive, AudioRestarted):
                break
            await asyncio.sleep(audio.FRAME_S)

    async def _analyze(self, rec: CallRecord, start: int) -> dict:
        if not rec.rx_rate:
            return audio.analyze(array("h"), 8000).as_dict()
        found = await asyncio.to_thread(audio.analyze, rec.received_since(start), rec.rx_rate)
        return found.as_dict()

    async def _play(self, rec: CallRecord, make_pcm) -> tuple[dict, int]:
        """Play what ``make_pcm(rate, channels)`` returns; report what came back.

        The PCM is made off the event loop, so the receive readers of every
        call keep draining audio meanwhile.
        """
        if rec.playing:
            raise PhoneError(f"Call {rec.id} is already playing something; wait for it to finish.")
        rec.playing = True
        try:
            rate, channels = await self._tx_format(rec)
            pcm = await asyncio.to_thread(make_pcm, rate, channels)
            start = rec.rx_end
            await self._send(rec, pcm, rate, channels)
            await asyncio.sleep(PLAY_TAIL_S)
            return await self._analyze(rec, start), rate
        finally:
            rec.playing = False

    async def play_tone(
        self, call_id: str, frequency_hz: float = 1004, seconds: float = 2, level_dbfs: float = -13
    ) -> dict:
        """Play a sine wave into a call and report what came back meanwhile."""
        rec = self._connected(call_id)
        if not 0.1 <= seconds <= MAX_PLAY_S:
            raise PhoneError(f"seconds must be between 0.1 and {MAX_PLAY_S}.")
        if not -60 <= level_dbfs <= -3:
            raise PhoneError("level_dbfs must be between -60 and -3.")
        rate, _ = await self._tx_format(rec)
        top = audio.max_tone_hz(rate)
        if not audio.MIN_TONE_HZ <= frequency_hz <= top:
            raise PhoneError(
                f"frequency_hz must be between {audio.MIN_TONE_HZ} and {top} on this call "
                f"(it carries {rate} Hz audio)."
            )
        heard, rate = await self._play(
            rec, lambda r, ch: audio.tone(frequency_hz, seconds, r, ch, level_dbfs)
        )
        return {
            "call_id": call_id,
            "sent": {
                "frequency_hz": frequency_hz,
                "seconds": seconds,
                "level_dbfs": level_dbfs,
                "sample_rate": rate,
            },
            "heard_meanwhile": heard,
        }

    async def play_wav(self, call_id: str, path: str) -> dict:
        """Play a WAV file into a call and report what came back meanwhile."""
        rec = self._connected(call_id)
        file = Path(path).expanduser()
        if not file.is_file():
            raise PhoneError(f"No file at {file}.")
        try:
            seconds = audio.wav_seconds(file)
        except (ValueError, OSError) as exc:
            raise PhoneError(str(exc)) from None
        if seconds > MAX_PLAY_S:
            raise PhoneError(f"{file} lasts {seconds:.0f} s; the longest is {MAX_PLAY_S} s.")

        def make_pcm(rate: int, channels: int) -> bytes:
            samples, file_rate = audio.read_wav(file)
            return audio.to_channels(audio.resample(samples, file_rate, rate), channels).tobytes()

        try:
            heard, _ = await self._play(rec, make_pcm)
        except (ValueError, OSError) as exc:
            raise PhoneError(str(exc)) from None
        return {
            "call_id": call_id,
            "played": str(file),
            "seconds": round(seconds, 2),
            "heard_meanwhile": heard,
        }

    async def record_wav(
        self, call_id: str, seconds: float = 10, stop_after_silence: float | None = None
    ) -> dict:
        """Record what the far end sends from now on, to a WAV file."""
        rec = self._connected(call_id)
        if not 0.5 <= seconds <= MAX_RECORD_S:
            raise PhoneError(f"seconds must be between 0.5 and {MAX_RECORD_S}.")
        if stop_after_silence is not None and not 0.2 <= stop_after_silence <= 30:
            raise PhoneError("stop_after_silence must be between 0.2 and 30 seconds.")
        start = rec.rx_end
        began = time.monotonic()
        checked = start
        heard_sound = False
        last_sound = began
        ended_because = "time"
        while True:
            await asyncio.sleep(0.1)
            now = time.monotonic()
            if rec.ended is not None:
                ended_because = "call_ended"
                break
            if now - began >= seconds:
                break
            if stop_after_silence is not None and rec.rx_rate:
                fresh = rec.received_since(checked)
                checked = rec.rx_end
                if fresh and audio.level_dbfs(fresh) >= audio.SOUND_THRESHOLD_DBFS:
                    heard_sound, last_sound = True, now
                elif heard_sound and now - last_sound >= stop_after_silence:
                    ended_because = "silence"
                    break
        samples = rec.received_since(start)
        rate = rec.rx_rate or 8000
        self._recording_seq += 1
        name = f"{datetime.now():%Y%m%d-%H%M%S}-{rec.id}-{self._recording_seq}.wav"
        path = self._recordings_folder() / name
        try:
            await asyncio.to_thread(audio.write_wav, path, samples, rate)
        except OSError as exc:
            raise PhoneError(f"Could not write the recording to {path}: {exc}") from None
        result = {
            "call_id": call_id,
            "path": str(path),
            "sample_rate": rate,
            "stopped_because": ended_because,
        }
        result.update((await asyncio.to_thread(audio.analyze, samples, rate)).as_dict())
        return result

    def _recordings_folder(self) -> Path:
        """The recordings folder, created private to this user if it is missing.

        A folder in a shared temp directory must be this user's own, and not a
        link, or another user could read the recordings or redirect them.
        """
        folder = self.settings.recordings
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            st = folder.lstat()
        except OSError as exc:
            raise PhoneError(
                f"Could not create the recordings folder {folder}: {exc}. "
                "Set BARESIP_MCP_RECORDINGS to a folder this user can write."
            ) from None
        if self.settings.recordings_shared and (
            stat.S_ISLNK(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077
        ):
            raise PhoneError(
                f"{folder} belongs to another user or is open to them. "
                "Set BARESIP_MCP_RECORDINGS to a folder of your own."
            )
        return folder
