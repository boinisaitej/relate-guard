import pytest

from shop.auth.session import create_session, validate_session
from shop.auth.tokens import verify_token


def test_session_roundtrip():
    assert validate_session(create_session("u1")) == "u1"


def test_tampered_token_rejected():
    assert verify_token("u1.deadbeef") is None
    with pytest.raises(PermissionError):
        validate_session("u1.deadbeef")
