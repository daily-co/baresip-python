---
title: Python SIP (VoIP) libraries compared - PJSUA2, pyVoIP, PySIP, baresipy
description: >-
  How baresip-python compares with the Python SIP (VoIP) libraries most often recommended:
  PJSUA2, pyVoIP, PySIP, voip and the baresip wrappers. Install, asyncio, codecs, TLS and
  SRTP, DTMF, transfer and license, and where each of them is the better choice.
---

# Python SIP (VoIP) libraries compared

Several Python libraries make and receive SIP calls, and they differ in what they are as much
as in what they do: a binding to a C SIP stack, a pure-Python implementation, or a wrapper
that drives another program. This page compares them on what matters when choosing one, with
each project's own documentation, PyPI page and source as the sources. It says where each of
the others is the better choice, too.

<!-- readme: Why baresip-python? -->

## A binding or a wrapper?

Search for "baresip Python" and you will find two kinds of package, and they work in
different ways.

**A wrapper** starts the `baresip` program as a separate process and talks to it through its
console. `baresipy` and `python-sip-client` both start it with `pexpect`, type console commands
such as `/dial` and `/hangup`, and turn the program's printed output back into events. That
has consequences:

- baresip comes from somewhere else: `baresipy`'s README asks for
  `sudo apt-get install baresip ffmpeg`, and documents the commands for Debian, Arch and Fedora
  only. Which codecs and features a call gets depends on the baresip build the system package
  manager installed.
- Events come from parsing the program's console text.
- Audio moves through files. In `baresipy`'s 1.x pre-releases, received audio reaches Python
  as PCM read from a WAV file that baresip is still writing, and outgoing audio is a WAV file;
  its stable 0.1.5 has no API that returns received audio. `python-sip-client` has no audio,
  DTMF or transfer API, and its repository says it is not currently maintained.

**baresip-python is a binding.** Its wheels contain the stack itself: libre and libbaresip are
statically linked into the package, so `pip install baresip-python` is the whole install, with
no separate baresip, no system SIP stack and no compiler. The stack runs inside your process.
A call is a Python object, an event is a typed callback, and audio is PCM bytes in memory:
`call.audio.read()` returns what the far end sent, and `call.audio.write()` queues what it
hears. The codecs are the same on every machine, because they come with the wheel: G.711,
G.722, Opus, AMR-NB, AMR-WB and L16, and VP8 for video.

What a wrapper does better: `baresipy`'s 1.x pre-releases come with voice-bot helpers built
in (text to speech, IVR menus, an HTTP/WebSocket gateway), and a wrapper uses an existing
baresip configuration as it is.

## Other Python SIP libraries

As of 2026-12-13, from each project's own documentation, PyPI page and source.

- **voip** (`pip install voip`, by codingjoe) is a pure-Python asyncio library with SIP over
  TLS, SRTP (SDES), and G.722 and Opus through an optional extra that pulls in PyAV. It ships
  an MCP server and a command-line voice agent. It has no DTMF yet (RFC 4733 is planned) and
  no transfer API, requires Python 3.14, describes itself as in early development, and is
  AGPL-3.0.
- **aiosipua** is a pure-Python asyncio SIP library with no runtime dependencies. Audio needs
  its optional `[rtp]` extra, which adds the separate `aiortp` package. TLS and SRTP were not
  found in its source. MIT.
- **rfcvoip** is a pure-Python SIP and RTP library on threads, with SIP over TLS and RFC 4733
  DTMF, and no SRTP or transfer. It describes itself as pyVoIP's successor. GPL-3.0.
- **aiosip** is SIP signalling only, with no audio. Its maintainers marked it deprecated in
  2020, and its last release, from 2017, uses an asyncio API that Python 3.11 removed.

## Coming from pyVoIP

pyVoIP 1.6 runs each phone on threads and hands you 8-bit unsigned audio at 8 kHz. baresip-python is
asyncio, and its audio is 16-bit signed PCM at the rate `call.audio.info()` reports. The
pieces map like this:

| pyVoIP 1.6 | baresip-python |
|---|---|
| `VoIPPhone(server, port, username, password, callCallback=...)` | `Runtime()`, then `UserAgent.create(runtime, Account(user=..., password=..., domain=...))` |
| `phone.start()` / `phone.stop()` | `await runtime.start()`, `await ua.register()` / `await runtime.close()` |
| `callCallback=` (called on a thread for each incoming call) | `ua.on_incoming(callback)`, called on the event loop |
| `call.answer()` / `call.deny()` | `await call.answer()` / `await call.reject()` |
| `phone.call(number)` | `call = await ua.dial(uri)`, then `await call.wait_established()` |
| `call.read_audio(length, blocking)` | `call.audio.read(max_bytes)`, which returns `b""` when nothing has arrived |
| `call.write_audio(data)` | `call.audio.write(pcm)` |
| `call.get_dtmf()` | `call.on_dtmf(callback)`, one `DigitEvent` per key |
| (no API for sending DTMF) | `await call.send_dtmf("1")` |
| `call.hangup()` | `await call.hangup()` |
| `CallState.RINGING`, `ANSWERED`, `ENDED` | `CallState` and `call.close_cause`, and `Event` values delivered to `call.on()` |

What is new on this side: SIP over TLS and SRTP, Opus and G.722, video, blind and attended
transfer, SIP INFO, custom headers, and bridging two calls in the native layer. What pyVoIP
does that this does not: it runs anywhere Python runs, Windows included, with no native code.

The [examples](get-started.md) are the place to start: example 02 dials, 03 exchanges PCM,
04 answers, and 05 is an IVR with DTMF in both directions.
