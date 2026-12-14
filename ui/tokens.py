"""API tokens for the /v1 proxy: the token model, validation, the access
decision, limiters and usage accounting. Pure logic with no FastAPI imports,
so unittest drives it directly; app.py wires it into the proxy. The design is
docs/specs/2026-12-14-api-tokens-design.md.
"""

import secrets
import time


def new_token(name: str, secret: str | None = None, **fields) -> dict:
    """An unrestricted token; fields (already validated) override the defaults."""
    tok = {
        "id": "tok_" + secrets.token_hex(4),
        "name": name,
        "secret": secret or "sk-vl-" + secrets.token_urlsafe(32),
        "created": int(time.time()),
        "enabled": True,
        "expires": None,
        "tz": "UTC",
        "windows": None,
        "rate_per_min": None,
        "max_concurrent": None,
        "quota": None,
        "note": "",
    }
    tok.update(fields)
    return tok
