"""Python client for the Voicemail Detector API: answering machine detection for live calls and recordings."""

from ._async import AsyncStream, AsyncVoicemailDetector
from ._common import (
    DEFAULT_API_URL,
    MAX_FILE_BYTES,
    MAX_FRAME_BYTES,
    SAMPLE_RATES,
    VERSION,
    DetectResult,
    Encoding,
    Result,
    SampleRate,
    Stage,
    StreamEnd,
    Verdict,
    VoicemailDetectorError,
)
from ._sync import Stream, VoicemailDetector
from ._webhook import SIGNATURE_HEADER, verify_webhook

__version__ = VERSION
__all__ = [
    "AsyncStream",
    "AsyncVoicemailDetector",
    "DEFAULT_API_URL",
    "DetectResult",
    "Encoding",
    "MAX_FILE_BYTES",
    "MAX_FRAME_BYTES",
    "SAMPLE_RATES",
    "SIGNATURE_HEADER",
    "Result",
    "SampleRate",
    "Stage",
    "Stream",
    "StreamEnd",
    "VERSION",
    "Verdict",
    "VoicemailDetector",
    "VoicemailDetectorError",
    "verify_webhook",
]
