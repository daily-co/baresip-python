---
title: Migrating from PJSUA2 to baresip-python
description: >-
  PJSUA2's Endpoint, Account, Call and audio media classes, and what takes their place in
  baresip-python: an asyncio SIP (VoIP) stack for Python, installed from a wheel.
---

# Migrating from PJSUA2

PJSUA2 is the object-oriented API of PJSIP, and its Python module is a SWIG build of the C++
classes. A PJSUA2 program creates one `Endpoint`, starts the library, and subclasses `Account`
and `Call` to receive their callbacks. baresip-python is asyncio instead: one `Runtime` per
process, objects you hold rather than subclass, methods you `await`, and callbacks that run on
the event loop. There is no wheel to build either: `pip install baresip-python` installs the
whole stack.

## Starting up and registering

PJSUA2, following its own "hello world" (see the
[PJSUA2 documentation](https://docs.pjsip.org/en/latest/pjsua2/hello_world.html)):

```python
import pjsua2 as pj

class MyAccount(pj.Account):
    def onRegState(self, prm):
        print("registration:", prm.reason)

ep = pj.Endpoint()
ep.libCreate()
ep.libInit(pj.EpConfig())
transport_cfg = pj.TransportConfig()
transport_cfg.port = 5060
ep.transportCreate(pj.PJSIP_TRANSPORT_UDP, transport_cfg)
ep.libStart()

acc_cfg = pj.AccountConfig()
acc_cfg.idUri = "sip:alice@example.com"
acc_cfg.regConfig.registrarUri = "sip:example.com"
acc_cfg.sipConfig.authCreds.append(pj.AuthCredInfo("digest", "*", "alice", 0, "secret"))
acc = MyAccount()
acc.create(acc_cfg)
# ... the application runs ...
ep.libDestroy()
```

baresip-python:

```python
import asyncio

from baresip import Account, Runtime, UserAgent


async def main():
    runtime = Runtime()
    await runtime.start()
    try:
        account = Account(user="alice", password="secret", domain="example.com")
        ua = await UserAgent.create(runtime, account)
        await ua.register()  # raises RegistrationError when the registrar refuses
        # ... the application runs ...
    finally:
        await runtime.close()


asyncio.run(main())
```

The registrar is the account's domain unless `Account(registrar=...)` names another, the
transport is `Account(transport="udp" | "tcp" | "tls")`, and re-registration runs by itself.
A digest username that differs from the address is `Account(auth_user=...)`.

## What takes the place of what

The PJSUA2 names below are those of its C++ API, which the Python module mirrors.

| PJSUA2 | baresip-python |
|---|---|
| `Endpoint`, `libCreate()`, `libInit()`, `libStart()` | `Runtime()`, `await runtime.start(Config(...))` |
| `EpConfig` (`uaConfig.maxCalls`, media settings) | `Config(max_concurrent_calls=..., ...)` |
| `transportCreate()` | `Account(transport=...)`; no separate transport object |
| `libDestroy()` | `await runtime.close()` |
| `AccountConfig`: `idUri`, `regConfig.registrarUri`, `AuthCredInfo` | `Account(user=..., domain=..., password=..., registrar=..., auth_user=...)` |
| `Account` subclass with `onRegState` | `await ua.register()`, and `Event.REGISTER_OK` / `REGISTER_FAIL` delivered to `ua.on()` |
| `onIncomingCall`, then `Call(account, prm.callId)` | `ua.on_incoming(callback)`, which hands you the `Call` |
| `Call` subclass with `onCallState` | `call.on(listener)`, `call.state`, `await call.wait_established()` |
| `makeCall(uri, CallOpParam(True))` | `call = await ua.dial(uri)` |
| `answer()` with `statusCode = 200` | `await call.answer()` |
| `hangup()` with a `statusCode` | `await call.hangup()`, or `await call.reject(status=486)` before answering |
| `onCallMediaState`, `getAudioMedia()`, `startTransmit()` to the sound device | `Config(audio_driver="coreaudio")` on macOS, `"alsa"` on Linux; no per-call wiring |
| `AudioMediaPlayer.createPlayer()` | `Config(audio_source="aufile,greeting.wav")` |
| `AudioMediaRecorder.createRecorder()` | `Config(audio_player="aufile,recording.wav")` |
| A custom media port for raw frames | `call.audio.read()` and `call.audio.write()`, PCM bytes (the default `aumem` driver) |
| `dialDtmf()` / `sendDtmf()` | `await call.send_dtmf("123")`, as RTP events or SIP INFO (`Account(dtmf_mode=...)`) |
| `onDtmfDigit` | `call.on_dtmf(callback)` |
| `xfer()` / `xferReplaces()` | `await call.transfer(uri)` / `await call.attended_transfer(consult_call)` |
| `onCallTransferRequest` | a `TransferRequest`, governed by `UserAgent.create(..., transfer_policy=...)` |

## Things that work differently

- **Call lifetime.** PJSUA2's documentation asks you to keep a call object alive until it
  disconnects and to delete it in the disconnect callback. Here a `Call` is an ordinary Python
  object: it reaches `CallState.CLOSED`, and `call.close_cause` says why.
- **Audio wiring.** Audio drivers are chosen once, when the runtime starts, one per direction,
  and every call uses them. A voice agent keeps the default `aumem` driver and moves PCM with
  `call.audio`; see [Audio](audio.md).
- **Codecs.** An account offers `pcmu` and `pcma` unless `Account(audio_codecs=...)` lists
  others. The wheels carry G.711, G.722, Opus, AMR-NB, AMR-WB and L16, and VP8 for
  video; there is no codec to build in.
- **Errors.** A refused call raises a typed exception from `wait_established()` (`CallBusy`,
  `CallDeclined`, `CallTimeout`, all `CallFailed`), not a status code to check in a callback.

The [examples](get-started.md) cover each step with a program you can run against the local
FreeSWITCH test switch.
