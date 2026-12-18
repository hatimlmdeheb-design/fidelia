from app.models.platform import *  # noqa: F401,F403
from app.models.loyalty import *  # noqa: F401,F403
from app.models.engagement import *  # noqa: F401,F403
from app.core.db import Base  # noqa: F401


def tenant_scoped_tables() -> dict[str, str]:
    """{table_name: 'strict' | 'nullable'} for every table that gets an RLS policy."""
    out: dict[str, str] = {}
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        flag = getattr(cls, "__tenant_scoped__", None)
        if flag:
            out[cls.__tablename__] = "nullable" if flag == "nullable" else "strict"
    return out
