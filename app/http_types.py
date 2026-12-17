from typing import Annotated

from fastapi import Path as PathParam
from pydantic import BaseModel, BeforeValidator


def integer_path(value: str) -> str:
    # Pydantic's default integer coercion also accepts strings like "1.0".
    if not value.isascii() or not value.isdecimal():
        raise ValueError("Expected a decimal integer ID")
    return value


Id = Annotated[int, PathParam(gt=0, le=2**63 - 1), BeforeValidator(integer_path)]


class Error(BaseModel):
    detail: str
