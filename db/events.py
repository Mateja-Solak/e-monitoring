from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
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
    limit: Optional[int] = None,
    after_id: Optional[int] = None,
    up_to_id: Optional[int] = None,
) -> list[Event]:
    """Read events, newest first, optionally filtered by uredjaj/tip/period.

    after_id/up_to_id (events.id, exclusive/inclusive) select events written after a
    previously seen id - used by FE10 notifications to pick up only new events.
    """
    stmt = select(Event).order_by(Event.ts.desc(), Event.id.desc())
    if device_id is not None:
        stmt = stmt.where(Event.device_id == device_id)
    if type is not None:
        stmt = stmt.where(Event.type == type)
    if since is not None:
        stmt = stmt.where(Event.ts >= since)
    if until is not None:
        stmt = stmt.where(Event.ts <= until)
    if after_id is not None:
        stmt = stmt.where(Event.id > after_id)
    if up_to_id is not None:
        stmt = stmt.where(Event.id <= up_to_id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt).all())


def latest_event_id(session: Session) -> Optional[int]:
    """Highest events.id (None if the table is empty); cheap check for new events (FE09)."""
    return session.scalar(select(func.max(Event.id)))
