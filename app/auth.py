"""Role tokens (CH-08). ROLE_TOKENS looks like 'reviewer:r1:token1,administrator:admin1:token2'."""
import hmac
import os


def role_for_token(token):
    """Return (role, user_id) for a known token, else None. Compared in constant time."""
    for entry in os.environ.get("ROLE_TOKENS", "").split(","):
        parts = entry.split(":")
        if len(parts) == 3 and token and parts[2] and hmac.compare_digest(parts[2], token):
            return parts[0], parts[1]
    return None
