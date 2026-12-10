from __future__ import annotations

from pathlib import Path

import pytest

from db.credentials import (
    MasterPasswordError,
    delete_device_credentials,
    get_device_credentials,
    set_device_credentials,
)
from db.engine import make_engine, make_session_factory
from db.models import Device
from drivers.ssh import SSHDriver

MASTER_PASSWORD = "master-lozinka"


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _make_device(session) -> int:
    device = Device(host="10.0.0.9")
    session.add(device)
    session.commit()
    return device.id


def test_set_and_get_device_credentials_roundtrip(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        device_id = _make_device(session)
        set_device_credentials(session, device_id, "admin", "s3cret", MASTER_PASSWORD)

    with Session() as session:
        username, password = get_device_credentials(session, device_id, MASTER_PASSWORD)

    assert username == "admin"
    assert password == "s3cret"


def test_password_not_readable_in_sqlite_file(engine, tmp_path):
    Session = make_session_factory(engine)
    with Session() as session:
        device_id = _make_device(session)
        set_device_credentials(session, device_id, "admin", "s3cret", MASTER_PASSWORD)

    raw = (tmp_path / "emonitoring.db").read_bytes()
    assert b"s3cret" not in raw


def test_wrong_master_password_raises_without_leaking_plaintext(engine):
    Session = make_session_factory(engine)
    with Session() as session:
        device_id = _make_device(session)
        set_device_credentials(session, device_id, "admin", "s3cret", MASTER_PASSWORD)

    with Session() as session:
        with pytest.raises(MasterPasswordError) as excinfo:
            get_device_credentials(session, device_id, "pogresna-lozinka")

    assert "s3cret" not in str(excinfo.value)


def test_update_credentials_overwrites_previous_value(engine):
    Session = make_session_factory(engine)
    with Session() as session:
        device_id = _make_device(session)
        set_device_credentials(session, device_id, "admin", "stara", MASTER_PASSWORD)
        set_device_credentials(session, device_id, "admin", "nova", MASTER_PASSWORD)

    with Session() as session:
        _, password = get_device_credentials(session, device_id, MASTER_PASSWORD)

    assert password == "nova"


def test_delete_credentials_removes_them(engine):
    Session = make_session_factory(engine)
    with Session() as session:
        device_id = _make_device(session)
        set_device_credentials(session, device_id, "admin", "s3cret", MASTER_PASSWORD)
        assert delete_device_credentials(session, device_id) is True

    with Session() as session:
        assert get_device_credentials(session, device_id, MASTER_PASSWORD) is None
        assert delete_device_credentials(session, device_id) is False


def test_get_device_credentials_feed_directly_into_ssh_driver(engine):
    Session = make_session_factory(engine)
    with Session() as session:
        device_id = _make_device(session)
        set_device_credentials(session, device_id, "admin", "s3cret", MASTER_PASSWORD)

    with Session() as session:
        username, password = get_device_credentials(session, device_id, MASTER_PASSWORD)

    driver = SSHDriver(host="10.0.0.9", username=username, password=password, timeout=5)
    assert driver.username == "admin"
    assert driver.password == "s3cret"


def test_verify_master_password(engine):
    from db.credentials import verify_master_password

    Session = make_session_factory(engine)
    with Session() as session:
        # Bez sačuvanih kredencijala svaka (neprazna) lozinka je prihvatljiva - prva postavlja ključ.
        assert verify_master_password(session, "bilo-sta") is True
        assert verify_master_password(session, "") is False

        device_id = _make_device(session)
        set_device_credentials(session, device_id, "admin", "cisco", MASTER_PASSWORD)
        assert verify_master_password(session, MASTER_PASSWORD) is True
        assert verify_master_password(session, "pogresna") is False
