"""Runs against a real API when VD_LIVE_WAV points at a recording of a voicemail greeting
(8 kHz mono 16-bit WAV). Uses VD_API_KEY and, when set, VD_API_URL."""

import asyncio
import os
import wave

import pytest

from voicemaildetector import AsyncVoicemailDetector, VoicemailDetector

WAV = os.environ.get("VD_LIVE_WAV")
pytestmark = pytest.mark.skipif(not WAV, reason="set VD_LIVE_WAV to run against a real API")


def pcm() -> bytes:
    with wave.open(WAV, "rb") as w:
        return w.readframes(w.getnframes())


def test_a_recorded_greeting_is_a_machine():
    vd = VoicemailDetector()
    assert vd.detect(WAV).verdict == "machine"
    audio = pcm()
    with vd.stream(encoding="pcm16") as call:
        for at in range(0, len(audio), 320):
            call.send(audio[at : at + 320])
    assert call.verdict(timeout=10).verdict == "machine"


def test_a_recorded_greeting_is_a_machine_on_asyncio():
    async def main():
        vd = AsyncVoicemailDetector()
        audio = pcm()
        async with vd.stream(encoding="pcm16") as call:
            for at in range(0, len(audio), 320):
                call.send(audio[at : at + 320])
        return await call.verdict()

    assert asyncio.run(main()).verdict == "machine"
