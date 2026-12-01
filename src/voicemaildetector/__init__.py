"""Python client for the Voicemail Detector API: answering machine detection for live calls and recordings."""

from ._async import AsyncStream, AsyncVoicemailDetector
from ._common import (
    DEFAULT_API_URL,
    MAX_FILE_BYTES,
    MAX_FRAME_BYTES,
    VERSION,
    DetectResult,
    Encoding,
    Result,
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
    "SIGNATURE_HEADER",
    "Result",
    "Stage",
    "Stream",
    "StreamEnd",
    "VERSION",
    "Verdict",
    "VoicemailDetector",
    "VoicemailDetectorError",
    "verify_webhook",
]
