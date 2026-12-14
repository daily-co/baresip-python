---
title: A SIP IVR in Python - answer calls and react to DTMF keys
description: >-
  A step-by-step tutorial: build a small IVR in Python that answers a SIP call, reacts to the
  keys the caller presses (DTMF) and plays audio back, and a caller that presses the keys,
  with baresip-python and a local FreeSWITCH test switch.
---

# A SIP IVR in Python: answer calls and react to DTMF keys

An IVR answers a phone call and does something when the caller presses a key: press 1 for
sales, press 2 to hang up. This tutorial runs a small one in Python, with a second program that
calls it and presses the keys, so both directions of DTMF are on show. It uses the repository's
example 05 and the local FreeSWITCH test switch.

Start the switch first, as in [Make and receive calls](calls.md#1-start-the-test-switch):
`make bench-up` in a clone of the repository.

## 1. Run the IVR

```sh
uv run examples/05_dtmf_ivr.py
```

It registers as `1001` and waits for one call, then exits once that call ends:

```text
IVR ready — waiting for a call; press 1 for a tone, 2 to hang up
```

## 2. Call it and press the keys

In a second terminal, run the same program as `1002` (every bench account has the password the
example defaults to), with the IVR's address as the argument.
Given an address, it dials it instead of waiting, presses 1, waits two seconds and presses 2,
then exits without a word when the IVR hangs up:

```sh
SIP_USER=1002 uv run examples/05_dtmf_ivr.py sip:1001@127.0.0.1:15060
```

```text
connected to sip:1001@127.0.0.1:15060; pressing 1, then 2
```

The IVR's terminal shows each key as it arrives. Pressing 1 plays a one-second tone back to the
caller, and 2 ends the call:

```text
caller pressed 1 (138 ms)
caller pressed 2 (166 ms)
call finished
```

The two programs talk through the switch, so this is the path a call from a phone takes: the
caller's digits leave as DTMF events, the switch relays them, and the IVR receives them.

## How the IVR works

- **Receiving keys.** `call.on_dtmf(callback)` calls the callback once per key, when the key is
  released, with a `DigitEvent`: `event.digit` is the key (`0`-`9`, `*`, `#`, `A`-`D`) and
  `event.duration_ms` how long it was held. Digits sent as RTP telephone events (RFC 4733) and
  as SIP INFO both arrive here. Tones in the audio itself (in-band DTMF) are not decoded.
- **Answering after setting up.** The IVR registers its callbacks before `await call.answer()`,
  so no key pressed right after the answer is missed.
- **Playing audio back.** The IVR keeps the default audio driver, `aumem`, which hands the call's
  audio to Python. `call.audio.info().tx_sample_rate` is the rate the call sends at, and
  `call.audio.write(pcm)` queues 16-bit samples at that rate; the tone goes out as it is
  written. A prompt from a file is the same: read its samples and write them.
- **Hanging up from a key.** Key 2 resolves a future that `serve()` awaits, and the IVR hangs up
  unless the caller already has. `Event.CALL_CLOSED` resolves the same future, so a caller who
  hangs up first ends the wait too.

## How the caller works

- **Sending keys.** `await call.send_dtmf("1")` presses a key for about 100 ms; a string of
  several digits is pressed one after another, `interdigit_ms` apart (120 ms by default).
- **How the digits travel.** `Account(dtmf_mode=...)` chooses: `"rtpevent"` (the default) sends
  RTP telephone events, `"info"` sends SIP INFO, and `"auto"` chooses per call.
- **Real switches.** A switch that is still connecting the call can lose digits sent in the
  first moments after it answers. An automated caller does better to wait for the first prompt,
  or a second or so, before pressing keys.

## Next steps

- [Make and receive calls](calls.md) covers registering, dialling, answering and call events,
  which this tutorial uses without explaining.
- [Call control](../calls.md) covers SIP INFO, custom headers and why a call ended.
- [Transfers and hold](../TRANSFER.md): an IVR usually ends by handing the caller to a person.

## The program

```python title="examples/05_dtmf_ivr.py"
--8<-- "examples/05_dtmf_ivr.py"
```
