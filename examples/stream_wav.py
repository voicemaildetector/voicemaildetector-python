"""python examples/stream_wav.py call.wav

Plays a mono 16-bit WAV, at any rate the API takes, as if it were a live call: one 20 ms frame
every 20 ms."""

import sys
import time
import wave

from voicemaildetector import VoicemailDetector

with wave.open(sys.argv[1], "rb") as w:
    rate = w.getframerate()
    audio = w.readframes(w.getnframes())

frame = rate // 50 * 2
vd = VoicemailDetector()
on_result = lambda r: print(f"{r.verdict} at {r.at_ms} ms ({r.stage})")  # noqa: E731
with vd.stream(encoding="pcm16", sample_rate=rate, on_result=on_result) as call:
    for at in range(0, len(audio), frame):
        if call.state == "closed":
            break
        call.send(audio[at : at + frame])
        time.sleep(0.02)
print(call.wait())
