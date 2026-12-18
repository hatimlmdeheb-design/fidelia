import re
import uuid
from datetime import datetime
from typing import Annotated, Generic, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

T = TypeVar("T")

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _hex(v: str) -> str:
    if not _HEX.match(v):
        raise ValueError("Color inválido, usa formato #RRGGBB")
    return v.upper()


HexColor = Annotated[str, AfterValidator(_hex)]
ShortStr = Annotated[str, Field(min_length=1, max_length=160)]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


class IdOut(BaseModel):
    id: uuid.UUID


class Timestamped(ORM):
    created_at: datetime
