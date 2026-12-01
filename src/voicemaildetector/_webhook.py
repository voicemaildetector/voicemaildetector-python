from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from typing import Optional, Union

SIGNATURE_HEADER = "X-VD-Signature"

_T = re.compile(r"(?:^|,)\s*t=(\d+)")
_V1 = re.compile(r"(?:^|,)\s*v1=([0-9a-f]{64})")


def verify_webhook(
    body: Union[bytes, str],
    header: Optional[str],
    api_key: Optional[str] = None,
    *,
    tolerance: int = 300,
    now: Optional[float] = None,
) -> bool:
    """Checks that a webhook came from Voicemail Detector.

    The X-VD-Signature header is an HMAC-SHA256 of "<t>.<raw body>" with your API key (default:
    VD_API_KEY). Pass the body exactly as it arrived, before any parsing. Webhooks older than
    ``tolerance`` seconds are refused.
    """
    key = api_key or os.environ.get("VD_API_KEY")
    if not key or not header:
        return False
    t, v1 = _T.search(header), _V1.search(header)
    if not t or not v1:
        return False
    if abs((time.time() if now is None else now) - int(t.group(1))) > tolerance:
        return False
    raw = body.encode() if isinstance(body, str) else bytes(body)
    want = hmac.new(key.encode(), t.group(1).encode() + b"." + raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, v1.group(1))
