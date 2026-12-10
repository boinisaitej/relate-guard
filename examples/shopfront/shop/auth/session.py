"""Login sessions."""
from shop import db
from shop.auth.tokens import sign_token, verify_token


def create_session(user_id):
    token = sign_token(user_id)
    db.execute("sessions", {"user_id": user_id, "token": token})
    return token


def validate_session(token):
    user_id = verify_token(token)
    if not user_id or not db.query("sessions", token=token):
        raise PermissionError("invalid session")
    return user_id
