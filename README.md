# baresip-python

baresip-python is a pip-installable SIP (VoIP) stack for Python, built on
[baresip](https://github.com/baresip/baresip), with an asyncio API for making and receiving
calls: registration, inbound and outbound calls, PCM audio and VP8 video in your Python code,
DTMF, and call transfer. It is the SIP stack behind
[Pipecat's SIP transport](https://docs.pipecat.ai/api-reference/server/services/transport/sip).

> Current release: `v0.8.4` on PyPI. Versioning is SemVer with the 0.x caveat: a minor
> version may break the API, and every break is called out in the CHANGELOG.

## What this is

- **The baresip stack itself, not a wrapper around the baresip program.** Python wrappers for
  baresip, such as `baresipy` and `python-sip-client`, start a `baresip` program that you
  install separately (for example `apt-get install baresip`) and drive it through its console.
  The baresip-python wheels contain the stack: [libre](https://github.com/baresip/re)
  and libbaresip are statically linked into the package. `pip install baresip-python` is the
  whole install, with no separate baresip, no system SIP stack and no compiler. Wheels cover
  Linux (glibc) on x86_64 and aarch64 and macOS 15 or later, for CPython 3.11–3.15; see
  [Platform support](#platform-support).
- A **generic** binding: nothing framework-specific inside. Audio can go to/from WAV files
  (baresip's built-in drivers) or to/from your application as raw PCM (the `aumem` driver) —
  which is how frameworks like [pipecat](https://github.com/pipecat-ai/pipecat) consume it.
- BSD-2-Clause, on top of baresip/libre (BSD-3). No GPL code is ever published in our binaries.

## Why baresip-python?

How it compares with the Python SIP libraries most often recommended for calls, and with a
baresip wrapper, as of 2026-12-13. Each project's own docs, PyPI page and source are the
sources; "not documented" means the project's docs don't list the feature. For `baresipy`,
"1.x" means its pre-releases, which need `pip install --pre`; a plain install gets 0.1.5.

| | baresip-python | PJSUA2 (pjproject) | pyVoIP | PySIP (`PySIPio`) | `baresipy` (a wrapper) |
|---|---|---|---|---|---|
| Install | Binary wheels from PyPI, nothing else to install | No official wheel: build pjproject with SWIG. Community wheels exist, some built without sound or video | Pure-Python wheel | Pure-Python wheel | Pure-Python wheel, plus baresip and ffmpeg from the system's package manager |
| asyncio API | Yes | No (callbacks) | No (threads) | Yes | No (threads) |
| Audio codecs | G.711, G.722, Opus, AMR-NB, AMR-WB, L16 | G.711, G.722, Opus, Speex, iLBC, GSM, AMR, G.729 and more (build options) | G.711 (PCMU, PCMA) | G.711 (PCMU, PCMA) | Those of the installed baresip |
| Video | VP8 | Yes (build option) | No | No | Not documented |
| SIP over TLS / SRTP | Yes / yes (SDES; DTLS-SRTP by setting) | Yes / yes (SDES, DTLS) | No in 1.6.x (TLS in the 2.0 alpha) / not documented | TLS option in the code / not documented | 1.x only |
| DTMF | Send and receive, RTP events or SIP INFO | Send and receive, RFC 2833 or SIP INFO | Receive only, RFC 2833 | Receive only, RFC 2833 and in-band | Sent in-band (0.1.5) or as RFC 4733 (1.x); received digits parsed from baresip's console output |
| Transfer | Blind and attended | Blind and attended | No in 1.6.x (in the 2.0 alpha) | REFER to a number | 1.x only (blind) |
| License | BSD-2-Clause | GPL-2.0-or-later, or commercial | GPL-3.0 | MIT | MIT (metadata) / Apache-2.0 (LICENSE file) |

Where the others are the better choice:

- **PJSUA2** has more than two decades of development, a very broad feature set (presence,
  ICE/TURN, many codecs), continuous fuzzing, and a commercial license option.
- **pyVoIP** is pure Python with no native dependencies, so its wheel installs on any
  platform, Windows included, and its code is easy to read and change.
- **PySIP** is pure-Python asyncio with ready-made IVR helpers (speech, DTMF gathering,
  answering-machine detection) for short call-flow scripts.
- **`baresipy`**'s 1.x pre-releases come with voice-bot helpers built in: text to speech,
  IVR menus and an HTTP/WebSocket gateway.
- On **Windows**, baresip-python runs under WSL2 only; it has no native Windows wheel.

## Quick start

Releases install from PyPI (`pip install baresip-python`). For development, build from a
source checkout: you need
[uv](https://docs.astral.sh/uv/), a C compiler, cmake, and the OpenSSL, opus, and libvpx
development headers (`apt install cmake libssl-dev libopus-dev libvpx-dev libv4l-dev
libasound2-dev` on
Debian/Ubuntu, `brew install cmake openssl@3 opus libvpx` on macOS):

```
git clone --recurse-submodules https://github.com/daily-co/baresip-python.git
cd baresip-python
uv sync --group dev
make native ext
```

The wheels also have the AMR codecs, which a source build leaves out unless asked. Install
their libraries (`apt install libopencore-amrnb-dev libopencore-amrwb-dev libvo-amrwbenc-dev`,
or `brew install opencore-amr vo-amrwbenc`) and build with
`BARESIP_EXTRA_MODULES=amr make native ext`.

Everything below runs against the bundled FreeSWITCH bench — a docker compose setup with
test users (`1001`/`1002`, password `bench1234`) and an echo service at extension `9196`
(see [bench/README.md](bench/README.md)):

```
make bench-up
```

The examples are the tutorial, written to be read in order. Each is self-contained and
heavily commented. They take their settings from environment variables, listed in each
example's docstring; the account ones (`SIP_USER`, `SIP_PASS`, `SIP_DOMAIN`) default to the
bench. Examples 11, 12 and 13 need neither the bench nor any setting. `uv run examples/...` runs an
example against the release on PyPI, which its first lines name; after building from source,
`uv run python examples/...` runs it against your build instead.

**[01 — register](examples/01_register.py).** The core lifecycle: one `Runtime` per process
(it owns the SIP thread), a `UserAgent` bound to an `Account`, `register()`, a clean
shutdown. Re-registration is automatic while it runs.

```
uv run examples/01_register.py
```

**[02 — dial](examples/02_dial.py).** An outbound call to the echo service and a call that
fails: `dial()`, `wait_established()`, custom INVITE headers, and telephony outcomes as
typed exceptions (`CallBusy`, `CallDeclined`, ...) instead of error codes.

```
uv run examples/02_dial.py
```

**[03 — programmatic audio](examples/03_echo_aumem.py).** The `aumem` driver, the shape a
voice agent needs: `call.audio.read()` returns the far end's PCM, `call.audio.write()`
queues yours — plain bytes, no sound card, no files.

```
uv run examples/03_echo_aumem.py
```

**[04 — answer + WAV bot](examples/04_answer_wav_bot.py).** A bot with zero custom audio
code: answer an incoming call, play a greeting from a WAV file, record the caller — audio
drivers as pure configuration. Have the bench call the bot from a second terminal:

```
uv run examples/04_answer_wav_bot.py
docker exec baresip-bench-freeswitch fs_cli -x "originate user/1001 &echo()"
```

**[05 — DTMF IVR](examples/05_dtmf_ivr.py).** DTMF in both directions: run one instance as
a mini-IVR (press 1 for a tone, 2 to hang up), a second as the caller that presses the keys.

```
uv run examples/05_dtmf_ivr.py
SIP_USER=1002 SIP_PASS=bench1234 uv run examples/05_dtmf_ivr.py sip:1001@127.0.0.1:15060
```

**[06 — softphone](examples/06_softphone.py).** Real speakers-and-microphone audio: the
platform's hardware driver is picked automatically (`coreaudio` on macOS, `alsa` on Linux).
Register and auto-answer the first call, or set `SIP_DIAL` to dial out; type digits + Enter
to send DTMF, received digits are printed, `h` hangs up. Dialing the bench's echo service
lets you hear yourself — use a headset, there is no echo cancellation.

```
SIP_DIAL=sip:9196@127.0.0.1:15060 uv run examples/06_softphone.py
```

**[07 — warm transfer](examples/07_warm_transfer.py).** The receptionist pattern: answer a
caller, consult a second destination, bridge the two calls in Python audio while staying in
the path, then splice the parties together with an attended transfer and drop out. Run the
bot, then call it with the softphone example from a second terminal (the caller must reach
the bot bridged through the switch — see the example's docstring):

```
SIP_USER=1001 SIP_PASS=bench1234 uv run examples/07_warm_transfer.py
SIP_USER=1002 SIP_DIAL=sip:1001@127.0.0.1:15060 uv run examples/06_softphone.py
```

**[08 — video call](examples/08_video_call.py).** Your camera on a VP8 call, the far end's
video in a window. Two instances call each other directly — no switch in the middle (the
bench declines video) — each showing the other's camera; macOS asks for camera permission
on first run. Add `AUDIO_DRIVER=coreaudio` (macOS) or `alsa` (Linux) for a full video
softphone with real microphone and speakers:

```
SIP_LISTEN=127.0.0.1:5070 uv run examples/08_video_call.py
SIP_LISTEN=127.0.0.1:5072 SIP_DIAL=sip:alice@127.0.0.1:5070 uv run examples/08_video_call.py
```

**[09 — mid-call video](examples/09_midcall_video.py).** A call that starts audio-only and
brings video up and down again with `call.set_video_direction()` (`call.add_video()` and
`call.remove_video()` are its shorthands), while the audio carries on. It also shows the retry
a direction change needs right after the call is set up. The answering side does nothing
beyond `answer(video=True)`: the stack accepts the offer by itself. Two instances, as in
example 08:

```
SIP_LISTEN=127.0.0.1:5070 uv run examples/09_midcall_video.py
SIP_LISTEN=127.0.0.1:5072 SIP_DIAL=sip:alice@127.0.0.1:5070 uv run examples/09_midcall_video.py
```

**[10 — encrypted calls](examples/10_encrypted_call.py).** SRTP with one account setting,
and a call that reports what it got. Answer calls and follow each caller's offer, or set
`SIP_ENCRYPTION=srtp` to accept and place only encrypted calls; it registers over TLS, so
the SRTP keys stay private:

```
SIP_CA_FILE=bench/certs/cert.pem uv run examples/10_encrypted_call.py
docker exec baresip-bench-freeswitch fs_cli -x "originate {rtp_secure_media=mandatory}user/1001 &echo()"
```

**[11 — transfer with context](examples/11_transfer_with_context.py).** A bot hands a caller
to a human agent and passes what it learned as a `User-to-User` header, so the agent does not
ask again. It plays the bot, the caller's phone and the agent desk in one process, with no
server:

```
uv run examples/11_transfer_with_context.py
```

**[12 — bridged transfer](examples/12_bridged_transfer.py).** A bot hands a caller to a human
agent by calling the agent itself and bridging the two calls, for far ends that do not carry
out a transfer request. The bot forwards DTMF across the bridge and hangs up one call when the
other ends. It plays the caller, the bot and the agent in one process, with no server:

```
uv run examples/12_bridged_transfer.py
```

**[13 — wideband audio with AMR-WB](examples/13_amr_wideband.py).** A call that offers AMR-WB
and AMR-NB, the codecs of mobile phones, prints what was agreed, and echoes the far end's
audio. With no settings a phone in the same process answers; its docstring has the command for
a call through a SIP trunk:

```
uv run examples/13_amr_wideband.py
```

## Use from an AI assistant

Two pieces, for two jobs: an agent skill helps a coding agent write baresip-python code, and
baresip-mcp gives an assistant a phone line to test what it wrote.

### Write code: the agent skill

The repository carries an [agent skill](skills/baresip-python/SKILL.md): instructions a coding
agent loads when it is asked to write SIP call code in Python. It has tested snippets for
dial-out, dial-in, PCM audio, DTMF and transfers, and the mistakes agents most often make with
this API. For Claude Code, copy the folder into your skills:

```
git clone --depth 1 https://github.com/daily-co/baresip-python.git /tmp/baresip-python
mkdir -p ~/.claude/skills
cp -R /tmp/baresip-python/skills/baresip-python ~/.claude/skills/
```

A project's own `.claude/skills/` folder works too, and shares the skill with everyone working
on the project. Any other agent can be given `SKILL.md` and its `references/` folder to read.

### Test calls: baresip-mcp

[![Baresip MCP server](https://mcprush.com/badge/baresip-mcp/card.svg)](https://mcprush.com/to/baresip-mcp?ref=badge)

[baresip-mcp](mcp/README.md) is an [MCP](https://modelcontextprotocol.io) server, built on
baresip-python, that places and answers real SIP calls on your SIP account. It plays test tones
and WAV files into a call, records what comes back, presses keys and transfers calls, so an
assistant can call the bot or IVR it just wrote and check how it answers. It does not understand
speech: it reports when there was sound and finds pure tones. For Claude Code:

```
claude mcp add phone -e SIP_USER=1001 -e SIP_PASSWORD=secret -e SIP_DOMAIN=pbx.example.com -- uvx baresip-mcp
```

The [baresip-mcp README](mcp/README.md) has the setup for Claude Desktop and Cursor, the
settings, and the limits on what the assistant can call.

## Audio and device selection

Audio drivers are chosen when the runtime starts — `Config(audio_source=...,
audio_player=...)`, one driver per direction — and stay put for the runtime's lifetime;
there is no mid-call driver switching. This is deliberate: audio a program decides
on at runtime is what the `aumem` driver is for (it is just bytes your code reads and
writes), and richer switching APIs are planned for a later release. What a "device" means
belongs to each driver: a WAV path for `aufile`, a tone frequency for `ausine`, the sound
card for the hardware drivers (`coreaudio` on macOS, `alsa` on Linux), nothing at all for
`aumem`.

### AMR

AMR-NB and AMR-WB are offered when the account names them, most preferred first:
`Account(audio_codecs=("amr-wb", "amr", "pcmu"), ...)`. `call.audio.info()` has the sample rate
that was agreed, 16000 for AMR-WB and 8000 for the others here. The packing
(bandwidth-efficient or octet-aligned) and the bitrates are the far end's to choose, and audio
is sent at the highest bitrate it allows. A codec mode request (CMR) from the far end is
ignored: the bitrate does not change during a call. To limit the bitrate, the far end sends
`mode-set` in its SDP.

## Custom headers

Outbound INVITEs take custom headers directly: `ua.dial(uri, headers={...})` (example 02).
The name shown beside the caller's address is `Account(display_name=...)` for every call of an
account, or `ua.dial(uri, display_name=...)` for one call; the address stays the account's.
On the receiving side, `Config(expose_headers=[...])` allowlists header names whose values
then ride along on call events.

The messages that refuse or end a call take them too, and a refusal takes its status:

```python
await call.reject(status=503, headers={"Retry-After": "30"})        # try another instance
await call.reject(status=480, reason="Agent on a break")
await call.hangup(headers={"Reason": 'Q.850;cause=16;text="resolved"', "X-Queue": "sales"})
```

A switch or contact-center platform routes on that status: 486, the default, says this
endpoint is busy; 503 that the call should go elsewhere. `hangup(headers=...)` puts the
headers on the BYE of an answered call, or on the rejection of an incoming one not yet
answered; an outgoing call that nobody answered is cancelled, and a cancellation carries none.

Two deliberate absences. The `100 Trying` that answers an incoming INVITE cannot carry
custom headers: the stack sends it automatically, before the application ever sees the
call — and it is a hop-by-hop response, so a header on it would die at the first proxy
anyway. Nor can the answer (`200 OK`): the stack has no way to add them yet.

## When a call ends

`call.close_cause` says why, as one of a fixed set: `remote_hangup`, `local_hangup`,
`rejected`, `failed`, `timeout`, `transferred`. `call.close_reason` is the stack's own text,
for logs; it is easy to misread, since a far end's ordinary hang-up reads
`Connection reset by peer [54]` (the number is the platform's error code: 54 on macOS, 104 on
Linux), followed by the `Reason` header of the far end's BYE when it has one.

A call can end without the application hanging up. Headers for that are set ahead:

```python
await call.set_hangup_headers({"X-Queue": "sales"})   # for whatever ends the call later
```

They go on the answer to the far end's BYE, on the BYE sent for a timeout, and on a
`hangup()` that names none of its own.

**A far end that vanishes.** `Config(rtp_timeout=30)` closes a call whose audio stream
receives neither RTP nor RTCP for 30 seconds, with cause `timeout`, and the BYE says so
(`Reason: SIP;cause=408;text="RTP timeout"`). Only audio is timed, a hold by either side
never trips it, and a call that is answered and never receives audio is closed too.
`call.set_rtp_timeout(seconds)` gives one call its own value. It is 0, off, by default.

**A hang-up that cannot arrive.** The far end's BYE travels on the path the call was set
up on, and a NAT forgets a quiet path. The library keeps it open: a double CRLF every 15
seconds to each UDP peer, and every 20 seconds on each TCP or TLS connection. There is
nothing to configure. One case it cannot cure: some services close a call's TCP or TLS
connection whatever is sent on it (Twilio does), and then cannot reach a client behind a
NAT. There the timeout above is what ends the call; UDP, or a publicly reachable address,
is what lets the hang-up through.

## Call context on a transfer

A bot that hands a caller to a human agent or a queue can pass what it learned, so the
caller is not asked again. The context travels with the transfer, attached to the address
the far end is told to call:

```python
await call.transfer(
    "sip:support@pbx.example.com",
    headers={"User-to-User": "56a390f3d2b7310023a2;encoding=hex", "X-Case": "1234"},
)
```

The far end sets those headers on the call it places, and the party it calls reads them as
ordinary headers. `User-to-User` is the standard one; contact-center platforms such as
Genesys and Twilio read it, usually as hex data ending in `;encoding=hex`. The library does
the escaping the address form needs.

Whether the context arrives is the far end's choice. Our own agents carry it, which the
test suite checks through a proxy. FreeSWITCH, as the party being transferred, places the
new call without it unless its dialplan forwards it; other switches and carriers vary.

The agent a call is transferred *to* reads the context from the INVITE it receives: list the
header names in `Config(expose_headers=["User-to-User", ...])`, and they appear in that call's
`headers`, like any exposed header. This setting plays no part in accepting a transfer.

When a peer asks one of our calls to transfer, `TransferRequest.headers` holds the context
attached to its target, and `call.accept_transfer()` sets it on the call it places.
`accept_transfer(headers={...})` adds headers to it; a name the request also has takes the
value given, and a value of `None` leaves that header out.
Only `User-to-User` and `X-` headers are taken from a transfer target, which comes from the
far end: an identity or routing header attached to it is left out. Example 11 shows all three
parties, and
[docs/TRANSFER.md](docs/TRANSFER.md) the model behind them.

## SIP INFO

A PBX or contact-center platform can send a SIP INFO inside a call to pass an application
event: a recording signal, a queue or agent event. `call.on_info(callback)` delivers each
one as an `InfoEvent` with the request's content type and its body, as raw bytes:

```python
call.on_info(lambda info: print(info.content_type, info.body))
```

Every INFO is answered `200 OK`, whether or not the application listens, so the sender never
gets an error for an event the application ignores. DTMF sent as INFO is not reported
here; it arrives through `call.on_dtmf` like any other digit. A body over 8 KiB is refused
with `488`. Sending INFO is not available yet.

## Bridging two calls

`await call.bridge(other)` connects the audio of two established calls: each far end hears
the other, across different codecs, sample rates and encryption, and the audio never leaves
the native layer. The application hears and sends nothing on either call meanwhile.
`call.unbridge()` ends it, and so does either call closing; the call that remains is the
application's again. This is how a transfer is done on a far end that takes no transfer
request: place the second call, bridge, and keep the process alive until one side hangs up.
[Example 12](examples/12_bridged_transfer.py) runs the whole pattern.

```python
second = await ua.dial("sip:agent@example.com", display_name="Jane Doe")
await second.wait_established()
await first.bridge(second)

first.on_dtmf(lambda event: asyncio.ensure_future(second.send_dtmf(event.digit)))  # digits are not audio
```

The two far ends keep their own clocks, and no two clocks agree exactly. When one side
delivers audio a little faster than the other call sends it, the bridge drops a frame now and
then; when it is slower, the bridge sends a frame of silence. A slip is one frame (20 ms as a
rule) and, with ordinary equipment, minutes apart. `call.audio.stats()` counts them
(`bridge_dropped_frames`, `bridge_gap_frames`), and `call.on_audio_warning` reports a bridge
in which three frames or more slipped within a minute.

## Transfers and hold

Hold/resume (`call.hold()`, with the far end's hold state in `call.remote_on_hold`), blind
transfer (`call.transfer(uri)`), attended transfer (`call.attended_transfer(consult)`), and
the receiving side — a peer's REFER as a typed `TransferRequest`, governed by a
`transfer_policy` that defaults to manual because a transfer is the far end instructing
your agent to place a call. The semantics have real surprises (a successful transfer
*closes* your call; that is the protocol, not the binding) — read
[docs/TRANSFER.md](docs/TRANSFER.md) before building on them. Examples 07 (attended
transfer), 11 (blind transfer with context) and 12 (a transfer by bridging) are the runnable
versions.

## Video

Calls made or answered with `video=True` negotiate VP8, and `call.video` exchanges it as
packed I420 frames — `write_frame()` feeds the paced encoder, `read_frame()` takes decoded
frames, and camera capture (`avcapture` on macOS, `v4l2` on Linux) is pure configuration
via `Config(video_source=...)`. The library deliberately ships no display: rendering
belongs to the application on its main thread, and [docs/VIDEO.md](docs/VIDEO.md) explains
the frames contract, the readiness and renegotiation semantics, and why that display
stance is the only one that works.

## SIP trunks

Trunk-style connections — no registration, and a digest username that differs from the URI
user — are `Account(reg_interval=0)` and `Account(auth_user=...)`. What each means, which
provider products want which shape (Twilio's SIP Domains vs Elastic SIP Trunking split as
the worked example), and the fail-fast behaviors around them are in
[docs/TRUNKS.md](docs/TRUNKS.md).

## Fleet operations

Two controls for running agents at scale. `Config(max_concurrent_calls=...)` caps the
runtime's calls natively — beyond the limit, inbound INVITEs are refused with `486` before
any call object exists. The default is 2 (one conversation plus a consultation leg, the
warm-transfer shape); `None` removes the cap. `await runtime.drain()` is the rollout half
of shutdown: new inbound calls are refused on the SIP thread, `dial()` raises
`DrainingError`, and the call resolves once the last live call ends — drain, then
`close()`, and the fleet can retire the instance without dropping anyone mid-sentence.

## Logging

The library logs into the standard `baresip.*` logger hierarchy and never touches handlers
or output itself. Records carry correlation fields in `extra` — most importantly
`sip_call_id`, the spine that ties Python-side events, native-stack lines, and SIP traces
to one call. The native stack's own logs surface under `baresip.native`, and a full SIP
message trace is available under `baresip.native.sip`. Per-call DEBUG on a busy server is a
filter problem, not a level problem — see `PerCallFilter` in
[docs/LOGGING.md](docs/LOGGING.md), along with the loguru bridge for applications (pipecat
among them) that log through loguru.

## Platform support

Linux (x86_64, aarch64) and macOS 15 or later (Apple Silicon and Intel), CPython 3.11–3.15. On Windows,
[WSL2](https://learn.microsoft.com/windows/wsl/) is the supported path for now — the Linux
build runs there as-is; native Windows support is a design goal the code keeps its door
open for, but it is not built or tested today.

## Building with GPL codecs (H.264)

The published wheels never contain GPL code. H.264 via ffmpeg's `avcodec` is available as a
**source-build opt-in** — your machine, your build, your license terms — documented in
[docs/GPL-CODECS.md](docs/GPL-CODECS.md), including the x264 encode-vs-decode nuance that
decides whether GPL applies at all. Support level, honestly: the `avcodec` build is
compile-verified weekly in CI (built and unit-tested, never distributed); its runtime
behavior is community-supported.

## Security

See [SECURITY.md](SECURITY.md) — how to report a vulnerability, which versions receive
fixes, and a short threat-model note for operators: a registered user agent is a server as
well as a client, and a publicly addressable one will receive unsolicited INVITEs and
scanner traffic.

### TLS

Every TLS connection verifies the server: its certificate must chain to a trusted CA and
name the host connected to. The CA certificates are found when the runtime starts, first
hit wins:

1. `SSL_CERT_FILE`, then `SSL_CERT_DIR`;
2. the file, then the directory, Python's `ssl` module reports for the platform;
3. the `certifi` package, when installed.

For a server with a private or self-signed certificate, point `SIP_CA_FILE` at its CA
certificate (a PEM file). It is trusted in addition to the certificates found above, and by
the SIP stack alone: public servers keep verifying, and nothing else in the process comes
to trust the private CA. A `SIP_CA_FILE` that does not name a file is an error at start.
The runtime logs what it verifies against. When no CA certificates are found, TLS is
disabled (UDP and TCP are unaffected) and a TLS account or target raises
`NoCaCertificatesError`. A rejected certificate fails the registration with the reason
(`self-signed certificate`, `hostname mismatch`, ...) in the error.

There is no switch for verification among the `Config` fields. A caller that sets
`sip_cafile`, `sip_capath` or `sip_verify_server` in `Config(extra_config_text=...)`
takes TLS trust into their own hands, and nothing above is applied.

### Media encryption

Call audio and video can be encrypted with SRTP, the form carriers, hosted PBXs and
contact-center platforms require. One account field decides it:

| `Account(media_encryption=...)` | Calls placed | Calls received |
|---|---|---|
| `"none"` (default) | unencrypted | follow the caller: unencrypted, or SRTP when the caller offers it |
| `"srtp"` | SRTP, required | SRTP only; an unencrypted call is refused with `488` |

So a default account answers a caller that requires SRTP with no configuration, and
`"srtp"` guarantees that nothing is ever sent in the clear. `call.media_encrypted` reports
what a call ended up with.

The SRTP keys are exchanged in the call setup (SDES), so they are only as private as the
signalling: use `transport="tls"` with `"srtp"`. The runtime warns when it is not. DTLS-SRTP
and ZRTP have no typed setting; a `mediaenc=` entry in `extra_params` selects the stack's
mode directly and takes the place of this field.
Example 10 is the runnable version.

## API stability policy

The public API is exactly what `baresip.__all__` exports and these docs describe; everything
else is internal. Versioning is SemVer with the 0.x caveat: minor bumps before 1.0 may break,
and every break is called out in the CHANGELOG. Deprecated names keep working for one minor
version with a `DeprecationWarning` before removal. The package is fully typed (`py.typed`).

## License

BSD 2-Clause. Copyright (c) 2026, Daily. Bundled third-party components (libre, libbaresip)
are BSD-3-Clause; their notices ship with every distribution. Built wheels additionally
bundle [OpenSSL](https://openssl-library.org/), [libopus](https://opus-codec.org/),
[libvpx](https://www.webmproject.org/),
[opencore-amr](https://sourceforge.net/projects/opencore-amr/),
[vo-amrwbenc](https://sourceforge.net/projects/opencore-amr/), and
[libg722](https://github.com/sippy/libg722) — and, on Linux, ALSA's
[libasound](https://www.alsa-project.org/) — under their respective licenses, which every
wheel carries ([third_party/licenses](third_party/licenses/README.md)); see
[docs/UPGRADING.md](docs/UPGRADING.md) for how security releases in those propagate here.
