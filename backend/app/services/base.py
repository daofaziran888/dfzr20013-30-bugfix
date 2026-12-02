"""模块服务基类：共享查询、登记、动作和统计骨架，业务差异留在各模块文件。

关键约定：必填校验必须区分“未填写”和“明确录入的零”。
数字 ``0`` / 浮点 ``0.0`` / 字符串 ``"0"`` 都是有效的零元金额，
只有 ``None``、空字符串和纯空白字符串才算缺失。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.store import store


def is_blank_value(value: Any) -> bool:
    """判断字段是否未填写。

    ``0`` 与 ``"0"`` 是明确录入的值（零元），不能按 Python falsy 当作缺失；
    否则费用管控提交数字 0 会被误报“缺少实际支出”，而字符 "0" 却能登记。
    """
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def parse_amount(value: Any) -> float | None:
    """把金额类字段归一为 ``float``；空值或无法解析时返回 ``None``。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    for ch in ("￥", "¥", "元", ",", " "):
        text = text.replace(ch, "")
    try:
        return float(text)
    except ValueError:
        return None


def canonical_amount(value: Any) -> Any:
    """金额落库前的形态归一：整额保留为 ``int``（含数字 0），小数保留 ``float``。"""
    amount = parse_amount(value)
    if amount is None:
        return value
    if amount.is_integer():
        return int(amount)
    return amount


def is_zero_amount(value: Any) -> bool:
    """字段是否表达“零元”（数字 0、0.0 或 "0"）。"""
    amount = parse_amount(value)
    return amount is not None and abs(amount) < 1e-9


def clean_text(value: Any) -> str:
    """把任意回执/编号值规整为去空白字符串；结构化回执取其编号。"""
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("编号", "回执编号", "免单回执编号", "receipt_no", "receiptNumber", "no"):
            if value.get(key) is not None and str(value.get(key)).strip():
                return str(value.get(key)).strip()
        return ""
    return str(value).strip()


def pick_value(values: dict[str, Any], *keys: str) -> Any:
    """按别名顺序返回第一个“非空白”的值；数字 0 不会被跳过。"""
    for key in keys:
        if key in values and not is_blank_value(values[key]):
            return values[key]
    return None


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_text() -> str:
    return datetime.now().date().isoformat()


@dataclass
class RegisterOutcome:
    """登记结果：missing 非空表示校验失败；message 可携带幂等合并等业务说明。"""

    entry: dict[str, Any] | None
    missing: list[str] = field(default_factory=list)
    message: str = ""
    duplicated: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class BaseModuleService:
    MODULE = ""
    ENTITY = ""
    LIST_FIELDS: list[str] = []
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER: list[str] = []
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
    ACTION_HOLD = None
    CODE_PREFIX: str | None = None

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(self.MODULE))
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    def default_code(self, next_id: int) -> str:
        prefix = self.CODE_PREFIX or self.MODULE[:4].upper()
        return f"{prefix}-{next_id:04d}"

    def register(self, values: dict[str, Any]) -> RegisterOutcome:
        """路由层登记入口；默认走通用创建骨架，领域模块可覆盖以实现幂等等逻辑。"""
        entry, missing = self.create_entry(values)
        if missing:
            return RegisterOutcome(entry=None, missing=missing)
        return RegisterOutcome(entry=entry, message=f"{self.ENTITY}已登记")

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            return self._create_entry(values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if is_blank_value(values.get(field))
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        if "登记编号" in self.LIST_FIELDS and is_blank_value(entry.get("登记编号")):
            entry["登记编号"] = self.default_code(entry["id"])
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action, remark)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        hold = self.ACTION_HOLD
        if hold and action == hold['action']:
            field = hold['match_field']
            if not entry.get(field):
                return None, f"缺少{field}，无法核验"
            if any(row.get(field) == entry[field] and row['status'] == hold['source_status']
                   for row in store.rows(hold['source'])):
                return None, hold['message']
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        """返回本模块的状态统计与业务对象，供其他模块读取。"""
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }
