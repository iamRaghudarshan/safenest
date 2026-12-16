"""Vault encryption (AES-256-GCM) with support for key rotation.

`encrypt` always uses the current key. `decrypt` tries the current key first and
falls back to the legacy key, so rotating VAULT_KEY_HEX never locks users out of
existing items — `reencrypt_legacy_items` (run at startup) moves them across.

TWO FORMATS, AND WHY
  v1 (legacy)  base64(nonce + ciphertext)            no associated data
  v2           "v2:" + base64(nonce + ciphertext)    AAD = owner, row id, field

A v1 ciphertext is valid anywhere: copy one user's `password_enc` into another
user's row — or into a different row of the same user — and it decrypts there
perfectly, because nothing in it says where it belongs. Anyone who can write to
the database (a restored backup, a SQL slip, a bug in an import) can therefore
move a secret to where somebody else will be shown it. v2 binds the ciphertext
to its row with GCM's associated data, so a moved blob fails authentication.

New vault writes are v2 (`encrypt_vault`). v1 is still read, forever — existing
items keep working without a migration and become v2 the next time they are
saved. ":" is not in the base64 alphabet, so the two cannot be confused.
"""
import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings

_KEY = bytes.fromhex(settings.vault_key_hex)
_LEGACY = bytes.fromhex(settings.vault_key_legacy_hex) if settings.vault_key_legacy_hex else None

V2 = "v2:"


def vault_aad(user_id, item_id, field: str = "password") -> bytes:
    """What a v2 vault ciphertext is bound to: its owner, its row and its column."""
    return f"safenest-vault:{int(user_id)}:{int(item_id)}:{field}".encode()


def encrypt(plain: str) -> str:
    """AES-256-GCM → base64(nonce + ciphertext), using the current key (v1).

    Still used for values that are not vault rows (TOTP secret, mail password).
    Vault items use encrypt_vault."""
    nonce = os.urandom(12)
    ct = AESGCM(_KEY).encrypt(nonce, plain.encode(), None)
    return base64.b64encode(nonce + ct).decode()


def encrypt_vault(plain: str, user_id, item_id, field: str = "password") -> str:
    """v2: bound to (user_id, item_id, field). The row must already have its id."""
    nonce = os.urandom(12)
    ct = AESGCM(_KEY).encrypt(nonce, str(plain).encode(), vault_aad(user_id, item_id, field))
    return V2 + base64.b64encode(nonce + ct).decode()


def encrypt_with(key_hex: str, plain: str) -> str:
    """Encrypt under a caller-supplied key rather than this server's.

    Used when building a personal export: the copy gets a brand-new vault key, so
    the shared key that protects everyone else's secrets never leaves this machine.
    Written as v1 so the export opens on a copy of any version.
    """
    nonce = os.urandom(12)
    ct = AESGCM(bytes.fromhex(key_hex)).encrypt(nonce, plain.encode(), None)
    return base64.b64encode(nonce + ct).decode()


def _decrypt_with(key: bytes, token: str, aad: bytes | None = None) -> str:
    if token.startswith(V2):
        if aad is None:
            # A bound ciphertext read without saying which row it belongs to.
            # Refusing is the point: decrypting it unbound would undo the binding.
            raise ValueError("v2 ciphertext needs its row binding to decrypt")
        raw = base64.b64decode(token[len(V2):])
        return AESGCM(key).decrypt(raw[:12], raw[12:], aad).decode()
    raw = base64.b64decode(token)
    nonce, ct = raw[:12], raw[12:]
    return AESGCM(key).decrypt(nonce, ct, None).decode()


def decrypt(token: str, aad: bytes | None = None) -> str:
    """Decrypt with the current key, falling back to the legacy key mid-rotation.

    `aad` is required for a v2 token and ignored for a v1 one."""
    try:
        return _decrypt_with(_KEY, token, aad)
    except (InvalidTag, ValueError):
        if _LEGACY is None:
            raise
        return _decrypt_with(_LEGACY, token, aad)


