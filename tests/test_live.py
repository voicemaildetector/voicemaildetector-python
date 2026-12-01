"""Runs against a real API when VD_LIVE_WAV points at a recording of a voicemail greeting (mono
16-bit WAV, at any rate the API takes). Uses VD_API_KEY and, when set, VD_API_URL."""

import asyncio
import os
import wave

import pytest

from voicemaildetector import AsyncVoicemailDetector, VoicemailDetector

WAV = os.environ.get("VD_LIVE_WAV")
pytestmark = pytest.mark.skipif(not WAV, reason="set VD_LIVE_WAV to run against a real API")


def pcm() -> tuple[int, bytes]:
    with wave.open(WAV, "rb") as w:
        return w.getframerate(), w.readframes(w.getnframes())


def test_a_recorded_greeting_is_a_machine():
    vd = VoicemailDetector()
    assert vd.detect(WAV).verdict == "machine"
    rate, audio = pcm()
    frame = rate // 50 * 2
    with vd.stream(encoding="pcm16", sample_rate=rate) as call:
        for at in range(0, len(audio), frame):
            call.send(audio[at : at + frame])
    assert call.verdict(timeout=10).verdict == "machine"


def test_a_recorded_greeting_is_a_machine_on_asyncio():
    async def main():
        vd = AsyncVoicemailDetector()
        rate, audio = pcm()
        frame = rate // 50 * 2
        async with vd.stream(encoding="pcm16", sample_rate=rate) as call:
            for at in range(0, len(audio), frame):
                call.send(audio[at : at + frame])
        return await call.verdict()

    assert asyncio.run(main()).verdict == "machine"
