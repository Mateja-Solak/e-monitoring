from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Event, EventLevel, EventType


def log_event(
    session: Session,
    type: EventType,
    message: str,
    level: EventLevel = EventLevel.INFO,
    device_id: Optional[int] = None,
    interface_id: Optional[int] = None,
) -> Event:
    """Record one event (BE14/BE16 pozivaju ovo umjesto direktnog pisanja u events tabelu)."""
    event = Event(
        device_id=device_id,
        interface_id=interface_id,
        type=type,
        level=level,
        message=message,
    )
    session.add(event)
    session.commit()
    return event


def list_events(
    session: Session,
    device_id: Optional[int] = None,
    type: Optional[EventType] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> list[Event]:
    """Read events, newest first, optionally filtered by uredjaj/tip/period."""
    stmt = select(Event).order_by(Event.ts.desc())
    if device_id is not None:
        stmt = stmt.where(Event.device_id == device_id)
    if type is not None:
        stmt = stmt.where(Event.type == type)
    if since is not None:
        stmt = stmt.where(Event.ts >= since)
    if until is not None:
        stmt = stmt.where(Event.ts <= until)
    return list(session.scalars(stmt).all())
