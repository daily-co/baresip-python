#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Calls: dial, answer, reject, hang up — with state advanced only by events.

A :class:`Call` is born one of two ways: from a ``CALL_INCOMING`` stack
event (via :meth:`UserAgent.on_incoming <baresip.ua.UserAgent.on_incoming>`),
or from :meth:`UserAgent.dial <baresip.ua.UserAgent.dial>`. Either way its
:attr:`~Call.state` never changes because a method was called — only
because the stack reported a transition. A method that names a call the
stack has already torn down fails with
:class:`~baresip.errors.StaleHandleError`; racing a hangup against the far
end doing the same is normal telephony, not an error to prevent.
"""

import asyncio
import contextlib
import enum
import errno
import json
import logging
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import ClassVar

from baresip._native import lib
from baresip.audio import AudioWarning, CallAudio
from baresip.config import RTP_TIMEOUT_MAX
from baresip.errors import (
    BaresipError,
    BridgeError,
    CallFailed,
    CallTimeout,
    StaleHandleError,
    TransferFailed,
    UnsupportedFeatureError,
    split_status,
)
from baresip.events import Event, StackEvent
from baresip.runtime import Runtime
from baresip.stats import CallStats
from baresip.video import CallVideo

logger = logging.getLogger("baresip.call")

_ESTABLISH_TIMEOUT = 30.0
# A CALL_MENC event's text is "<menc event>,<stream>,<suite>"; this one
# says the audio stream is now encrypted.
_AUDIO_SECURED = re.compile(rf"{lib.bp_menc_event_secure()},audio\b")

# The reason phrase sent with a rejection when the caller gives none: the
# stack would say "Busy Here" for every code.
_REASON_PHRASES = {
    300: "Multiple Choices",
    301: "Moved Permanently",
    302: "Moved Temporarily",
    305: "Use Proxy",
    380: "Alternative Service",
    400: "Bad Request",
    401: "Unauthorized",
    402: "Payment Required",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    406: "Not Acceptable",
    407: "Proxy Authentication Required",
    408: "Request Timeout",
    410: "Gone",
    413: "Request Entity Too Large",
    414: "Request-URI Too Long",
    415: "Unsupported Media Type",
    416: "Unsupported URI Scheme",
    420: "Bad Extension",
    421: "Extension Required",
    423: "Interval Too Brief",
    480: "Temporarily Unavailable",
    481: "Call/Transaction Does Not Exist",
    482: "Loop Detected",
    483: "Too Many Hops",
    484: "Address Incomplete",
    485: "Ambiguous",
    486: "Busy Here",
    487: "Request Terminated",
    488: "Not Acceptable Here",
    491: "Request Pending",
    493: "Undecipherable",
    500: "Server Internal Error",
    501: "Not Implemented",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Server Time-out",
    505: "Version Not Supported",
    513: "Message Too Large",
    600: "Busy Everywhere",
    603: "Decline",
    604: "Does Not Exist Anywhere",
    606: "Not Acceptable",
}
_REASON_CLASSES = {
    3: "Redirection",
    4: "Request Failure",
    5: "Server Failure",
    6: "Global Failure",
}


def header_lines(headers: dict | None) -> str:
    """Render custom headers as the command lines the native layer takes.

    Each header becomes ``"\\nName: value"``; no headers render as the
    empty string.

    Raises:
        ValueError: a name that is empty or holds a colon, a space or a
            line break; a value that holds a line break.
    """
    lines = ""
    for name, value in (headers or {}).items():
        if not name or any(c in name for c in "\r\n: "):
            raise ValueError(f"invalid header name {name!r}")
        if any(c in str(value) for c in "\r\n"):
            raise ValueError(f"header {name}: value must be single-line")
        lines += f"\n{name}: {value}"
    return lines


# Headers that define a call or its message. A transfer target is not
# allowed to set them on the call placed for it.
_CALL_DEFINING_HEADERS = frozenset(
    {
        "from", "to", "call-id", "cseq", "via", "route", "record-route", "contact",
        "max-forwards", "content-length", "content-type", "content-disposition",
        "content-encoding", "f", "t", "i", "v", "m", "l", "c", "e",
    }
)  # fmt: skip
# Characters a header attached to an address carries unescaped (RFC 3261
# section 19.1.1: unreserved and hnv-unreserved).
_ADDRESS_HEADER_SAFE = "-_.!~*'()[]/?:+$"
# The native layer's limit on the header lines of one command.
_HEADER_LINES_MAX = 2048


def _transfer_target(uri: str, headers: dict | None) -> str:
    """The transfer command's target for ``uri`` with ``headers`` attached.

    A full address is enclosed in angle brackets, which the attached
    headers and any address parameter need to be read as part of it. A
    bare user part is returned as given, for the native layer to
    complete against the account, with the headers to attach on a
    second line.

    Raises:
        ValueError: an invalid or call-defining header, or headers for
            a ``uri`` that is neither a full address nor a bare user part.
    """
    header_lines(headers)
    for name in headers or {}:
        if name.lower() in _CALL_DEFINING_HEADERS:
            raise ValueError(f"header {name} cannot be set by a transfer")
    attached = "&".join(
        f"{urllib.parse.quote(name, safe=_ADDRESS_HEADER_SAFE)}="
        f"{urllib.parse.quote(str(value), safe=_ADDRESS_HEADER_SAFE)}"
        for name, value in (headers or {}).items()
    )
    if uri.startswith("<"):
        address, closing, rest = uri[1:].partition(">")
        if not closing:
            raise ValueError("uri opens an angle bracket and never closes it")
    elif re.match(r"sips?:", uri, re.IGNORECASE):
        address, rest = uri, ""
    elif not attached:
        return uri
    elif any(c in uri for c in "@:;?<>"):
        # Neither a full sip: address nor a plain user part: there is no
        # place in it the headers could be attached to.
        raise ValueError(
            f"headers need a sip: or sips: address, or a bare user part, to attach to; got {uri!r}"
        )
    else:
        return f"{uri}\n{attached}"
    if attached:
        address += ("&" if "?" in address else "?") + attached
    return f"<{address}>{rest}"


def _is_context_header(name: str) -> bool:
    """True for a header a transfer target may set on the call placed for it."""
    lowered = name.lower()
    return lowered == "user-to-user" or lowered.startswith("x-")


def _carried_header_lines(request: "TransferRequest", headers: dict | None) -> str:
    """The header lines for the call placed to execute ``request``.

    The call carries the context attached to the request's target, then
    ``headers``: a name the request also has takes the given value, and
    a value of None leaves that header out.

    The request's headers come from the peer, which the call's own
    trunk does not vouch for. Only what context travels in is taken
    from them, ``User-to-User`` and ``X-`` headers; anything else (an
    identity, a charging or a routing header) is left out with a
    warning, as is a malformed one. ``headers`` are the application's:
    they are validated, and may name any header that does not define
    the call.

    Raises:
        ValueError: an invalid or call-defining header in ``headers``, or
            headers past the native layer's size limit.
    """
    carried: dict[str, tuple[str, object]] = {}
    for name, value in request.headers.items():
        try:
            if not _is_context_header(name):
                raise ValueError("not a context header")
            header_lines({name: value})
        except ValueError:
            logger.warning("transfer request: header %r is not carried to the new call", name)
            continue
        carried[name.lower()] = (name, value)
    for name, value in (headers or {}).items():
        if name.lower() in _CALL_DEFINING_HEADERS:
            raise ValueError(f"header {name} cannot be set on a transferred call")
        if value is None:
            carried.pop(name.lower(), None)
            continue
        header_lines({name: value})
        carried[name.lower()] = (name, value)
    lines = header_lines(dict(carried.values()))
    if len(lines) > _HEADER_LINES_MAX:
        if headers:
            raise ValueError(f"headers exceed {_HEADER_LINES_MAX} bytes")
        logger.warning("transfer request: its headers are too long and are not carried")
        return ""
    return lines


_TRANSFER_TIMEOUT = 60.0
# How long a hold or resume waits for an earlier renegotiation to be
# answered before it is sent.
_REFRESH_WAIT = 5.0
_DTMF_DIGITS = "0123456789ABCD*#"
_DTMF_TONE_MS = 100

# The stack's exact CALL_CLOSED text for a successful transfer (its
# spelling, one r — matched verbatim).
_TRANSFER_SUCCESS = "Call transfered"
# Its text for a call closed by the no-audio timeout, and nothing else.
_TIMEOUT_CLOSE = "rtp stream error"
# A far end's refusal closes the call with "<status> <reason>".
_REFUSAL = re.compile(r"[3-6]\d\d\b")
# Its text for a BYE or a CANCEL from the far end starts with this error.
_REMOTE_END = os.strerror(errno.ECONNRESET)


@dataclass(frozen=True)
class TransferRequest:
    """A peer's request (a REFER) that we call somewhere else.

    Delivered to ``on_transfer_request`` callbacks and readable as
    ``call.transfer_request`` while pending. The stack has already
    202-accepted the REFER by the time this exists — the decision that
    remains is whether to *execute* it: :meth:`Call.accept_transfer`
    dials the target, :meth:`Call.reject_transfer` refuses.

    Parameters:
        target: The parsed target URI.
        raw: The complete Refer-To value as received, on one line: a
            value the sender folded over several lines is unfolded.
        replaces: True when the target embeds a Replaces parameter —
            an attended transfer, pointing at an existing dialog.
        method: The requested method, uppercase. "INVITE" (a call) in
            all but exotic uses.
        headers: The headers attached to the target, by name, unescaped:
            the context the transferor wants the new call to carry
            (``User-to-User``, typically). Replaces is not among them.
    """

    target: str
    raw: str
    replaces: bool
    method: str
    headers: dict = field(default_factory=dict)


def _parse_refer_to(raw: str) -> TransferRequest:
    """Split a raw Refer-To value into its decision-relevant parts.

    The value may be angle-bracketed, carry URI headers (?Replaces=...)
    inside the brackets, and address parameters (;method=...) outside
    them. Execution always uses ``raw`` — this parse only informs.

    A header value may arrive folded over several lines, which means
    the same as a space (RFC 3261 section 7.3.1). It is unfolded: the
    accept command takes the value as one line and reads the lines
    after it as headers.
    """
    raw = re.sub(r"[ \t]*\r?\n[ \t]*|\r", " ", raw).strip()
    value = raw
    if value.startswith("<"):
        addr, _, params = value[1:].partition(">")
    else:
        addr, _, params = value.partition(";")
    target, _, uri_headers = addr.partition("?")
    match = re.search(r"(?:^|;)\s*method=([^;]+)", params, re.IGNORECASE)
    method = match.group(1).strip().upper() if match else "INVITE"
    headers = {}
    for pair in filter(None, uri_headers.split("&")):
        name, _, value = pair.partition("=")
        name = urllib.parse.unquote(name)
        if name.lower() != "replaces":
            headers[name] = urllib.parse.unquote(value)
    return TransferRequest(
        target=target.strip(),
        raw=raw,
        replaces="replaces=" in addr.lower(),
        method=method,
        headers=headers,
    )


@dataclass(frozen=True)
class InfoEvent:
    """One SIP INFO request the far end sent, delivered to ``on_info`` callbacks.

    A PBX or contact-center platform uses INFO to pass an application
    event inside a call. What the body means is between the two sides;
    it arrives exactly as sent.

    Parameters:
        content_type: The request's Content-Type, parameters included;
            empty when it had none.
        body: The request's body, empty when it had none.
    """

    content_type: str
    body: bytes


@dataclass(frozen=True)
class DigitEvent:
    """One DTMF digit the far end sent, delivered to ``on_dtmf`` callbacks.

    Parameters:
        digit: The key: ``0``-``9``, ``A``-``D``, ``*`` or ``#``.
        duration_ms: How long the key was held, measured between the
            digit's start and end reports.
    """

    digit: str
    duration_ms: int


class CloseCause(enum.Enum):
    """Why a call ended, as one of a fixed set of causes.

    The stack reports a call's end as free text
    (:attr:`Call.close_reason`), which differs by cause in ways that are
    easy to misread: a far end's ordinary hang-up reads "Connection reset
    by peer". This names the cause.
    """

    REMOTE_HANGUP = "remote_hangup"
    """The far end ended the call: a BYE, or a CANCEL before the answer."""
    LOCAL_HANGUP = "local_hangup"
    """This side ended it, with :meth:`Call.hangup` or :meth:`Call.reject`."""
    REJECTED = "rejected"
    """The far end refused a call this side placed; the status is in the text."""
    FAILED = "failed"
    """The call ended on an error: a call this side placed never connected
    (and was not refused), or the stack closed a call that neither side
    hung up, as when a request sent inside it gets no answer."""
    TIMEOUT = "timeout"
    """No audio arrived for ``rtp_timeout`` seconds."""
    TRANSFERRED = "transferred"
    """The call was handed over by a transfer that completed."""


class CallState(enum.Enum):
    """Where a call is in its life; advanced only by stack events."""

    INCOMING = "incoming"
    OUTGOING = "outgoing"
    ESTABLISHED = "established"
    CLOSED = "closed"


class Call:
    """One call, either direction.

    Constructed by the library — from the ``CALL_INCOMING`` event or by
    ``dial()`` — never by applications. Methods issue the action; the
    resulting state change arrives as an event, observable via :meth:`on`
    or the :attr:`state` property.
    """

    def __init__(
        self,
        runtime: Runtime,
        *,
        handle: int,
        ua_handle: int,
        state: CallState,
        peer: str | None = None,
        call_id: str | None = None,
        headers: dict | None = None,
        missed: list[StackEvent] | None = None,
    ):
        """Bind to a native call. Library-internal; see the class docstring.

        Args:
            runtime: The running runtime that owns the native call.
            handle: The native handle naming the call.
            ua_handle: The owning user agent's handle.
            state: The state the call is born in.
            peer: The far end's URI, when already known.
            call_id: The SIP Call-ID, when already known.
            headers: Allowlisted INVITE headers, for inbound calls.
            missed: Stack events delivered since the command that created
                the call was sent; the call takes the ones that are its own.
        """
        self._runtime = runtime
        self._handle = handle
        self._ua_handle = ua_handle
        self._state = state
        self._incoming = state is CallState.INCOMING
        self._on_hold = False
        self._remote_on_hold = False
        self._media_encrypted = False
        self._transfer_pending = False
        self._transfer_request: TransferRequest | None = None
        self._transfer_req_listeners: list = []
        self._close_reason: str | None = None
        self._close_cause: CloseCause | None = None
        self._ended_locally = False
        self._bridged_with: Call | None = None
        self._audio: CallAudio | None = None
        self._video: CallVideo | None = None
        self._listeners: list = []
        # on_audio_warning registers a wrapper, not the callback itself;
        # this maps callback -> wrapper so off_audio_warning can find it.
        self._warning_adapters: dict = {}
        self._dtmf_listeners: list = []
        self._dtmf_pressed: tuple[str, float] | None = None
        self._rtcp_adapters: dict = {}
        self._info_adapters: dict = {}
        self._final_stats: CallStats | None = None
        self.peer = peer
        self.call_id = call_id
        self.headers = dict(headers) if headers else {}
        runtime.subscribe(self._on_stack_event)
        # Events delivered before this object existed, oldest first; the
        # handler ignores those of other calls. A call that already ended
        # is closed by the time the caller gets it.
        for event in missed or ():
            self._on_stack_event(event)

    @classmethod
    def _from_incoming(cls, runtime: Runtime, event: StackEvent) -> "Call":
        """The inbound birth: adopt a CALL_INCOMING event's snapshot."""
        return cls(
            runtime,
            handle=event.call,
            ua_handle=event.ua,
            state=CallState.INCOMING,
            peer=event.peer,
            call_id=event.call_id,
            headers=event.headers,
        )

    def __repr__(self) -> str:
        return f"<Call handle={self._handle:#x} state={self._state.value} peer={self.peer!r}>"

    @property
    def handle(self) -> int:
        """The native handle naming this call (matches ``StackEvent.call``)."""
        return self._handle

    @property
    def state(self) -> CallState:
        """Current state, as last reported by the stack."""
        return self._state

    @property
    def is_on_hold(self) -> bool:
        """True while we hold the call (the last :meth:`hold` /
        :meth:`resume` that reached the wire)."""
        return self._on_hold

    @property
    def media_encrypted(self) -> bool:
        """True once the call's audio is encrypted with SRTP.

        Set when the stack reports the audio stream secured, which
        happens as the call is established; False before that and on an
        unencrypted call.
        """
        return self._media_encrypted

    @property
    def remote_on_hold(self) -> bool:
        """True while the far end holds us.

        Advanced by the ``CALL_HOLD`` and ``CALL_RESUME`` stack events.
        The stack detects these from the peer's SDP, with two limits:
        detection is audio-only, and only on an established call.
        """
        return self._remote_on_hold

    @property
    def close_reason(self) -> str | None:
        """The stack's own text for why the call ended; None until it closes.

        Free text, for logs. Branch on :attr:`close_cause`.
        """
        return self._close_reason

    @property
    def close_cause(self) -> CloseCause | None:
        """Why the call ended; None until it closes."""
        return self._close_cause

    def _cause_of_close(self, text: str, was_established: bool) -> CloseCause:
        if text == _TIMEOUT_CLOSE:
            return CloseCause.TIMEOUT
        if text == _TRANSFER_SUCCESS:
            return CloseCause.TRANSFERRED
        if self._ended_locally:
            return CloseCause.LOCAL_HANGUP
        if was_established or self._incoming:
            return CloseCause.REMOTE_HANGUP if text.startswith(_REMOTE_END) else CloseCause.FAILED
        return CloseCause.REJECTED if _REFUSAL.match(text) else CloseCause.FAILED

    @property
    def final_stats(self) -> CallStats | None:
        """The call's closing statistics report; None until it closes.

        Populated from the ``CALL_CLOSED`` event, and also emitted as one
        structured log record under ``baresip.call`` — every field an
        ``extra`` attribute — so fleets get per-call quality without
        writing any code. Live snapshots during the call: :meth:`on_rtcp`.
        """
        return self._final_stats

    def _log_final_stats(self) -> None:
        stats = self._final_stats
        logger.info(
            "call finished: %ds, MOS estimate %.2f",
            stats.duration_s,
            stats.mos_estimate,
            extra={
                "call": self._handle,
                "sip_call_id": self.call_id,
                "peer": self.peer,
                "close_cause": self._close_cause.value if self._close_cause else None,
                "close_reason": self._close_reason,
                "mos_estimate": stats.mos_estimate,
                **{f: getattr(stats, f) for f in stats.__dataclass_fields__},
            },
        )

    @property
    def audio(self) -> CallAudio:
        """This call's PCM streams; see :mod:`baresip.audio`.

        Always available as an object — its operations raise
        :class:`~baresip.errors.AudioNotActive` until the call's media
        is actually up.
        """
        if self._audio is None:
            self._audio = CallAudio(self._handle)
        return self._audio

    @property
    def video(self) -> CallVideo:
        """This call's video frames; see :mod:`baresip.video`.

        Always available as an object — its operations raise
        :class:`~baresip.errors.VideoNotActive` unless the call was made
        or answered with ``video=True`` and its media is up.
        """
        if self._video is None:
            self._video = CallVideo(self._handle, self._runtime)
        return self._video

    def _on_stack_event(self, event: StackEvent) -> None:
        # The library's own listener: keeps state truthful and fans out to
        # this call's listeners. Runs for every stack event; filters here.
        if event.call != self._handle:
            return
        if self.call_id is None and event.call_id:
            self.call_id = event.call_id
        if self.peer is None and event.peer:
            self.peer = event.peer
        if event.event is Event.CALL_ESTABLISHED:
            self._state = CallState.ESTABLISHED
        elif event.event is Event.CALL_MENC and _AUDIO_SECURED.match(event.text or ""):
            self._media_encrypted = True
        elif event.event is Event.CALL_HOLD:
            self._remote_on_hold = True
        elif event.event is Event.CALL_RESUME:
            self._remote_on_hold = False
        elif event.event is Event.CALL_TRANSFER and event.text:
            self._transfer_request = _parse_refer_to(event.text)
            for callback in list(self._transfer_req_listeners):
                try:
                    callback(self._transfer_request)
                except Exception:
                    logger.exception("transfer-request listener raised; continuing")
        elif event.event is Event.CALL_TRANSFER_FAILED:
            # The core gave up on the pending request (the implicit
            # subscription timed out, or an execution failed) — there
            # is nothing left to accept.
            self._transfer_request = None
        elif event.event is Event.CALL_CLOSED:
            self._close_cause = self._cause_of_close(
                event.text or "", self._state is CallState.ESTABLISHED
            )
            self._state = CallState.CLOSED
            self._close_reason = event.text
            # A bridge ends with either of its calls.
            if self._bridged_with is not None:
                self._bridged_with._bridged_with = None
                self._bridged_with = None
            if event.stats:
                self._final_stats = CallStats._from_payload(event.stats)
                self._log_final_stats()
            self._runtime.unsubscribe(self._on_stack_event)
        elif event.event is Event.CALL_DTMF_START and event.text:
            # The start report carries the digit; the end report does
            # not — pair them here so listeners get one typed event.
            self._dtmf_pressed = (event.text, time.monotonic())
        elif event.event is Event.CALL_DTMF_END:
            pressed, self._dtmf_pressed = self._dtmf_pressed, None
            if pressed is not None:
                digit, t0 = pressed
                digit_event = DigitEvent(digit, int((time.monotonic() - t0) * 1000))
                for callback in list(self._dtmf_listeners):
                    try:
                        callback(digit_event)
                    except Exception:
                        logger.exception("dtmf listener raised; continuing")
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                logger.exception("call listener raised; continuing")

    async def wait_established(self, timeout: float = _ESTABLISH_TIMEOUT) -> None:
        """Wait until the call is answered and media is set up.

        Args:
            timeout: Seconds to wait. On expiry the pending call is hung
                up (best effort) before raising.

        Raises:
            CallBusy: the far end answered 486.
            CallDeclined: the far end answered 603.
            CallTimeout: not established within ``timeout``.
            CallFailed: any other terminal answer or transport failure.
        """
        if self._state is CallState.ESTABLISHED:
            return
        if self._state is CallState.CLOSED:
            raise CallFailed.from_close_reason(self._close_reason or "")

        future = asyncio.get_running_loop().create_future()

        def listener(event: StackEvent) -> None:
            if future.done():
                return
            if event.event is Event.CALL_ESTABLISHED:
                future.set_result(None)
            elif event.event is Event.CALL_CLOSED:
                future.set_exception(CallFailed.from_close_reason(event.text or ""))

        self.on(listener)
        try:
            await asyncio.wait_for(future, timeout)
        except TimeoutError:
            try:
                await self.hangup()
            except BaresipError as exc:
                logger.debug("hangup after timeout: %s", exc)  # gone already
            raise CallTimeout(f"call not established within {timeout:g} s") from None
        except CallFailed as exc:
            # Ordinary telephony outcomes, deliberately not ERROR-level.
            logger.info("outbound call failed: %s", exc, extra={"call": self._handle})
            raise
        finally:
            self.off(listener)

    async def answer(self, *, video: bool = False, headers: dict | None = None) -> None:
        """Accept the call with 200 OK.

        Establishment is confirmed by the ``CALL_ESTABLISHED`` event, not
        by this method returning.

        Args:
            video: Accept with video (VP8); frames flow via :attr:`video`.
            headers: Reserved for response headers.

        Raises:
            UnsupportedFeatureError: ``headers`` was passed; sending custom
                response headers is not supported yet.
            StaleHandleError: the call is already gone.
            BaresipError: the stack refused to answer.
        """
        if headers is not None:
            raise UnsupportedFeatureError("custom response headers are not supported yet")
        ev, payload = await self._runtime.cmd(
            lib.BP_CMD_CALL_ANSWER, args=f"{self._handle} {int(video)}"
        )
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if payload is not None:
            errno = json.loads(payload).get("errno", 0)
            raise BaresipError(f"answer failed: {os.strerror(errno)}")

    async def reject(
        self, status: int = 486, reason: str | None = None, headers: dict | None = None
    ) -> None:
        """Refuse an incoming call that has not been answered.

        The status tells the far end what to do next, and switches and
        contact-center platforms act on it: 486 (the default) says this
        endpoint is busy, 480 that it is unavailable for now, 503 that
        the call should be tried elsewhere, 603 that it is declined.

        A proxy on the way may change what arrives: one that follows
        RFC 3261 does not pass a 503 on, and the caller sees a 500.

        On a call that is no longer incoming and unanswered this ends
        the call instead, as :meth:`hangup` does; the status then goes
        unused.

        Args:
            status: The SIP status to answer with, 300 to 699. A 3xx
                redirects the caller, and is only complete with a
                ``Contact`` header naming where to go.
            reason: The phrase sent after the status. None sends the
                standard phrase for it. A single line.
            headers: Extra headers for the response, name to value.

        Raises:
            ValueError: a status outside 300-699, a reason or a header
                value with a line break, an invalid header name, or
                headers longer than the native layer carries.
            StaleHandleError: the call is already gone.
        """
        if not 300 <= status <= 699:
            raise ValueError(f"status must be a 3xx-6xx SIP code, got {status}")
        if reason is None:
            reason = _REASON_PHRASES.get(status) or _REASON_CLASSES[status // 100]
        elif not reason or any(c in reason for c in "\r\n"):
            raise ValueError("reason must be a single, non-empty line")
        await self._end(lib.BP_CMD_CALL_REJECT, f" {status}\n{reason}", headers)

    async def hangup(self, headers: dict | None = None) -> None:
        """Hang up the call.

        Valid in any state; on a not-yet-answered call it declines.

        Args:
            headers: Extra headers for the message that ends the call,
                name to value: the BYE of an answered call, or the
                rejection of an incoming one not yet answered. An
                outgoing call that nobody has answered is cancelled, and
                a cancellation carries none. Once set they also go on
                this side's answer to the far end's own BYE, should that
                arrive first.

        Raises:
            ValueError: an invalid header name, a header value with a
                line break, or headers longer than the native layer
                carries.
            StaleHandleError: the call is already gone.
        """
        await self._end(lib.BP_CMD_CALL_HANGUP, "\n" if headers else "", headers)

    async def set_hangup_headers(self, headers: dict | None) -> None:
        """Set, ahead of time, the headers for whatever ends the call.

        A call can end without :meth:`hangup` being called: the far end
        hangs up first, or the no-audio timeout closes the call. Headers
        set here go on this side's answer to the far end's BYE, on the BYE
        sent for a timeout (which also carries
        ``Reason: SIP;cause=408;text="RTP timeout"``), and on a later
        :meth:`hangup` that names no headers of its own.

        Args:
            headers: Name to value; None or empty clears them.

        Raises:
            ValueError: an invalid header name, a header value with a
                line break, or headers longer than the native layer
                carries.
            StaleHandleError: the call is already gone.
        """
        ev, payload = await self._runtime.cmd(
            lib.BP_CMD_CALL_SET_CLOSE_HEADERS, args=f"{self._handle}{header_lines(headers)}"
        )
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if payload is not None and json.loads(payload).get("error") == "headers_too_long":
            raise ValueError(f"headers must fit in {lib.BP_CLOSE_HEADERS_MAX} bytes")

    async def _end(self, cmd_id: int, how: str = "", headers: dict | None = None) -> None:
        args = f"{self._handle}{how}{header_lines(headers)}"
        # Set before the command runs: the call can close before it returns.
        self._ended_locally = True
        ev, payload = await self._runtime.cmd(cmd_id, args=args)
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if payload is not None and json.loads(payload).get("error") == "headers_too_long":
            self._ended_locally = False  # refused: the call lives on
            raise ValueError(f"headers must fit in {lib.BP_CLOSE_HEADERS_MAX} bytes")

    async def bridge(self, other: "Call") -> None:
        """Bridge this call's audio with another call's.

        Each far end then hears the other, whatever codecs, sample rates
        and encryption the two calls use; the audio is carried inside the
        native layer. The application neither hears nor sends on either
        call meanwhile: :meth:`CallAudio.read <baresip.audio.CallAudio.read>`
        returns nothing, :meth:`CallAudio.write
        <baresip.audio.CallAudio.write>` raises
        :class:`~baresip.errors.AudioBridged`, and audio already written
        and not yet sent is discarded. DTMF digits are not audio and are
        not carried: forward them with :meth:`on_dtmf` and
        :meth:`send_dtmf`.

        The two far ends keep their own clocks, which never agree
        exactly. When one delivers audio a little faster than the other
        call sends it, the bridge drops a frame now and then; when it is
        slower, the bridge sends a frame of silence. Each slip is one
        frame, 20 ms as a rule, and with ordinary equipment they are
        minutes apart. :class:`~baresip.audio.AudioStats` counts them
        (``bridge_dropped_frames``, ``bridge_gap_frames``), and
        :meth:`on_audio_warning` reports a bridge in which three frames or
        more slipped within a minute, at most once a minute.

        The bridge survives a hold or a renegotiation on either call; a
        held call's far end hears silence. It ends with :meth:`unbridge`,
        or by itself when either call closes; the other call stays up, and
        its audio is the application's again.

        Args:
            other: The call to bridge with. Both calls must be established.

        Raises:
            ValueError: ``other`` is this call.
            BridgeError: a call is not established or its audio has not
                started, either call is bridged already, or the two calls'
                sample rates are not a whole multiple of each other (44.1
                kHz with 8, 16 or 48 kHz).
            StaleHandleError: a call is already gone.
        """
        if other is self:
            raise ValueError("a call cannot be bridged with itself")
        ev, payload = await self._runtime.cmd(
            lib.BP_CMD_CALL_BRIDGE, args=f"{self._handle} {other._handle}"
        )
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        error = json.loads(payload).get("error") if payload is not None else None
        if error:
            raise BridgeError(
                {
                    "not_established": "both calls must be established to be bridged",
                    "no_audio": "a call's audio has not started",
                    "already_bridged": "a call is already bridged",
                    "no_conversion": (
                        "the two calls' sample rates cannot be converted: "
                        "one must be a whole multiple of the other"
                    ),
                    "same_call": "a call cannot be bridged with itself",
                }.get(error, error)
            )
        self._bridged_with = other
        other._bridged_with = self

    async def unbridge(self) -> None:
        """End the bridge this call is in; nothing happens when it is in none.

        Both calls stay up, and their audio is the application's again.

        Raises:
            StaleHandleError: the call is already gone.
        """
        ev, _ = await self._runtime.cmd(lib.BP_CMD_CALL_BRIDGE, args=f"{self._handle} 0")
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if self._bridged_with is not None:
            self._bridged_with._bridged_with = None
            self._bridged_with = None

    @property
    def bridged_with(self) -> "Call | None":
        """The call this one is bridged with (:meth:`bridge`), or None."""
        return self._bridged_with

    async def set_rtp_timeout(self, seconds: int) -> None:
        """Give this call its own no-audio timeout.

        The call is closed, with close reason ``"rtp stream error"``, when
        its audio stream receives neither RTP nor RTCP for this long. It
        replaces :attr:`Config.rtp_timeout <baresip.config.Config.rtp_timeout>`
        for this call only, and takes effect at once on an established
        call, restarting the clock; on a call still being set up it
        applies from the moment the call is established.

        Args:
            seconds: The timeout; 0 turns detection off for this call.

        Raises:
            ValueError: ``seconds`` is negative, not an integer, or too
                large for the stack's millisecond timer.
            StaleHandleError: the call is already gone.
        """
        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, int)
            or not 0 <= seconds <= RTP_TIMEOUT_MAX
        ):
            raise ValueError(f"seconds must be an int from 0 to {RTP_TIMEOUT_MAX}, got {seconds!r}")
        ev, _ = await self._runtime.cmd(
            lib.BP_CMD_CALL_SET_RTP_TIMEOUT, args=f"{self._handle} {seconds}"
        )
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")

    async def hold(self) -> None:
        """Put the call on hold: a re-INVITE tells the far end, and media
        pauses until :meth:`resume`.

        Returns once the re-INVITE is on the wire; the peer's answer
        arrives as events. Already-held calls return immediately. The far
        end holding *us* is :attr:`remote_on_hold`, not this.

        A renegotiation still being answered, such as a resume sent just
        before, is waited out for a few seconds.

        Raises:
            StaleHandleError: the call is already gone.
            BaresipError: the call is not established, another session
                refresh stayed in flight, or the stack refused.
        """
        await self._set_hold(True)

    async def resume(self) -> None:
        """Take the call off hold (the counterpart of :meth:`hold`).

        A call that is not held returns immediately. The hold before it
        may still be on its way to being answered; it is waited out for a
        few seconds.

        Raises:
            StaleHandleError: the call is already gone.
            BaresipError: the call is not established, another session
                refresh stayed in flight, or the stack refused.
        """
        await self._set_hold(False)

    # sdp_dir values, as BP_CMD_CALL_SET_VIDEO_DIR expects them.
    _VIDEO_DIRECTIONS: ClassVar[dict[str, int]] = {
        "inactive": 0,
        "recvonly": 1,
        "sendonly": 2,
        "sendrecv": 3,
    }

    async def set_video_direction(self, direction: str) -> None:
        """Change the call's video direction with a re-INVITE.

        Brings video up mid-call (``"sendrecv"``) or takes it down again
        (``"inactive"``) on a call whose video stream was negotiated at
        setup — dialed with ``video=``, or answered to a video offer. A
        call dialed with ``video=False`` has no video stream and cannot
        add one. Media starts and stops through ``call.video`` as usual:
        the streams are replaced, so a bound
        :class:`~baresip.video.CallVideo` surfaces
        :class:`~baresip.errors.VideoRestarted` once and rebinds.

        Args:
            direction: ``"sendrecv"``, ``"sendonly"``, ``"recvonly"`` or
                ``"inactive"``.

        Raises:
            ValueError: not a direction.
            StaleHandleError: the call is already gone.
            BaresipError: the call carries no video stream, is not
                established, or the stack refused (e.g. another session
                refresh is in flight — retry shortly).
        """
        if direction not in self._VIDEO_DIRECTIONS:
            raise ValueError(
                f"direction must be one of {sorted(self._VIDEO_DIRECTIONS)}, got {direction!r}"
            )
        if self._state is not CallState.ESTABLISHED:
            raise BaresipError("set_video_direction requires an established call")

        # As with hold, the stack silently skips the re-INVITE (and still
        # returns 0) while another session refresh is in flight; the one
        # observable is the CALL_LOCAL_SDP "offer" event. Unlike hold,
        # nothing is rolled back on a miss — the staged direction is the
        # desired state, and a retry converges on it.
        saw_offer = False

        def listener(event: StackEvent) -> None:
            nonlocal saw_offer
            if (
                event.call == self._handle
                and event.event is Event.CALL_LOCAL_SDP
                and event.text == "offer"
            ):
                saw_offer = True

        self._runtime.subscribe(listener)
        try:
            ev, payload = await self._runtime.cmd(
                lib.BP_CMD_CALL_SET_VIDEO_DIR,
                args=f"{self._handle} {self._VIDEO_DIRECTIONS[direction]}",
            )
        finally:
            self._runtime.unsubscribe(listener)
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if payload is not None:
            data = json.loads(payload)
            if data.get("error") == "no_video":
                raise BaresipError(
                    "the call carries no video stream — dial with video= to negotiate one"
                )
            raise BaresipError(f"set_video_direction failed: {os.strerror(data.get('errno', 0))}")
        if not saw_offer:
            raise BaresipError(
                "video direction staged but not sent: a session refresh is "
                "already in flight; retry shortly"
            )

    async def add_video(self) -> None:
        """Bring video up mid-call; ``set_video_direction("sendrecv")``."""
        await self.set_video_direction("sendrecv")

    async def remove_video(self) -> None:
        """Take video down mid-call; ``set_video_direction("inactive")``."""
        await self.set_video_direction("inactive")

    async def _set_hold(self, hold: bool) -> None:
        verb = "hold" if hold else "resume"
        if self._on_hold == hold:
            return
        # The stack sends one renegotiation at a time, and hold() and
        # resume() return when theirs is sent, so the one before can
        # still be awaiting its answer. That passes in a round trip.
        deadline = asyncio.get_running_loop().time() + _REFRESH_WAIT
        while not await self._send_hold(hold, verb):
            if asyncio.get_running_loop().time() >= deadline:
                raise BaresipError(
                    f"{verb} not sent: a session refresh stayed in flight for {_REFRESH_WAIT:g} s"
                )
            await asyncio.sleep(0.05)
        self._on_hold = hold

    async def _send_hold(self, hold: bool, verb: str) -> bool:
        """Send the hold or resume re-INVITE; False when another is in flight."""
        if self._state is not CallState.ESTABLISHED:
            raise BaresipError(f"{verb} requires an established call")

        # The stack flips its hold state and returns 0 even when it could
        # not send the re-INVITE (another INVITE/ACK still in flight) —
        # and then a retry would be a no-op against the already-flipped
        # flag. The re-INVITE's one observable is the CALL_LOCAL_SDP
        # "offer" event, emitted before the command completes; when it is
        # missing, flip the state back, so the next attempt starts clean.
        saw_offer = False

        def listener(event: StackEvent) -> None:
            nonlocal saw_offer
            if (
                event.call == self._handle
                and event.event is Event.CALL_LOCAL_SDP
                and event.text == "offer"
            ):
                saw_offer = True

        self._runtime.subscribe(listener)
        try:
            ev, payload = await self._runtime.cmd(
                lib.BP_CMD_CALL_HOLD, args=f"{self._handle} {int(hold)}"
            )
        finally:
            self._runtime.unsubscribe(listener)
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if payload is not None:
            data = json.loads(payload)
            if data.get("error") == "busy":
                return False
            raise BaresipError(f"{verb} failed: {os.strerror(data.get('errno', 0))}")
        if not saw_offer:
            await self._runtime.cmd(lib.BP_CMD_CALL_HOLD, args=f"{self._handle} {int(not hold)}")
        return saw_offer

    async def transfer(
        self, uri: str, *, headers: dict | None = None, timeout: float = _TRANSFER_TIMEOUT
    ) -> None:
        """Blind-transfer the call (REFER) and await the outcome.

        Asks the far end to call ``uri`` instead of talking to us. On
        success **this call ends**: the stack closes it once the far end
        reports its new call answered, and this method returns with the
        call CLOSED. On failure the call survives, still established,
        and the reported outcome raises.

        The call is not put on hold first — hold before transferring
        when the far end should not keep hearing media. One transfer at
        a time: the stack tracks a single REFER subscription per call.

        Args:
            uri: The SIP URI the far end should call. A bare user part
                is completed against the account's domain by the stack.
            headers: Context for the party the far end calls, such as
                ``{"User-to-User": "56a3...;encoding=hex"}``. The headers
                are attached to ``uri``, escaped, for the far end to set
                on the call it places; whether it does is the far end's
                choice.
                The receiving application reads them from the call's
                headers when its ``Config.expose_headers`` lists them.
            timeout: Seconds to wait for the far end's reported outcome
                (a peer may accept the REFER and never report).

        Raises:
            ValueError: a URI that cannot travel in a request, a header
                with an invalid name or value, or one that defines the
                call itself (From, To, Call-ID, Via, Route, Contact and
                the like).
            TransferFailed: the far end refused or reported a failing
                outcome, the call closed without one, or no outcome
                arrived within ``timeout``.
            StaleHandleError: the call is already gone.
            BaresipError: the call is not established, a transfer is
                already in progress, or the stack refused to send.
        """
        if not uri or any(c in uri for c in " \r\n"):
            raise ValueError("uri must be non-empty, single-line, and without spaces")
        target = _transfer_target(uri, headers)
        if self._state is not CallState.ESTABLISHED:
            raise BaresipError("transfer requires an established call")
        if self._transfer_pending:
            raise BaresipError("a transfer is already in progress on this call")
        await self._execute_transfer(
            f"{self._handle} {target}", cmd=lib.BP_CMD_CALL_TRANSFER, timeout=timeout
        )

    async def attended_transfer(
        self, consult_call: "Call", *, timeout: float = _TRANSFER_TIMEOUT
    ) -> None:
        """Attended transfer: hand this call's peer over to ``consult_call``'s.

        The classic consult-then-connect: talk to the original party
        (this call), separately call the consultation target
        (``consult_call``), then splice the two together. Both legs are
        put on hold first (the convention peers expect; already-held
        legs stay as they are), then the REFER with a Replaces header
        goes out on this call, whether or not the peer advertises
        ``Supported: replaces``. On success **both of our legs end**:
        this call closes with the transfer outcome, and the consultation
        call is hung up if the far end has not already replaced it (a
        target that ignores Replaces answers the transferee as a new
        call and leaves it up). On failure both calls survive, on hold.

        Args:
            consult_call: The established consultation call whose peer
                takes over this call's peer.
            timeout: Seconds to wait for the reported outcome.

        Raises:
            ValueError: ``consult_call`` is this very call.
            TransferFailed: the peer refused, reported a failing
                outcome (such as a target that cannot process Replaces),
                or none arrived in time.
            StaleHandleError: either call is already gone.
            BaresipError: a call is not established, a transfer is
                already in progress, or the stack refused to send.
        """
        if consult_call is self:
            raise ValueError("cannot transfer a call to itself")
        if (
            self._state is not CallState.ESTABLISHED
            or consult_call.state is not CallState.ESTABLISHED
        ):
            raise BaresipError("attended transfer requires both calls established")
        if self._transfer_pending:
            raise BaresipError("a transfer is already in progress on this call")
        await self.hold()
        await consult_call.hold()
        await self._execute_transfer(
            f"{self._handle} {consult_call.handle}",
            cmd=lib.BP_CMD_CALL_REPLACE_TRANSFER,
            timeout=timeout,
        )
        # A BYE for a dialog the target already replaced is harmless.
        if consult_call.state is not CallState.CLOSED:
            with contextlib.suppress(StaleHandleError):
                await consult_call.hangup()

    @property
    def transfer_request(self) -> TransferRequest | None:
        """The pending request that we transfer this call; None if none.

        Set when the peer's REFER arrives (the ``CALL_TRANSFER`` event),
        cleared by :meth:`accept_transfer` / :meth:`reject_transfer` or
        when the stack gives up on it (``CALL_TRANSFER_FAILED`` — the
        implicit subscription times out after about a minute if nothing
        acts).
        """
        return self._transfer_request

    def on_transfer_request(self, callback) -> None:
        """Deliver this call's transfer requests to ``callback``.

        Args:
            callback: Called with a :class:`TransferRequest`. Same
                delivery contract as :meth:`on`.
        """
        if callback not in self._transfer_req_listeners:
            self._transfer_req_listeners.append(callback)

    def off_transfer_request(self, callback) -> None:
        """Stop delivering transfer requests to ``callback``. Unknown
        callbacks are ignored."""
        if callback in self._transfer_req_listeners:
            self._transfer_req_listeners.remove(callback)

    async def accept_transfer(self, *, headers: dict | None = None) -> "Call":
        """Execute the pending transfer request: dial its target.

        The new call carries the context the transferor attached to the
        target, so that it reaches the party being called: the
        ``User-to-User`` and ``X-`` headers of
        :attr:`TransferRequest.headers`. The target comes from the far
        end, so its other headers are not carried; pass in ``headers``
        any the new call should have.

        Returns the new outbound call immediately (await its
        :meth:`wait_established` for the outcome). The stack ties this
        call's fate to the new one: when the new call establishes, the
        transferor is notified of success and **this call closes**; if
        the new call fails, the transferor is notified of the failure
        and this call continues.

        Args:
            headers: Headers to set on the new call in addition to the
                request's own. A name the request also has takes the
                value given here; a value of None leaves that header out.

        Raises:
            ValueError: ``headers`` holds an invalid or call-defining
                header.
            BaresipError: no request is pending, or dialing failed (the
                transferor is then told with a 500 sipfrag).
            StaleHandleError: the call is already gone.
        """
        request = self._transfer_request
        if request is None:
            raise BaresipError("no transfer request is pending on this call")
        lines = _carried_header_lines(request, headers)
        # As in UserAgent.dial(): the new call may end before it is built here.
        with self._runtime._events_meanwhile() as missed:
            ev, payload = await self._runtime.cmd(
                lib.BP_CMD_CALL_TRANSFER_ACCEPT, args=f"{self._handle} {request.raw}{lines}"
            )
            if ev == lib.BP_EV_STALE_HANDLE:
                raise StaleHandleError("call no longer exists")
            data = json.loads(payload)
            if "error" in data:
                errno = data.get("errno")
                detail = os.strerror(errno) if errno else data["error"]
                raise BaresipError(f"transfer accept failed: {detail}")
            self._transfer_request = None
            return Call(
                self._runtime,
                handle=data["handle"],
                ua_handle=self._ua_handle,
                state=CallState.OUTGOING,
                peer=request.target,
                missed=missed,
            )

    async def reject_transfer(self, status: int = 603) -> None:
        """Refuse the pending transfer request; the call continues.

        The REFER itself was 202-accepted by the stack before the
        request was even reported, so the refusal travels as the
        implicit subscription's final failing NOTIFY.

        Args:
            status: The SIP status the transferor is told (3xx-6xx).

        Raises:
            ValueError: a status outside 300-699.
            BaresipError: no request is pending, or the stack refused.
            StaleHandleError: the call is already gone.
        """
        if not 300 <= status <= 699:
            raise ValueError(f"status must be a 3xx-6xx SIP code, got {status}")
        if self._transfer_request is None:
            raise BaresipError("no transfer request is pending on this call")
        ev, payload = await self._runtime.cmd(
            lib.BP_CMD_CALL_TRANSFER_REJECT, args=f"{self._handle} {status}"
        )
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if payload is not None:
            errno = json.loads(payload).get("errno", 0)
            raise BaresipError(f"transfer reject failed: {os.strerror(errno)}")
        self._transfer_request = None

    async def _execute_transfer(self, args: str, *, cmd: int, timeout: float) -> None:
        # Shared by blind and attended transfer: send the REFER command,
        # then await the terminal outcome the stack reports as events.
        outcome = asyncio.get_running_loop().create_future()

        def listener(event: StackEvent) -> None:
            if event.call != self._handle or outcome.done():
                return
            if event.event is Event.CALL_TRANSFER_FAILED:
                status, reason = split_status(event.text or "")
                outcome.set_exception(
                    TransferFailed(
                        f"transfer failed: {event.text or 'no reason given'}",
                        status=status,
                        reason=reason,
                    )
                )
            elif event.event is Event.CALL_CLOSED:
                if event.text == _TRANSFER_SUCCESS:
                    outcome.set_result(None)
                else:
                    outcome.set_exception(
                        TransferFailed(
                            "call closed before the transfer completed: "
                            f"{event.text or 'no reason given'}"
                        )
                    )

        self._transfer_pending = True
        self._runtime.subscribe(listener)
        try:
            ev, payload = await self._runtime.cmd(cmd, args=args)
            if ev == lib.BP_EV_STALE_HANDLE:
                raise StaleHandleError("call no longer exists")
            if payload is not None:
                data = json.loads(payload)
                errno = data.get("errno", 0)
                raise BaresipError(f"transfer failed to send: {os.strerror(errno)}")
            try:
                await asyncio.wait_for(outcome, timeout)
            except TimeoutError:
                raise TransferFailed(f"no transfer outcome within {timeout:g} s") from None
        finally:
            self._runtime.unsubscribe(listener)
            self._transfer_pending = False

    async def send_dtmf(self, digits: str, interdigit_ms: int = 120) -> None:
        """Send DTMF digits to the far end.

        Each digit is pressed for about 100 ms and released, with
        ``interdigit_ms`` of silence before the next. How the digits
        travel — RTP telephone-events or SIP INFO — follows the
        account's :attr:`~baresip.config.Account.dtmf_mode`; this method
        returns once the last digit has been issued to the stack.

        Interop note: digits sent in the first moments after a call is
        answered can be swallowed by switches still wiring the call
        (SIP-INFO digits especially, since they traverse the switch's
        signaling path). IVR navigation is more reliable after a brief
        settle, or after the far end has started prompting.

        Args:
            digits: One or more of ``0-9 A-D * #`` (lowercase accepted).
            interdigit_ms: Milliseconds of spacing between digits.

        Raises:
            ValueError: a character is not a DTMF digit, or the spacing
                is negative.
            StaleHandleError: the call is already gone.
            BaresipError: the stack refused a digit.
        """
        digits = digits.upper()
        for digit in digits:
            if digit not in _DTMF_DIGITS:
                raise ValueError(f"{digit!r} is not a DTMF digit")
        if interdigit_ms < 0:
            raise ValueError(f"interdigit_ms must be >= 0, got {interdigit_ms}")
        for i, digit in enumerate(digits):
            await self._send_digit(digit)
            await asyncio.sleep(_DTMF_TONE_MS / 1000)
            await self._send_digit("R")  # ends the event on the wire
            if i < len(digits) - 1:
                await asyncio.sleep(interdigit_ms / 1000)

    async def _send_digit(self, key: str) -> None:
        ev, payload = await self._runtime.cmd(
            lib.BP_CMD_CALL_SEND_DIGIT, args=f"{self._handle} {key}"
        )
        if ev == lib.BP_EV_STALE_HANDLE:
            raise StaleHandleError("call no longer exists")
        if payload is not None:
            errno = json.loads(payload).get("errno", 0)
            raise BaresipError(f"sending DTMF failed: {os.strerror(errno)}")

    def on(self, listener) -> None:
        """Deliver this call's stack events (RINGING, PROGRESS, ESTABLISHED,
        RTPESTAB, DTMF, CLOSED, ...) to ``listener``. Same delivery
        contract as :meth:`Runtime.subscribe`."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def off(self, listener) -> None:
        """Stop delivering events to ``listener``. Unknown listeners are ignored."""
        if listener in self._listeners:
            self._listeners.remove(listener)

    def on_audio_warning(self, callback) -> None:
        """Deliver this call's audio health warnings to ``callback``.

        The stack samples the call's audio once per second and reports
        damage done by the application's pacing, at most one warning per
        direction per second: transmit audio ran dry mid-stream (the
        application is not feeding fast enough — being silent on purpose
        never warns), or received audio was lost after the application
        had started reading (never reading at all is equally deliberate,
        and warns no more than never writing does). A bridged call
        (:meth:`bridge`) warns at most once a minute, when three frames or
        more of its audio slipped against the other call's in that minute. The counters behind the warnings are
        available any time from ``call.audio.stats()``.

        Args:
            callback: Called with an :class:`~baresip.audio.AudioWarning`.
                Same delivery contract as :meth:`on`.
        """

        def adapter(event: StackEvent) -> None:
            if event.event is Event.AUDIO_WARNING and event.text:
                direction = {"transmit": "tx", "bridge": "bridge"}.get(
                    event.text.partition(":")[0], "rx"
                )
                callback(AudioWarning(direction=direction, message=event.text))

        self._warning_adapters[callback] = adapter
        self.on(adapter)

    def off_audio_warning(self, callback) -> None:
        """Stop delivering audio warnings to ``callback``. Unknown callbacks
        are ignored."""
        adapter = self._warning_adapters.pop(callback, None)
        if adapter is not None:
            self.off(adapter)

    def on_rtcp(self, callback) -> None:
        """Deliver live media-quality snapshots for this call to ``callback``.

        One fires per RTCP report the far end sends — typically every few
        seconds — so a fleet can watch per-call quality without polling.
        The same fields arrive one last time via :attr:`final_stats`.

        Args:
            callback: Called with a :class:`~baresip.stats.CallStats`.
                Same delivery contract as :meth:`on`.
        """

        def adapter(event: StackEvent) -> None:
            if event.event is Event.CALL_RTCP and event.stats:
                callback(CallStats._from_payload(event.stats))

        self._rtcp_adapters[callback] = adapter
        self.on(adapter)

    def off_rtcp(self, callback) -> None:
        """Stop delivering RTCP snapshots to ``callback``. Unknown callbacks
        are ignored."""
        adapter = self._rtcp_adapters.pop(callback, None)
        if adapter is not None:
            self.off(adapter)

    def on_info(self, callback) -> None:
        """Deliver the far end's SIP INFO requests to ``callback``.

        Every INFO on the call is answered 200 OK, whether or not anything
        listens here. DTMF sent as INFO is not reported here: it arrives
        through :meth:`on_dtmf`. A body larger than 8 KiB is refused with
        488 and not delivered.

        Args:
            callback: Called with an :class:`InfoEvent`. Same delivery
                contract as :meth:`on`.
        """

        def adapter(event: StackEvent) -> None:
            if event.event is Event.CALL_INFO:
                callback(InfoEvent(content_type=event.text or "", body=event.body))

        self._info_adapters[callback] = adapter
        self.on(adapter)

    def off_info(self, callback) -> None:
        """Stop delivering INFO requests to ``callback``. Unknown callbacks
        are ignored."""
        adapter = self._info_adapters.pop(callback, None)
        if adapter is not None:
            self.off(adapter)

    def on_dtmf(self, callback) -> None:
        """Deliver the far end's DTMF digits to ``callback``.

        A digit is reported once, when its key is released, as a
        :class:`DigitEvent`. RTP telephone-events and SIP INFO both
        arrive here; in-band tones do not (decoding them needs the
        opt-in ``in_band_dtmf`` build).

        Args:
            callback: Called with a :class:`DigitEvent`. Same delivery
                contract as :meth:`on`.
        """
        if callback not in self._dtmf_listeners:
            self._dtmf_listeners.append(callback)

    def off_dtmf(self, callback) -> None:
        """Stop delivering digits to ``callback``. Unknown callbacks are
        ignored."""
        if callback in self._dtmf_listeners:
            self._dtmf_listeners.remove(callback)
