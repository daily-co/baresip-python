---
title: Call audio in Python - PCM, WAV files and sound cards
description: >-
  How baresip-python moves call audio: raw PCM to and from your code with the aumem driver,
  WAV files, test tones, or the sound card.
---

# Audio

A call's audio goes to and comes from one driver per direction, chosen when the runtime
starts. For a voice agent that is `aumem`: `call.audio.read()` returns the far end's PCM and
`call.audio.write()` queues yours, as plain bytes
([example 03](../examples/03_echo_aumem.py)). A bot that only plays and records files needs no
audio code at all ([example 04](../examples/04_answer_wav_bot.py)).

<!-- readme: Audio and device selection -->

<!-- readme: Bridging two calls -->