def decrypt_vault(token: str, user_id, item_id, field: str = "password") -> str:
    """Read a vault field in either format."""
    return decrypt(token, vault_aad(user_id, item_id, field))


def needs_rotation(token: str, aad: bytes | None = None) -> bool:
    """True when `token` is readable only with the legacy key."""
    if _LEGACY is None or not token:
        return False
    try:
        _decrypt_with(_KEY, token, aad)
        return False
    except (InvalidTag, ValueError):
        try:
            _decrypt_with(_LEGACY, token, aad)
            return True
        except Exception:
            return False  # unreadable by either key — leave it alone


def _reencrypt_v1_column(db, model_name: str, field: str) -> int:
    """Move one v1-encrypted column from the legacy key to the current one."""
    from sqlalchemy.exc import SQLAlchemyError
    from . import models
    model = getattr(models, model_name)
    col = getattr(model, field)
    moved = 0
    try:
        rows = db.query(model.id, col).filter(col.isnot(None), col != "").all()
        for rid, token in rows:
            if needs_rotation(token):
                plain = _decrypt_with(_LEGACY, token)
                db.query(model).filter(model.id == rid).update(
                    {col: encrypt(plain)}, synchronize_session=False)
                moved += 1
    except SQLAlchemyError:
        db.rollback()          # column not migrated yet on this database: nothing to move
        return 0
    return moved


def _encrypt_column_at_rest(db, model_name: str, field: str) -> int:
    """Bring an EncryptedText column up to date: plain text from before the
    column was encrypted, or ciphertext under the legacy vault key, is written
    again under the current key. Reads the RAW stored value, since the column
    type would hand back the decrypted one and hide which case a row is in."""
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm.attributes import flag_modified
    from . import models
    model = getattr(models, model_name)
    table = model.__tablename__
    moved = 0
    try:
        rows = db.execute(text(f"SELECT id, {field} FROM {table} "
                               f"WHERE {field} IS NOT NULL AND {field} != ''")).all()
        for rid, raw in rows:
            if raw.startswith(models.ENC_PREFIX):
                if not needs_rotation(raw[len(models.ENC_PREFIX):]):
                    continue
                plain = _decrypt_with(_LEGACY, raw[len(models.ENC_PREFIX):])
            else:
                plain = raw
            obj = db.get(model, rid)
            setattr(obj, field, plain)
            flag_modified(obj, field)          # same value as loaded: force the write
            moved += 1
    except SQLAlchemyError:
        db.rollback()          # table or column not there yet on this database
        return 0
    return moved


def reencrypt_legacy_items(db) -> int:
    """Re-encrypt every vault secret still under the legacy key. Idempotent;
    returns how many rows were moved. Rows readable by neither key are skipped.
    Moved rows are written as v2, bound to their row."""
    # Plain-text tunnel tokens are encrypted on the first start after upgrading,
    # whether or not a key rotation is under way.
    moved = (_encrypt_column_at_rest(db, "Hosting", "tunnel_token")
             + _encrypt_column_at_rest(db, "License", "tunnel_token"))
    if _LEGACY is None:
        if moved:
            db.commit()
        return moved
    from .models import VaultItem

    for row in db.query(VaultItem).all():
        for field, name in (("password_enc", "password"), ("notes_enc", "notes")):
            token = getattr(row, field)
            aad = vault_aad(row.user_id, row.id, name)
            if token and needs_rotation(token, aad):
                plain = _decrypt_with(_LEGACY, token, aad)
                setattr(row, field, encrypt_vault(plain, row.user_id, row.id, name))
                moved += 1
    # The vault key also protects two things that are not vault rows: every
    # authenticator-app secret and the mail server's password. Left behind,
    # they became unreadable the moment VAULT_KEY_LEGACY_HEX was deleted -- the
    # startup message said it was safe to -- which locked every 2FA user out
    # and stopped all mail. They are v1 (no row binding) and stay v1.
    moved += _reencrypt_v1_column(db, "User", "totp_secret_enc")
    moved += _reencrypt_v1_column(db, "MailSettings", "password_enc")
    if moved:
        db.commit()
    return moved
