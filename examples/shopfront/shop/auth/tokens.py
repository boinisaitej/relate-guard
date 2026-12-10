"""HMAC session tokens."""
import hashlib
import hmac

SECRET = b"dev-only"


def sign_token(user_id):
    return user_id + "." + hmac.new(SECRET, user_id.encode(), hashlib.sha256).hexdigest()


def verify_token(token):
    user_id, _, sig = token.partition(".")
    return user_id if hmac.compare_digest(sign_token(user_id), token) else None
