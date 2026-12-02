"""免单零元结算工作流路由：把费用管控、付款台账、财务待核与善后收尾串起来。

通用资源路由仍负责 18 个业务模块的标准 CRUD/动作；本路由只补充跨模块
场景接口，并为付款请求 / 待核事项提供与统一契约一致的列表、回执和确认入口。
所有业务判断都在 ``app.services`` 内完成，路由只做参数分派。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.services.cost_control import CostControlService
from app.services.payment import PaymentService
from app.services.post_wedding import PostWeddingService
from app.services.settlement import build_settlement_trace
from app.services.verification import VerificationService
from app.services.base import today_text

router = APIRouter(prefix="/api", tags=["免单结算工作流"])

cost_service = CostControlService()
payment_service = PaymentService()
verification_service = VerificationService()
post_wedding_service = PostWeddingService()


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _page_result(items: list[dict[str, Any]], total: int, page: int, size: int) -> dict[str, Any]:
    return {"items": items, "total": total, "page": page, "size": size}


def _ledger_filters(service: Any, request: Request) -> dict[str, str]:
    return {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }


# ---------------------------------------------------------------- 费用管控：免单回执

@router.post("/cost_control/free-receipt")
async def register_free_receipt(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    outcome = cost_service.register_free_receipt(body)
    if outcome.missing:
        return JSONResponse(
            status_code=200,
            content={"ok": False, "message": f"缺少必填字段：{'、'.join(outcome.missing)}", "entry": None},
        )
    return {
        "ok": True,
        "message": outcome.message,
        "entry": outcome.entry,
        "duplicated": outcome.duplicated,
        **outcome.extra,
    }


# ---------------------------------------------------------------- 跨模块结算轨迹

@router.get("/settlement/trace")
def settlement_trace(
    supplier: str | None = Query(default=None),
    供应商: str | None = Query(default=None),
    item: str | None = Query(default=None),
    费用项目: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    cost_id: int | None = Query(default=None),
    payment_id: int | None = Query(default=None),
) -> dict[str, Any]:
    return build_settlement_trace(
        supplier=supplier or 供应商,
        item=item or 费用项目,
        keyword=keyword,
        cost_id=cost_id,
        payment_id=payment_id,
    )


# ---------------------------------------------------------------- 善后收尾：零元结清（原子编排）

@router.post("/post_wedding/zero-settlement")
async def zero_settlement(request: Request) -> dict[str, Any]:
    body = await _json_body(request)

    cost_spec = body.get("cost") if isinstance(body.get("cost"), dict) else None
    payment_spec = body.get("payment") if isinstance(body.get("payment"), dict) else None
    voucher_spec = body.get("voucher") if isinstance(body.get("voucher"), dict) else None
    receipt_spec = body.get("receipt") if isinstance(body.get("receipt"), dict) else None

    cost_entry = None
    if cost_spec is not None:
        cost_outcome = cost_service.register(cost_spec)
        if cost_outcome.missing:
            return {"ok": False, "stage": "cost",
                    "message": f"免单费用缺少必填字段：{'、'.join(cost_outcome.missing)}"}
        cost_entry = cost_outcome.entry

    payment_entry = None
    if payment_spec is not None:
        payment_outcome = payment_service.register(payment_spec)
        if payment_outcome.missing:
            return {"ok": False, "stage": "payment",
                    "message": f"付款请求缺少必填字段：{'、'.join(payment_outcome.missing)}"}
        payment_entry = payment_outcome.entry

    if voucher_spec is not None:
        voucher_values = dict(voucher_spec)
    else:
        reserved = {"cost", "payment", "voucher", "receipt", "confirm_difference"}
        voucher_values = {k: v for k, v in body.items() if k not in reserved}

    if cost_entry is not None:
        voucher_values.setdefault("关联费用id", cost_entry.get("id"))
        voucher_values.setdefault("关联费用编号", cost_entry.get("登记编号"))
        voucher_values.setdefault("关联供应商", cost_entry.get("供应商"))
        voucher_values.setdefault("关联费用项目", cost_entry.get("费用项目"))
    if payment_entry is not None:
        voucher_values.setdefault("关联付款id", payment_entry.get("id"))
        voucher_values.setdefault("关联付款编号", payment_entry.get("付款编号"))

    voucher_values.setdefault("归还事项", "茶歇交付验收（供应商更正免单，零元赠送）")
    voucher_values.setdefault("结算金额", 0)
    voucher_values.setdefault("完成日期", today_text())

    voucher_outcome = post_wedding_service.register(voucher_values)
    if voucher_outcome.missing or voucher_outcome.entry is None:
        return {"ok": False, "stage": "voucher",
                "message": f"零元结清凭据缺少必填字段：{'、'.join(voucher_outcome.missing)}"}

    voucher, message = post_wedding_service.run_action(
        voucher_outcome.entry["id"], "完成结算"
    )

    receipt_result = None
    if receipt_spec is not None and payment_entry is not None:
        recorded, receipt_message = payment_service.receipt_from_payload(
            payment_entry["id"], receipt_spec
        )
        receipt_result = {"ok": recorded is not None, "message": receipt_message, "payment": recorded}
        payment_entry = recorded or payment_entry

    trace = build_settlement_trace(
        supplier=(voucher_values.get("关联供应商") or (cost_entry or {}).get("供应商")),
        item=(voucher_values.get("关联费用项目") or (cost_entry or {}).get("费用项目")),
    )
    return {
        "ok": voucher is not None,
        "message": message,
        "voucher": voucher,
        "cost": cost_entry,
        "payment": payment_entry,
        "receipt": receipt_result,
        "trace": trace,
    }


# ---------------------------------------------------------------- 付款请求台账

@router.get("/payment")
def list_payments(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    items, total = payment_service.list_entries(
        filters=_ledger_filters(payment_service, request),
        keyword=keyword, status=status, page=page, size=size,
    )
    return _page_result(items, total, page, size)


@router.post("/payment")
async def create_payment(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    outcome = payment_service.create_from_payload(body)
    if outcome.missing:
        return {"ok": False, "message": f"缺少必填字段：{'、'.join(outcome.missing)}", "entry": None}
    return {"ok": True, "message": outcome.message, "entry": outcome.entry, **outcome.extra}


@router.get("/payment/{payment_id}")
def get_payment(payment_id: int) -> dict[str, Any]:
    entry = payment_service.get_entry(payment_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"付款请求 {payment_id} 不存在或已归档")
    return entry


@router.get("/payment/{payment_id}/trace")
def payment_trace(payment_id: int) -> dict[str, Any]:
    if payment_service.get_entry(payment_id) is None:
        raise HTTPException(status_code=404, detail=f"付款请求 {payment_id} 不存在或已归档")
    return build_settlement_trace(payment_id=payment_id)


@router.post("/payment/{payment_id}/receipts")
async def submit_payment_receipt(payment_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    entry, message = payment_service.receipt_from_payload(payment_id, body)
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.post("/payment/{payment_id}/receipt")
async def submit_payment_receipt_alias(payment_id: int, request: Request) -> dict[str, Any]:
    return await submit_payment_receipt(payment_id, request)


@router.post("/payment/{payment_id}/actions")
async def payment_action(payment_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    action = str(body.get("action") or "").strip()
    remark = body.get("remark") or body.get("结论")
    if action in ("发送成功回执", "成功回执", "成功", "已到账", "登记到账回执") or "成功" in action or "到账" in action:
        entry, message = payment_service.record_receipt(payment_id, "成功", note=remark)
    elif "未扣款" in action or "失败" in action:
        entry, message = payment_service.record_receipt(payment_id, "未扣款", note=remark)
    elif body.get("回执结果") or body.get("result"):
        entry, message = payment_service.receipt_from_payload(payment_id, body)
    else:
        return {"ok": False, "message": f"付款台账不支持动作「{action}」，请通过回执接口发送成功/未扣款回执"}
    return {"ok": entry is not None, "message": message, "entry": entry}


# 下划线 / 连字符别名，兼容不同调用方的路径习惯。
@router.get("/payment_requests")
def list_payment_requests(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    return list_payments(request, keyword, status, page, size)


@router.post("/payment_requests")
async def create_payment_request(request: Request) -> dict[str, Any]:
    return await create_payment(request)


@router.post("/payment_requests/{payment_id}/receipts")
async def submit_payment_request_receipt(payment_id: int, request: Request) -> dict[str, Any]:
    return await submit_payment_receipt(payment_id, request)


@router.get("/payment-requests")
def list_payment_requests_dash(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    return list_payments(request, keyword, status, page, size)


@router.post("/payment-requests")
async def create_payment_request_dash(request: Request) -> dict[str, Any]:
    return await create_payment(request)


@router.post("/payment-requests/{payment_id}/receipts")
async def submit_payment_request_receipt_dash(payment_id: int, request: Request) -> dict[str, Any]:
    return await submit_payment_receipt(payment_id, request)


# 复数资源名别名。
@router.get("/payments")
def list_payments_plural(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    return list_payments(request, keyword, status, page, size)


@router.post("/payments")
async def create_payment_plural(request: Request) -> dict[str, Any]:
    return await create_payment(request)


@router.post("/payments/{payment_id}/receipts")
async def submit_payment_receipt_plural(payment_id: int, request: Request) -> dict[str, Any]:
    return await submit_payment_receipt(payment_id, request)


@router.get("/verifications")
def list_verifications_plural(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    return list_verifications(request, keyword, status, page, size)


@router.post("/verifications/{item_id}/confirm")
async def confirm_verification_plural(item_id: int, request: Request) -> dict[str, Any]:
    return await confirm_verification(item_id, request)


@router.post("/verifications/{item_id}/actions")
async def verification_action_plural(item_id: int, request: Request) -> dict[str, Any]:
    return await verification_action(item_id, request)


# ---------------------------------------------------------------- 财务待核事项

@router.get("/verification")
def list_verifications(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    items, total = verification_service.list_entries(
        filters=_ledger_filters(verification_service, request),
        keyword=keyword, status=status, page=page, size=size,
    )
    return _page_result(items, total, page, size)


@router.get("/verification/{item_id}")
def get_verification(item_id: int) -> dict[str, Any]:
    entry = verification_service.get_entry(item_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"待核事项 {item_id} 不存在或已归档")
    return entry


@router.post("/verification/{item_id}/confirm")
async def confirm_verification(item_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    conclusion = body.get("conclusion") or body.get("结论") or body.get("remark")
    confirmer = body.get("confirmer") or body.get("确认人员")
    entry, message = verification_service.confirm_difference(
        item_id,
        conclusion=str(conclusion) if conclusion is not None else None,
        confirmer=str(confirmer) if confirmer is not None else None,
    )
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.post("/verification/{item_id}/actions")
async def verification_action(item_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    action = str(body.get("action") or "").strip()
    remark = body.get("remark") or body.get("结论")
    entry, message = verification_service.run_action(
        item_id, action, str(remark) if remark is not None else None
    )
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.get("/verification_items")
def list_verification_items(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    return list_verifications(request, keyword, status, page, size)


@router.post("/verification_items/{item_id}/confirm")
async def confirm_verification_item(item_id: int, request: Request) -> dict[str, Any]:
    return await confirm_verification(item_id, request)
