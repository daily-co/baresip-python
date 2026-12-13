---
title: API reference
description: >-
  Every public class, method and exception of baresip-python, generated from the docstrings.
---

# API reference

The public API is exactly what `baresip.__all__` exports, and this page lists all of it. Import
every name from `baresip` itself: `from baresip import Runtime, UserAgent, Account`.

## Runtime and accounts

One `Runtime` per process owns the SIP thread; a `UserAgent` is one account on it.

::: baresip.Runtime
    options:
      heading_level: 3

::: baresip.Config
    options:
      heading_level: 3

::: baresip.UserAgent
    options:
      heading_level: 3

::: baresip.Account
    options:
      heading_level: 3

## Calls

A `Call` is one call leg, placed with `UserAgent.dial()` or delivered by `UserAgent.on_incoming()`.

::: baresip.Call
    options:
      heading_level: 3

::: baresip.CallState
    options:
      heading_level: 3

::: baresip.CloseCause
    options:
      heading_level: 3

::: baresip.DigitEvent
    options:
      heading_level: 3

::: baresip.InfoEvent
    options:
      heading_level: 3

::: baresip.TransferRequest
    options:
      heading_level: 3

::: baresip.CallStats
    options:
      heading_level: 3

## Audio

`call.audio` exchanges PCM with your code when the runtime uses the `aumem` driver.

::: baresip.CallAudio
    options:
      heading_level: 3

::: baresip.AudioInfo
    options:
      heading_level: 3

::: baresip.AudioStats
    options:
      heading_level: 3

::: baresip.AudioWarning
    options:
      heading_level: 3

## Video

`call.video` exchanges I420 frames on calls made or answered with `video=True`.

::: baresip.CallVideo
    options:
      heading_level: 3

::: baresip.VideoFrame
    options:
      heading_level: 3

::: baresip.VideoInfo
    options:
      heading_level: 3

## Events

Everything the stack reports, delivered to `call.on()` and `ua.on()` listeners.

::: baresip.Event
    options:
      heading_level: 3

::: baresip.StackEvent
    options:
      heading_level: 3

## Errors

Every exception derives from `BaresipError`.

::: baresip.BaresipError
    options:
      heading_level: 3

::: baresip.CallFailed
    options:
      heading_level: 3

::: baresip.CallBusy
    options:
      heading_level: 3

::: baresip.CallDeclined
    options:
      heading_level: 3

::: baresip.CallTimeout
    options:
      heading_level: 3

::: baresip.RegistrationError
    options:
      heading_level: 3

::: baresip.TransferFailed
    options:
      heading_level: 3

::: baresip.BridgeError
    options:
      heading_level: 3

::: baresip.AudioBridged
    options:
      heading_level: 3

::: baresip.AudioNotActive
    options:
      heading_level: 3

::: baresip.AudioRestarted
    options:
      heading_level: 3

::: baresip.VideoNotActive
    options:
      heading_level: 3

::: baresip.VideoRestarted
    options:
      heading_level: 3

::: baresip.DrainingError
    options:
      heading_level: 3

::: baresip.CommandQueueFull
    options:
      heading_level: 3

::: baresip.CommandTimeout
    options:
      heading_level: 3

::: baresip.StaleHandleError
    options:
      heading_level: 3

::: baresip.RuntimeDead
    options:
      heading_level: 3

::: baresip.NoLocalAddressError
    options:
      heading_level: 3

::: baresip.NoCaCertificatesError
    options:
      heading_level: 3

::: baresip.UnsupportedFeatureError
    options:
      heading_level: 3
