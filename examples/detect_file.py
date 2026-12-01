"""python examples/detect_file.py call.wav

Sends a whole recording and prints the verdict. A WAV carries its own format."""

import sys

from voicemaildetector import VoicemailDetector

vd = VoicemailDetector()
result = vd.detect(sys.argv[1])
print(result.verdict, result.results)
