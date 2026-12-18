"""Domain events via a transactional outbox.

`emit` writes events in the caller's transaction. After commit, `kick` asks a worker to drain
the outbox right away; a periodic beat task drains it too, so nothing is lost if the broker is
temporarily down.
"""

import logging
import uuid

from sqlalchemy.orm import Session

from app.models import OutboxEvent

log = logging.getLogger("app.events")


def emit(db: Session, events: list[dict]) -> None:
    for ev in events:
        tid = ev.get("tenant_id")
        db.add(OutboxEvent(tenant_id=uuid.UUID(tid) if tid else None, type=ev["type"], payload=ev))


def kick() -> None:
    from app.worker.tasks import drain_outbox  # lazy import

    try:
        drain_outbox.delay()
    except Exception:
        log.warning("broker unavailable; outbox will be drained by the periodic task")
