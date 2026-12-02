"""付款请求台账：旧 500 元付款在到账回执返回前保持「等待复核」。

回执分两种独立结果：
- 成功（已到账）：实际支付 = 付款金额，历史付款真实发生，不可改成未付，
  免单更正后形成待核差额（需追回或抵扣）；
- 未扣款：实际支付 = 0，付款请求以「未扣款」独立结案，差额为 0。

无论哪种回执，都只更新付款结果与财务待核事项，不与零元结清互相覆盖。
"""
from __future__ import annotations

from typing import Any

from app.services.base import (
    BaseModuleService,
    RegisterOutcome,
    canonical_amount,
    clean_text,
    is_blank_value,
    now_text,
    parse_amount,
    pick_value,
)
from app.services.verification import VerificationService
from app.store import store

# 回执文案 -> 统一付款结果
RECEIPT_OUTCOMES: dict[str, str] = {
    "成功": "已到账",
    "成功回执": "已到账",
    "到账": "已到账",
    "已到账": "已到账",
    "到账成功": "已到账",
    "付款成功": "已到账",
    "回执成功": "已到账",
    "success": "已到账",
    "succeeded": "已到账",
    "paid": "已到账",
    "arrived": "已到账",
    "received": "已到账",
    "未扣款": "未扣款",
    "未扣": "未扣款",
    "未扣账": "未扣款",
    "扣款失败": "未扣款",
    "付款失败": "未扣款",
    "失败": "未扣款",
    "回执失败": "未扣款",
    "not_deducted": "未扣款",
    "notdeducted": "未扣款",
    "deduction_failed": "未扣款",
    "failed": "未扣款",
    "failure": "未扣款",
}

PENDING_STATUS = "等待复核"
ARRIVED_STATUS = "已到账"
NOT_DEDUCTED_STATUS = "未扣款"


def normalize_receipt_result(raw: Any) -> str | None:
    """把各种回执表述归一为「已到账」或「未扣款」。"""
    text = clean_text(raw)
    if not text:
        return None
    if text in RECEIPT_OUTCOMES:
        return RECEIPT_OUTCOMES[text]
    lowered = text.lower().replace(" ", "_")
    return RECEIPT_OUTCOMES.get(lowered)


