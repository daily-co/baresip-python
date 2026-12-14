---
title: Make and receive SIP calls in Python
description: >-
  A step-by-step tutorial: register a SIP account from Python, place a call, handle a busy
  answer, then answer an incoming call with a greeting and record the caller, all with
  baresip-python and a local FreeSWITCH test switch.
---

# Make and receive SIP calls in Python

This tutorial places a SIP call from Python and then answers one. It runs two of the
repository's examples against a FreeSWITCH test switch on your own machine, so it needs no SIP
provider and no account, and it walks through what each part of the programs does.

You need [uv](https://docs.astral.sh/uv/), Docker, `make` and `openssl`. Everything runs on
macOS 15 or later and on Linux.

## 1. Start the test switch

The repository carries a FreeSWITCH instance that listens on `127.0.0.1` only, with dummy
accounts `1001` to `1004` (password `bench1234`), an echo service at extension `9196` and an
extension that always answers busy, `9486`:

```sh
git clone https://github.com/daily-co/baresip-python
cd baresip-python
make bench-up
```

It starts two containers, FreeSWITCH and the Kamailio proxy in front of it, pulling their images
on the first start, and ends with:

```text
test switch ready on 127.0.0.1:15060 (TLS on 15061): users 1001 to 1004, password bench1234
```

Run again, it replaces a test switch that is already running. `make bench-down` removes it when you are done; the
[bench README](https://github.com/daily-co/baresip-python/blob/main/bench/README.md) lists
everything it offers.

## 2. Place a call

```sh
uv run examples/02_dial.py
```

uv reads the dependency the example declares, fetches the baresip-python wheel and runs the
file. Nothing is compiled. After about ten seconds it prints:

```text
talking to sip:9196@127.0.0.1:15060 — holding the call for 10 s
hung up
9486 is busy — as expected
```

What the program does, in order:

- **One `Runtime` per process.** `Runtime()` owns the SIP stack and its thread;
  `runtime.start(Config(...))` starts it. The `Config` here chooses the audio: `ausine,440`
  sends a 440 Hz tone, and `aufile,/tmp/dial_rx.wav` writes what comes back to a file. Audio
  drivers are set once, for every call. `net_interface="127.0.0.1"` is set when the domain is on
  this machine, as the test switch is: the stack leaves loopback out of the addresses it uses
  unless told otherwise.
- **An account and a user agent.** `Account(user=..., password=..., domain=...)` describes the
  SIP account, and `UserAgent.create(runtime, account)` brings it up. For any domain but the
  test switch, `extra_params` turns on STUN, so that audio gets back through a router.
  `await ua.register()` returns once the switch has accepted the registration, and raises
  `RegistrationError` if it refuses; the example's `register()` turns that into a line saying
  what to check.
- **The call.** `await ua.dial(uri, headers=...)` sends the INVITE and returns a `Call` at once;
  the `headers` argument adds SIP headers to it (here `P-Asserted-Identity`, which trunks use
  to know who is calling). `await call.wait_established()` waits for the answer.
- **Failures are exceptions.** The second call goes to `9486`, which answers 486 Busy Here, and
  `wait_established()` raises `CallBusy`. A decline raises `CallDeclined`, no answer in time
  raises `CallTimeout`, and every failure is a `CallFailed`. The busy call is made only on the
  test switch.
- **Did audio arrive?** After the hang-up, `call.final_stats` holds the call's statistics, and
  the example says so if `rx_packets` is 0: no audio came back, which on a real network is
  almost always NAT.
- **Shutting down.** `await call.hangup()`, `await ua.unregister()`, and `await runtime.close()`
  in a `finally`, so the stack stops even when something raises.

### With your own SIP account

The same program calls anyone through your own provider. Name the account and who to call:

```sh
SIP_USER=alice SIP_PASS=secret SIP_DOMAIN=sip.example.com SIP_DIAL=sip:bob@sip.example.com \
  uv run examples/02_dial.py
```

The far end hears a 440 Hz tone for ten seconds. If something fails, the program prints what to
check; [Troubleshooting](../get-started.md#troubleshooting) has more on each message.

## 3. Answer a call

```sh
uv run examples/04_answer_wav_bot.py
```

The program registers as `1001` and waits. From a second terminal, have the switch call it and
echo back whatever the bot sends:

```sh
docker exec baresip-bench-freeswitch fs_cli -x "originate user/1001 &echo()"
```

The bot answers, plays a two-second greeting, and records the caller to `recording.wav` until
the caller hangs up or 30 seconds pass:

```text
registered; waiting for a call to 1001@127.0.0.1:15060 ...
call from sip:0000000000@127.0.0.1 — answering
greeting finished — still recording the caller
time is up, hanging up
recorded 30.0 s into recording.wav
```

What is new here:

- **Incoming calls.** `ua.on_incoming(callback)` hands each new call to the callback, on the
  event loop, before it is answered. The example puts it on an `asyncio.Queue` and takes it
  from there; a program decides to `await call.answer()` or `await call.reject()`.
- **Call events.** `call.on(listener)` receives the call's events as they happen.
  `Event.END_OF_FILE` says the greeting file has run out (the call carries on), and
  `Event.CALL_CLOSED` says the call is over, whichever side hung up.
- **Audio without audio code.** `Config(audio_source="aufile,greeting.wav",
  audio_player="aufile,recording.wav")` plays one file to the caller and records the caller to
  another. No Python touches the samples.

## Next steps

- **Your own audio.** A voice agent reads and writes the call's audio itself, as 16-bit PCM:
  `call.audio.read()` returns what the far end sent and `call.audio.write()` queues what it
  hears. Example 03 echoes a call that way; [Audio](../audio.md) covers sample rates and
  timing.
- **Keys on the phone.** [An IVR with DTMF](ivr.md) answers a call and reacts to the keys the
  caller presses.
- **A real SIP account.** Example 06 is a softphone on your speakers and microphone, and takes
  your account from `SIP_USER`, `SIP_PASS` and `SIP_DOMAIN`; see
  [Get started](../get-started.md#run-an-example-without-installing-anything).
  [SIP trunks](../TRUNKS.md) covers carriers that you call without registering.

## The two programs

```python title="examples/02_dial.py"
--8<-- "examples/02_dial.py"
```

```python title="examples/04_answer_wav_bot.py"
--8<-- "examples/04_answer_wav_bot.py"
```
