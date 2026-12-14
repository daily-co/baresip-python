---
title: SIP tutorials for Python
description: >-
  Step-by-step tutorials for baresip-python: make and receive SIP calls, and build an IVR that
  reacts to DTMF keys, against a local FreeSWITCH test switch.
---

# Tutorials

Each tutorial runs examples from the repository against a FreeSWITCH test switch on your own
machine, so you need no SIP provider and no account. You need
[uv](https://docs.astral.sh/uv/), Docker, `make` and `openssl`, on macOS 15 or later or on
Linux.

- [Make and receive SIP calls in Python](calls.md): register an account, place a call, handle a
  busy answer, then answer an incoming call with a greeting and record the caller.
- [A SIP IVR in Python: answer calls and react to DTMF keys](ivr.md): answer a call, act on the
  keys the caller presses and play audio back, with a second program that calls in and presses
  the keys.

Start with the first one: it sets up the test switch that the second one uses.
