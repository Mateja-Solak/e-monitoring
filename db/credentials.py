from __future__ import annotations

import base64
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy.orm import Session

from db.engine import get_db_path
from db.models import Credential

KDF_ITERATIONS = 390_000
SALT_FILE_NAME = "credentials.salt"


class MasterPasswordError(Exception):
    """Master lozinka nedostaje ili ne odgovara postojecim sifrovanim podacima."""


def _salt_path() -> Path:
    return get_db_path().parent / SALT_FILE_NAME


def _load_or_create_salt() -> bytes:
    path = _salt_path()
    if path.exists():
        return path.read_bytes()
    salt = secrets.token_bytes(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(salt)
    return salt


def _derive_key(master_password: str) -> bytes:
    if not master_password:
        raise MasterPasswordError("master lozinka ne moze biti prazna")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_load_or_create_salt(),
        iterations=KDF_ITERATIONS,
    )
    return base64.urlsafe_b64encode(kdf.derive(master_password.encode("utf-8")))


def _fernet(master_password: str) -> Fernet:
    return Fernet(_derive_key(master_password))


def set_device_credentials(
    session: Session,
    device_id: int,
    username: str,
    password: str,
    master_password: str,
) -> Credential:
    token = _fernet(master_password).encrypt(password.encode("utf-8"))

    credential = session.query(Credential).filter_by(device_id=device_id).one_or_none()
    if credential is None:
        credential = Credential(device_id=device_id, username=username, encrypted_password=token)
        session.add(credential)
    else:
        credential.username = username
        credential.encrypted_password = token
    session.commit()
    return credential


def get_device_credentials(
    session: Session, device_id: int, master_password: str
) -> tuple[str, str] | None:
    credential = session.query(Credential).filter_by(device_id=device_id).one_or_none()
    if credential is None:
        return None
    try:
        password = _fernet(master_password).decrypt(credential.encrypted_password).decode("utf-8")
    except InvalidToken as exc:
        raise MasterPasswordError("pogresna master lozinka ili osteceni podaci") from exc
    return credential.username, password


def verify_master_password(session: Session, master_password: str) -> bool:
    """True if master_password decrypts the stored credentials (or none are stored yet).

    Checked once when the user enters the master password, so a typo is caught right
    away instead of being cached: otherwise every poll fails with MasterPasswordError and,
    worse, credentials saved meanwhile get encrypted with a different key than the rest.
    """
    if not master_password:
        return False
    credential = session.query(Credential).order_by(Credential.id).first()
    if credential is None:
        return True
    try:
        _fernet(master_password).decrypt(credential.encrypted_password)
    except InvalidToken:
        return False
    return True


def delete_device_credentials(session: Session, device_id: int) -> bool:
    credential = session.query(Credential).filter_by(device_id=device_id).one_or_none()
    if credential is None:
        return False
    session.delete(credential)
    session.commit()
    return True
