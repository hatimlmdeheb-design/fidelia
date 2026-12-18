"""Idempotent reference data: permissions, system roles, plans, superadmin."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import rls_scope
from app.core.permissions import PERMISSIONS, SYSTEM_ROLES
from app.models import Permission, Role, RolePermission, User
from app.services.plans import seed_plans


def seed_reference_data(db: Session) -> None:
    with rls_scope(db, bypass=True):
        existing = set(db.scalars(select(Permission.code)).all())
        for code, desc in PERMISSIONS.items():
            if code not in existing:
                db.add(Permission(code=code, description=desc))
            else:
                db.get(Permission, code).description = desc
        db.flush()
        for code, spec in SYSTEM_ROLES.items():
            role = db.scalar(select(Role).where(Role.tenant_id.is_(None), Role.code == code))
            if not role:
                role = Role(code=code, name=spec["name"], is_system=True)
                db.add(role)
                db.flush()
            role.name = spec["name"]
            current = role.permission_codes
            for perm in spec["permissions"] - current:
                role.permissions.append(RolePermission(permission_code=perm))
            for rp in list(role.permissions):
                if rp.permission_code not in spec["permissions"]:
                    role.permissions.remove(rp)
        seed_plans(db)
        db.flush()


def system_role(db: Session, code: str) -> Role:
    role = db.scalar(select(Role).where(Role.tenant_id.is_(None), Role.code == code))
    if not role:
        raise RuntimeError(f"System role {code} missing: run seed")
    return role


def ensure_superadmin(db: Session, email: str, full_name: str, password_hash: str | None) -> User:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if not user:
        user = User(email=email.lower(), full_name=full_name, is_superadmin=True, password_hash=password_hash)
        db.add(user)
    else:
        user.is_superadmin = True
        if password_hash:
            user.password_hash = password_hash
    db.flush()
    return user
