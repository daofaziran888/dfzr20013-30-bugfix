"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    # 允许扁平请求体：部分调用方直接把中文字段放在顶层（而不是包一层 values）。
    model_config = ConfigDict(extra="allow")

    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None

    @model_validator(mode="after")
    def _accept_flat_body(self) -> "EntryPayload":
        if not self.values:
            extras = {
                key: value
                for key, value in self.__pydantic_extra__.items()
                if key not in ("remark",)
            }
            if extras:
                self.values = extras
        return self


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
