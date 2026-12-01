import hashlib
import hmac

from conftest import KEY
from voicemaildetector import verify_webhook

BODY = "CallSid=CA1&AnsweredBy=machine_start"
T = 1_800_000_000
HEADER = f"t={T},v1=" + hmac.new(KEY.encode(), f"{T}.{BODY}".encode(), hashlib.sha256).hexdigest()


def test_verify_webhook_accepts_our_signature():
    assert verify_webhook(BODY, HEADER, KEY, now=T + 10)
    assert verify_webhook(BODY.encode(), HEADER, KEY, now=T)


def test_verify_webhook_refuses_the_rest(monkeypatch):
    assert not verify_webhook(BODY + "x", HEADER, KEY, now=T)
    assert not verify_webhook(BODY, HEADER, "vd_other", now=T)
    assert not verify_webhook(BODY, HEADER, KEY, now=T + 301)
    assert not verify_webhook(BODY, None, KEY, now=T)
    assert not verify_webhook(BODY, "t=1,v1=zz", KEY, now=1)
    monkeypatch.delenv("VD_API_KEY", raising=False)
    assert not verify_webhook(BODY, HEADER, now=T)
    monkeypatch.setenv("VD_API_KEY", KEY)
    assert verify_webhook(BODY, HEADER, now=T)