class PaymentService(BaseModuleService):
    MODULE = "payment"
    ENTITY = "付款请求"
    CODE_PREFIX = "PAY"
    LIST_FIELDS = [
        "付款编号",
        "供应商",
        "费用项目",
        "金额",
        "付款方",
        "收款方",
        "付款状态",
        "到账结果",
        "实际支付金额",
        "免单核销金额",
        "待核差额",
        "差额状态",
        "关联费用id",
        "关联费用编号",
        "关联收尾编号",
        "待核事项id",
        "待核事项编号",
        "回执记录",
        "备注说明",
    ]
    REQUIRED_FIELDS = ["供应商", "费用项目", "金额"]
    STATUS_ORDER = [PENDING_STATUS, ARRIVED_STATUS, NOT_DEDUCTED_STATUS, "已关闭"]
    ACTION_RULES: dict[str, str] = {}

    ALIASES: dict[str, tuple[str, ...]] = {
        "付款编号": ("付款请求编号", "请求编号", "付款单号", "payment_no", "payment_code", "code"),
        "供应商": ("供应商名称", "供应商名", "supplier", "supplier_name", "vendor", "vendor_name"),
        "费用项目": ("费用名称", "项目名称", "费用项", "项目", "item", "item_name"),
        "金额": ("付款金额", "原付款金额", "请求金额", "金额元", "amount", "payment_amount", "total"),
        "付款方": ("付款人", "付款单位", "payer", "payer_name"),
        "收款方": ("收款人", "收款单位", "payee", "payee_name"),
        "关联费用id": ("费用id", "成本id", "cost_id", "expense_id"),
        "关联费用编号": ("费用编号", "支出编号", "cost_no", "cost_ref", "expense_no"),
        "关联收尾编号": ("收尾编号", "结算编号", "结清凭据号", "post_no", "voucher_no"),
        "备注说明": ("备注", "说明", "remark", "note"),
    }

    def normalize_values(self, values: dict[str, Any]) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        for canonical, aliases in self.ALIASES.items():
            value = pick_value(values or {}, canonical, *aliases)
            if value is not None:
                normalized[canonical] = value
        # 兼容直接放在 values 里的结构化回执等扩展键
        for key in ("回执结果", "result", "receipt"):
            if key in (values or {}):
                normalized[key] = values[key]
        return normalized

    def register(self, values: dict[str, Any]) -> RegisterOutcome:
        """创建付款请求：出生即在「等待复核」窗口，并挂一个独立待核事项。"""
        norm = self.normalize_values(values or {})
        missing = [
            field for field in self.REQUIRED_FIELDS
            if is_blank_value(norm.get(field))
        ]
        if missing:
            return RegisterOutcome(entry=None, missing=missing)

        amount = canonical_amount(norm.get("金额"))
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            payment_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            entry: dict[str, Any] = {"id": payment_id}
            entry.update({field: norm.get(field) for field in self.LIST_FIELDS})
            entry["付款编号"] = clean_text(norm.get("付款编号")) or f"PAY-{payment_id:04d}"
            entry["供应商"] = clean_text(norm.get("供应商"))
            entry["费用项目"] = clean_text(norm.get("费用项目"))
            entry["金额"] = amount
            entry["金额数值"] = parse_amount(norm.get("金额"))
            entry["付款方"] = clean_text(norm.get("付款方")) or "新人财务"
            entry["收款方"] = clean_text(norm.get("收款方")) or entry["供应商"]
            entry["status"] = PENDING_STATUS
            entry["付款状态"] = PENDING_STATUS
            entry["到账结果"] = None
            entry["pending"] = True
            entry["abnormal"] = False
            entry["实际支付金额"] = None
            entry["免单核销金额"] = 0
            entry["待核差额"] = parse_amount(amount) or 0
            entry["差额状态"] = "待回执"
            entry["回执记录"] = []
            entry["创建时间"] = now_text()
            rows.append(entry)

        verification = VerificationService().create_for_payment(entry)
        with store.edit(self.MODULE):
            current = store.find(self.MODULE, payment_id)
            if current is not None:
                current["待核事项id"] = verification["id"]
                current["待核事项编号"] = verification["核验编号"]
        final_entry = store.find(self.MODULE, payment_id) or entry
        return RegisterOutcome(
            entry=final_entry,
            message=(
                f"付款请求 {final_entry['付款编号']} 已提交（{_money_text(amount)} 元），"
                f"留在「{PENDING_STATUS}」复核窗口；到账回执返回前不改变付款结果，"
                f"财务待核事项 {verification['核验编号']} 独立跟踪"
            ),
            extra={"verification": verification},
        )

    def create_from_payload(self, payload: Any) -> RegisterOutcome:
        values = _unwrap_values(payload)
        return self.register(values)

    def linked_settled_amount(self, payment: dict[str, Any]) -> float:
        """找到该付款对应免单费用的最终核销金额（免单茶歇为 0）。"""
        cost = self._resolve_cost(payment)
        if cost is None:
            return 0.0
        result = cost.get("核销结果")
        if isinstance(result, dict) and result.get("核销金额") is not None:
            return parse_amount(result.get("核销金额")) or 0.0
        return parse_amount(cost.get("实际支出")) or 0.0

    def _resolve_cost(self, payment: dict[str, Any]) -> dict[str, Any] | None:
        cost_id = payment.get("关联费用id")
        if cost_id is not None:
            try:
                row = store.find("cost_control", int(cost_id))
                if row:
                    return row
            except (TypeError, ValueError):
                pass
        ref = clean_text(payment.get("关联费用编号"))
        if ref:
            for row in store.rows("cost_control"):
                if clean_text(row.get("登记编号")) == ref or str(row.get("id")) == ref:
                    return row
        supplier = clean_text(payment.get("供应商"))
        item_name = clean_text(payment.get("费用项目"))
        if supplier and item_name:
            candidates = [
                row for row in store.rows("cost_control")
                if clean_text(row.get("供应商")) == supplier
                and clean_text(row.get("费用项目")) == item_name
            ]
            if candidates:
                confirmed = [row for row in candidates if row.get("status") == "已确认"]
                return (confirmed or candidates)[-1]
        return None

    def record_receipt(
        self,
        payment_id: int,
        result: Any,
        receipt_no: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        outcome = normalize_receipt_result(result)
        if outcome is None:
            return None, (
                f"无法识别的回执结果「{clean_text(result)}」；"
                "请发送「成功/已到账」或「未扣款」两种回执之一"
            )
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, payment_id)
            if entry is None:
                return None, f"付款请求 {payment_id} 不存在或已归档"
            events = entry.setdefault("回执记录", [])
            number = clean_text(receipt_no) or f"RCP-{len(events) + 1:03d}"
            # 同一回执编号重发：不重复落事件、不改变结果。
            if receipt_no and any(clean_text(ev.get("回执编号")) == number for ev in events):
                return dict(entry), (
                    f"回执 {number} 已登记过，付款 {entry.get('付款编号')} 结果保持"
                    f"「{entry.get('付款状态')}」，未重复入账"
                )
            events.append(
                {
                    "回执结果": clean_text(result),
                    "到账状态": outcome,
                    "回执编号": number,
                    "说明": clean_text(note),
                    "接收时间": now_text(),
                }
            )
            amount = parse_amount(entry.get("金额")) or 0.0
            settled = self.linked_settled_amount(entry)
            actual_paid = amount if outcome == ARRIVED_STATUS else 0.0
            difference = actual_paid - settled
            entry["到账结果"] = outcome
            entry["付款状态"] = outcome
            entry["status"] = outcome
            entry["pending"] = False
            entry["abnormal"] = False
            entry["实际支付金额"] = canonical_amount(actual_paid)
            entry["免单核销金额"] = canonical_amount(settled)
            entry["待核差额"] = canonical_amount(difference)
            entry["差额状态"] = "待财务确认"
            payment_snapshot = dict(entry)

        verification = VerificationService().sync_from_receipt(
            payment_snapshot, outcome, actual_paid, difference
        )
        entry = store.find(self.MODULE, payment_id) or payment_snapshot
        if outcome == ARRIVED_STATUS:
            message = (
                f"成功回执已入账：付款 {entry.get('付款编号')} 状态「已到账」，"
                f"实际支付 {_money_text(actual_paid)} 元（历史付款真实到账，不可改为未付）；"
                f"免单核销 {_money_text(settled)} 元，待核差额 {_money_text(difference)} 元；"
                f"待核事项 {verification.get('核验编号') if verification else ''} "
                "保留独立，由财务确认差额"
            )
        else:
            message = (
                f"未扣款回执已入账：付款 {entry.get('付款编号')} 状态「未扣款」，"
                f"实际支付 {_money_text(actual_paid)} 元；免单核销 {_money_text(settled)} 元，"
                f"待核差额 {_money_text(difference)} 元；"
                f"待核事项 {verification.get('核验编号') if verification else ''} "
                "可由财务确认后结清"
            )
        return dict(entry), message

    def receipt_from_payload(
        self, payment_id: int, payload: Any
    ) -> tuple[dict[str, Any] | None, str]:
        body = _unwrap_values(payload)
        result = pick_value(
            body,
            "回执结果", "结果", "到账结果", "回执状态", "状态", "result", "status", "outcome",
        )
        receipt_no = pick_value(
            body, "回执编号", "回执号", "凭证编号", "receipt_no", "receipt_number", "no",
        )
        note = pick_value(body, "备注", "说明", "note", "remark")
        return self.record_receipt(
            payment_id, result,
            receipt_no=clean_text(receipt_no) or None,
            note=clean_text(note) or None,
        )


def _unwrap_values(payload: Any) -> dict[str, Any]:
    """兼容 ``{"values": {...}}`` 包装与扁平请求体。"""
    if isinstance(payload, dict):
        values = payload.get("values")
        if isinstance(values, dict) and values:
            return values
        return payload
    return {}


def _money_text(value: float | int | str | None) -> str:
    amount = parse_amount(value)
    if amount is None:
        return str(value if value is not None else 0)
    if amount.is_integer():
        return f"{int(amount)}"
    return f"{amount:g}"
