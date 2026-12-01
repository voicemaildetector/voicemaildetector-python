"""python examples/stream_wav.py call.wav

Plays an 8 kHz mono 16-bit WAV as if it were a live call: one 20 ms frame every 20 ms."""

import sys
import time
import wave

from voicemaildetector import VoicemailDetector

with wave.open(sys.argv[1], "rb") as w:
    audio = w.readframes(w.getnframes())

vd = VoicemailDetector()
with vd.stream(encoding="pcm16", on_result=lambda r: print(f"{r.verdict} at {r.at_ms} ms ({r.stage})")) as call:
    for at in range(0, len(audio), 320):
        if call.state == "closed":
            break
        call.send(audio[at : at + 320])
        time.sleep(0.02)
print(call.wait())
