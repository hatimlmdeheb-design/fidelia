import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import AuditLog


@dataclass
class Actor:
    """Who is performing an action (used for audit + ledger)."""

    user_id: uuid.UUID | None = None
    employee_id: uuid.UUID | None = None
    impersonator_user_id: uuid.UUID | None = None
    ip: str | None = None
    user_agent: str | None = None
    source: str = "manual"

    @classmethod
    def system(cls, source: str = "system") -> "Actor":
        return cls(source=source)


def audit(
    db: Session,
    action: str,
    actor: Actor | None,
    tenant_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id=None,
    data: dict | None = None,
) -> None:
    actor = actor or Actor.system()
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor.user_id,
            impersonator_user_id=actor.impersonator_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            data=data or {},
            ip=actor.ip,
            user_agent=(actor.user_agent or "")[:400] or None,
        )
    )
