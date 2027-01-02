"""A push-notification key pair, made on the computer that will use it.

Push identifies a server to the browser makers by this pair, so every copy needs
its own. It used to be made on the supplier's computer and shipped inside the
copy, together with the vault key. A key chosen on the supplier's computer is a
key the supplier's computer could still hold, so a copy now makes both itself
the first time it starts (packaging/runner.py, bundle/setup.py).

Imports nothing from the rest of the app, on purpose: the desktop launcher calls
this before the app's settings exist, and importing anything that reads settings
that early would fix them before the launcher has set them.
"""
from __future__ import annotations

import base64


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def new_pair() -> tuple[str, str]:
    """(public, private): raw P-256, base64url, unpadded.

    The 65-byte uncompressed point for the public half and the 32-byte scalar
    for the private one, which is the shape pywebpush wants.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64(public), _b64(private)


if __name__ == "__main__":
    # bundle/setup.py runs this with the copy's own Python, because the Python
    # that runs setup.py may not have the cryptography package.
    print(*new_pair())
