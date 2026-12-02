"""跨模块结算轨迹：把免单费用、零元凭据、旧付款与财务待核差额汇总成一份视图。

用于满足“收到免单更正后应能查实际支付和待核差额”“原付款尚待核时
还能查到这笔款在何处处理”的查询要求。只读，不做状态流转。
"""
from __future__ import annotations

from typing import Any

from app.services.base import clean_text, is_zero_amount, parse_amount
from app.services.payment import ARRIVED_STATUS, NOT_DEDUCTED_STATUS, PENDING_STATUS
from app.services.verification import VerificationService
from app.store import store


def _matches_key(row: dict[str, Any], supplier: str, item: str) -> bool:
    return _row_matches_key(row, supplier, item, voucher=False)


def _matches_voucher_key(row: dict[str, Any], supplier: str, item: str) -> bool:
    return _row_matches_key(row, supplier, item, voucher=True)


def _row_matches_key(
    row: dict[str, Any], supplier: str, item: str, *, voucher: bool
) -> bool:
    # 收尾凭据把往来方/项目放在“关联供应商/关联费用项目”，其余台账用“供应商/费用项目”。
    supplier_fields = ("关联供应商", "供应商") if voucher else ("供应商", "关联供应商")
    item_fields = ("关联费用项目", "费用项目") if voucher else ("费用项目", "关联费用项目")
    row_supplier = next((clean_text(row.get(field)) for field in supplier_fields
                         if clean_text(row.get(field))), "")
    row_item = next((clean_text(row.get(field)) for field in item_fields
                     if clean_text(row.get(field))), "")
    if supplier and row_supplier != supplier:
        return False
    if item and row_item != item:
        return False
    return True


def build_settlement_trace(
    *,
    supplier: str | None = None,
    item: str | None = None,
    keyword: str | None = None,
    cost_id: int | None = None,
    payment_id: int | None = None,
) -> dict[str, Any]:
    supplier = clean_text(supplier)
    item = clean_text(item)
    keyword = clean_text(keyword)

    costs = list(store.rows("cost_control"))
    payments = list(store.rows("payment"))
    verifications = list(store.rows("verification"))
    vouchers = list(store.rows("post_wedding"))

    if cost_id is not None:
        costs = [row for row in costs if row.get("id") == cost_id]
    if payment_id is not None:
        payments = [row for row in payments if row.get("id") == payment_id]

    def key_match(row: dict[str, Any]) -> bool:
        if supplier or item:
            return _matches_key(row, supplier, item)
        if keyword:
            haystack = " ".join(
                clean_text(row.get(field))
                for field in ("供应商", "费用项目", "登记编号", "付款编号", "归还事项",
                              "零元结清凭据号", "关联供应商", "关联费用项目")
            )
            return keyword.casefold() in haystack.casefold()
        return True

    def voucher_key_match(row: dict[str, Any]) -> bool:
        if supplier or item:
            return _matches_voucher_key(row, supplier, item)
        return key_match(row)

    matched_costs = [row for row in costs if key_match(row)]
    matched_payments = [row for row in payments if key_match(row)]
    matched_vouchers = [row for row in vouchers if voucher_key_match(row)]

    # 同一供应商+项目的唯一最终核销结果（优先已落核销结果的零元条目）。
    final_cost = None
    for row in matched_costs:
        if isinstance(row.get("核销结果"), dict):
            final_cost = row
            break
    if final_cost is None:
        zero_rows = [row for row in matched_costs if is_zero_amount(row.get("实际支出"))]
        if zero_rows:
            final_cost = sorted(zero_rows, key=lambda r: r.get("id", 0))[-1]
        elif matched_costs:
            final_cost = sorted(matched_costs, key=lambda r: r.get("id", 0))[-1]

    linked_payment = None
    if final_cost is not None:
        cid = final_cost.get("id")
        cno = clean_text(final_cost.get("登记编号"))
        for row in matched_payments:
            if row.get("关联费用id") == cid or clean_text(row.get("关联费用编号")) == cno:
                linked_payment = row
                break
    if linked_payment is None and matched_payments:
        pending = [row for row in matched_payments if row.get("status") == PENDING_STATUS]
        linked_payment = (pending or matched_payments)[-1]

    linked_verification = None
    if linked_payment is not None:
        linked_verification = VerificationService._find_for_payment(verifications, linked_payment)

    linked_voucher = None
    if linked_payment is not None:
        pno = clean_text(linked_payment.get("付款编号"))
        pid = linked_payment.get("id")
        for row in matched_vouchers:
            if row.get("关联付款id") == pid or clean_text(row.get("关联付款编号")) == pno:
                linked_voucher = row
                break
    if linked_voucher is None and final_cost is not None:
        cno = clean_text(final_cost.get("登记编号"))
        cid = final_cost.get("id")
        for row in matched_vouchers:
            if row.get("关联费用id") == cid or clean_text(row.get("关联费用编号")) == cno:
                linked_voucher = row
                break

    difference = _difference_view(final_cost, linked_payment, linked_verification)

    return {
        "query": {"supplier": supplier, "item": item, "keyword": keyword},
        "costs": matched_costs,
        "final_writeoff": final_cost,
        "payments": matched_payments,
        "linked_payment": linked_payment,
        "verifications": [
            row for row in verifications
            if linked_verification is None or row.get("id") == linked_verification.get("id")
            or _matches_key(row, supplier, item)
        ],
        "linked_verification": linked_verification,
        "vouchers": matched_vouchers,
        "linked_voucher": linked_voucher,
        "difference": difference,
        "processing_location": _processing_location(linked_payment, linked_verification),
    }


def _difference_view(
    cost: dict[str, Any] | None,
    payment: dict[str, Any] | None,
    verification: dict[str, Any] | None,
) -> dict[str, Any]:
    settled_free = 0.0
    if cost is not None:
        result = cost.get("核销结果")
        if isinstance(result, dict) and result.get("核销金额") is not None:
            settled_free = parse_amount(result.get("核销金额")) or 0.0
        else:
            settled_free = parse_amount(cost.get("实际支出")) or 0.0

    original = parse_amount(payment.get("金额")) if payment else None
    status = clean_text(payment.get("付款状态") or payment.get("status")) if payment else ""
    if status == ARRIVED_STATUS:
        actual_paid = original or 0.0
        pending_diff = (actual_paid or 0) - settled_free
        state = "已到账：历史付款真实发生，差额待财务追回/抵扣确认"
    elif status == NOT_DEDUCTED_STATUS:
        actual_paid = 0.0
        pending_diff = 0.0 - settled_free
        state = "未扣款：无实际支付，免单更正后差额为 0"
    elif status == PENDING_STATUS:
        actual_paid = None
        pending_diff = original if original is not None else 0.0
        state = "等待复核：到账回执未返回，实际支付待定，先挂待核差额"
    else:
        actual_paid = parse_amount(payment.get("实际支付金额")) if payment else None
        pending_diff = (actual_paid or 0) - settled_free if actual_paid is not None else (original or 0)
        state = "付款状态未明"

    ver_status = clean_text(verification.get("status")) if verification else ""
    return {
        "供应商": clean_text(cost.get("供应商")) if cost else (clean_text(payment.get("供应商")) if payment else ""),
        "费用项目": clean_text(cost.get("费用项目")) if cost else (clean_text(payment.get("费用项目")) if payment else ""),
        "免单核销金额": _num(settled_free),
        "原付款请求金额": _num(original),
        "付款状态": status or None,
        "实际支付金额": _num(actual_paid),
        "待核差额": _num(pending_diff),
        "差额状态": ver_status or ("无待核事项" if verification is None else "待核"),
        "待核事项编号": clean_text(verification.get("核验编号")) if verification else None,
        "财务结论": clean_text(verification.get("确认结论")) if verification else None,
        "说明": state,
    }


def _processing_location(payment: dict[str, Any] | None, verification: dict[str, Any] | None) -> dict[str, Any]:
    if payment is None:
        return {"位置": "未找到付款请求", "可处理人": "财务"}
    status = clean_text(payment.get("付款状态") or payment.get("status"))
    if status == PENDING_STATUS:
        return {
            "位置": "财务付款复核窗口（等待到账回执）",
            "付款编号": clean_text(payment.get("付款编号")),
            "当前状态": PENDING_STATUS,
            "下一步": "接收「成功/已到账」或「未扣款」回执",
            "独立待核事项": clean_text(verification.get("核验编号")) if verification else None,
            "可确认差额方": "财务（通过独立待核事项「确认差额」）",
        }
    return {
        "位置": "付款回执已入账，转入财务差额确认",
        "付款编号": clean_text(payment.get("付款编号")),
        "当前状态": status,
        "独立待核事项": clean_text(verification.get("核验编号")) if verification else None,
        "差额确认状态": clean_text(verification.get("status")) if verification else None,
        "可确认差额方": "财务",
    }


def _num(value: float | int | None) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value
