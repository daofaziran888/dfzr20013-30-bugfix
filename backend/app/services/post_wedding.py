"""善后收尾领域服务：零元结清凭据与结算关闭范围。

“完成结算”在零元凭据场景下：
- 关联并核验实际交付（茶歇验收）与带免单回执的零元费用条目；
- 关闭范围仅限：茶歇交付验收 + 免单零元核销 + 零元结清凭据本身；
- 旧 500 元付款请求若仍在「等待复核」，原样保留在财务付款复核窗口，
  其独立待核事项不被本动作关闭，回执到达后由财务确认差额。
普通金额的收尾记录沿用基类状态流转。
"""
from __future__ import annotations

from typing import Any

from app.services.base import (
    BaseModuleService,
    RegisterOutcome,
    canonical_amount,
    clean_text,
    is_blank_value,
    is_zero_amount,
    now_text,
    parse_amount,
    pick_value,
    today_text,
)
from app.services.cost_control import CostControlService
from app.services.payment import PENDING_STATUS, PaymentService
from app.services.verification import VerificationService
from app.store import store


class PostWeddingService(BaseModuleService):
    MODULE = "post_wedding"
    ENTITY = "收尾记录"
    OPERATION_TERM = "完成结算"
    ACTION_HOLD = None
    CODE_PREFIX = "POST"
    LIST_FIELDS = [
        "归还事项",
        "结算金额",
        "完成日期",
        "确认人员",
        "登记编号",
        "负责人",
        "生效版本",
        "备注说明",
        "凭据类型",
        "零元结清凭据号",
        "关联费用id",
        "关联费用编号",
        "关联供应商",
        "关联费用项目",
        "交付验收",
        "关联付款id",
        "关联付款编号",
        "旧付款金额",
        "旧付款状态",
        "待核事项编号",
        "结算范围",
        "保留待核范围",
    ]
    REQUIRED_FIELDS = ["归还事项", "结算金额", "完成日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"完成结算": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    ALIASES: dict[str, tuple[str, ...]] = {
        "归还事项": ("事项", "收尾事项", "归还内容", "项目", "matter", "subject"),
        "结算金额": ("金额", "结算额", "结算总额", "settlement_amount", "amount"),
        "完成日期": ("日期", "结算日期", "完成时间", "settlement_date", "date"),
        "确认人员": ("经办人", "结算人", "财务确认人", "confirmer", "owner"),
        "登记编号": ("收尾编号", "结算编号", "post_no", "code"),
        "负责人": ("负责人姓名", "manager"),
        "备注说明": ("备注", "说明", "remark", "note"),
        "凭据类型": ("结清凭据类型", "凭证类型", "结算凭据类型", "voucher_type"),
        "零元结清凭据号": (
            "凭据编号", "结清凭据号", "凭证编号", "结算凭据号", "voucher_no", "settlement_no",
        ),
        "关联费用id": ("费用id", "成本id", "cost_id"),
        "关联费用编号": ("费用编号", "关联支出编号", "支出编号", "cost_no", "cost_ref"),
        "关联供应商": ("供应商", "供应商名称", "supplier", "vendor"),
        "关联费用项目": ("费用项目", "项目名称", "茶歇项目", "item", "item_name"),
        "交付验收": ("验收情况", "交付情况", "验收结果", "交付验收情况", "acceptance"),
        "关联付款id": ("付款id", "payment_id"),
        "关联付款编号": ("付款编号", "付款请求编号", "payment_no", "payment_ref"),
        "旧付款金额": ("原付款金额", "付款金额", "payment_amount"),
        "旧付款状态": ("付款状态", "到账状态", "payment_status"),
        "待核事项编号": ("待核事项", "核验编号", "verification_no"),
    }

    def normalize_values(self, values: dict[str, Any]) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        for canonical, aliases in self.ALIASES.items():
            value = pick_value(values or {}, canonical, *aliases)
            if value is not None:
                normalized[canonical] = value
        return normalized

    def register(self, values: dict[str, Any]) -> RegisterOutcome:
        norm = self.normalize_values(values or {})
        missing = [
            field for field in self.REQUIRED_FIELDS
            if is_blank_value(norm.get(field))
        ]
        if missing:
            return RegisterOutcome(entry=None, missing=missing)

        zero = is_zero_amount(norm.get("结算金额"))
        with store.edit(self.MODULE):
            entry, _ = self._create_entry(norm)
            assert entry is not None
            entry["结算金额"] = canonical_amount(norm.get("结算金额"))
            if is_blank_value(entry.get("完成日期")):
                entry["完成日期"] = today_text()
            if zero:
                entry["凭据类型"] = clean_text(norm.get("凭据类型")) or "零元结清凭据"
                if is_blank_value(entry.get("零元结清凭据号")):
                    entry["零元结清凭据号"] = f"ZERO-{entry['id']:04d}"
                if is_blank_value(entry.get("交付验收")):
                    entry["交付验收"] = "茶歇已按约定交付并验收合格，供应商免单，无需付款"
                entry["结算状态"] = "待完成结算"
            else:
                entry["凭据类型"] = clean_text(norm.get("凭据类型")) or "普通结算凭据"
                entry["结算状态"] = "待完成结算"
            return RegisterOutcome(
                entry=dict(entry),
                message=(
                    f"零元结清凭据 {entry.get('零元结清凭据号') or entry.get('登记编号')} 已登记，"
                    "可在结算工作台执行「完成结算」"
                    if zero
                    else f"收尾记录 {entry.get('登记编号')} 已登记"
                ),
            )

    def run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "完成结算":
            return self.complete_zero_settlement(entry_id, remark)
        return super().run_action(entry_id, action, remark)

    # ------------------------------------------------------------------ 零元结算

    def complete_zero_settlement(
        self,
        entry_id: int,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        voucher = store.find(self.MODULE, entry_id)
        if voucher is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if not is_zero_amount(voucher.get("结算金额")):
            # 非零元收尾：沿用标准状态流转。
            return super().run_action(entry_id, "完成结算", remark)

        cost = self._resolve_cost(voucher)
        payment = self._resolve_payment(voucher)
        verification = self._resolve_verification(payment, voucher)

        if cost is None:
            return None, (
                "零元结清凭据缺少关联的免单费用条目：请提供关联费用编号/费用id，"
                "或同一供应商+费用项目的零元茶歇登记，以关联实际交付"
            )
        has_basis = (
            clean_text(cost.get("免单依据"))
            or clean_text(cost.get("免单回执"))
            or any(
                clean_text(ev.get("免单依据")) or clean_text(ev.get("回执编号"))
                for ev in cost.get("回执记录", []) or []
            )
        )
        if not has_basis:
            return None, (
                f"关联费用 {cost.get('登记编号')} 是零元条目但缺少明确免单依据/免单回执，"
                "不能用零元结清凭据完成结算"
            )

        # 1) 关闭零元凭据本身，并写清当次关闭范围与保留范围。
        with store.edit(self.MODULE):
            record = store.find(self.MODULE, entry_id)
            assert record is not None
            record["status"] = "已确认"
            record["pending"] = False
            record["abnormal"] = False
            record["结算金额"] = 0
            record["凭据类型"] = record.get("凭据类型") or "零元结清凭据"
            record["结算状态"] = "零元已结清"
            record["完成时间"] = now_text()
            if remark:
                record["结算备注"] = clean_text(remark)

            closed_scope = [
                {
                    "范围": "茶歇交付验收",
                    "说明": clean_text(record.get("交付验收")) or "茶歇已交付并验收",
                    "关联": clean_text(cost.get("登记编号")),
                },
                {
                    "范围": "供应商免单费用核销",
                    "说明": "供应商更正茶歇为免单，实际支出 0 元，最终核销唯一",
                    "关联": clean_text(cost.get("登记编号")),
                    "核销金额": 0,
                    "触发付款": False,
                },
                {
                    "范围": "零元结清凭据",
                    "说明": f"凭据 {record.get('零元结清凭据号') or record.get('登记编号')} 完成结算",
                    "凭据号": clean_text(record.get("零元结清凭据号") or record.get("登记编号")),
                    "结算金额": 0,
                },
            ]
            retained_scope: list[dict[str, Any]] = []
            if payment is not None:
                pay_amount = parse_amount(payment.get("金额")) or 0
                pay_status = clean_text(payment.get("付款状态") or payment.get("status")) or PENDING_STATUS
                retained_scope.append(
                    {
                        "范围": "旧付款请求结果核验",
                        "编号": clean_text(payment.get("付款编号")),
                        "金额": canonical_amount(payment.get("金额")),
                        "处理位置": "财务付款复核窗口（待核）",
                        "当前状态": pay_status,
                        "原因": "到账回执尚未返回，付款结果不能由零元结算替代或关闭",
                        "独立待核事项": clean_text(
                            verification.get("核验编号") if verification else record.get("待核事项编号")
                        ),
                    }
                )
                record["关联付款编号"] = clean_text(payment.get("付款编号"))
                record["旧付款金额"] = canonical_amount(payment.get("金额"))
                record["旧付款状态"] = pay_status
                if verification is not None:
                    record["待核事项编号"] = clean_text(verification.get("核验编号"))
            record["结算范围"] = closed_scope
            record["保留待核范围"] = retained_scope
            record["结算关闭说明"] = self._closure_message(record, payment, verification)

        # 2) 联动把关联零元费用落为唯一最终核销（若尚未核销），只写一次结果。
        with store.edit("cost_control"):
            cost_record = store.find("cost_control", cost["id"])
            if cost_record is not None and not isinstance(cost_record.get("核销结果"), dict):
                CostControlService().finalize_writeoff(
                    cost_record, remark="零元结清凭据完成结算时联动核销"
                )

        # 3) 确保旧付款的独立待核事项存在（付款经标准登记创建时已存在）。
        if payment is not None and verification is None:
            verification = VerificationService().create_for_payment(payment)
            with store.edit(self.MODULE):
                record = store.find(self.MODULE, entry_id)
                if record is not None:
                    record["待核事项编号"] = verification["核验编号"]

        final_record = store.find(self.MODULE, entry_id) or voucher
        message = self._closure_message(final_record, payment, verification)
        return dict(final_record), message

    # ------------------------------------------------------------------ 关联解析

    def _resolve_cost(self, voucher: dict[str, Any]) -> dict[str, Any] | None:
        cost_id = voucher.get("关联费用id")
        if cost_id is not None:
            try:
                row = store.find("cost_control", int(cost_id))
                if row:
                    return row
            except (TypeError, ValueError):
                pass
        ref = clean_text(voucher.get("关联费用编号"))
        if ref:
            for row in store.rows("cost_control"):
                if clean_text(row.get("登记编号")) == ref or str(row.get("id")) == ref:
                    return row
        supplier = clean_text(voucher.get("关联供应商"))
        item_name = clean_text(voucher.get("关联费用项目"))
        if not supplier or not item_name:
            # 归还事项里通常写明“茶歇”，允许用项目关键词兜底匹配零元条目。
            matter = clean_text(voucher.get("归还事项"))
            if "茶歇" in matter:
                item_name = "茶歇"
        if supplier and item_name:
            candidates = [
                row for row in store.rows("cost_control")
                if clean_text(row.get("费用项目")) == item_name
                and (not supplier or clean_text(row.get("供应商")) == supplier)
            ]
            if candidates:
                zero_rows = [row for row in candidates if is_zero_amount(row.get("实际支出"))]
                pool = zero_rows or candidates
                confirmed = [row for row in pool if row.get("status") == "已确认"]
                return (confirmed or pool)[-1]
        return None

    def _resolve_payment(self, voucher: dict[str, Any]) -> dict[str, Any] | None:
        payment_id = voucher.get("关联付款id")
        if payment_id is not None:
            try:
                row = store.find("payment", int(payment_id))
                if row:
                    return row
            except (TypeError, ValueError):
                pass
        ref = clean_text(voucher.get("关联付款编号"))
        if ref:
            for row in store.rows("payment"):
                if clean_text(row.get("付款编号")) == ref or str(row.get("id")) == ref:
                    return row
        supplier = clean_text(voucher.get("关联供应商"))
        item_name = clean_text(voucher.get("关联费用项目"))
        if not item_name and "茶歇" in clean_text(voucher.get("归还事项")):
            item_name = "茶歇"
        if item_name:
            candidates = [
                row for row in store.rows("payment")
                if clean_text(row.get("费用项目")) == item_name
                and (not supplier or clean_text(row.get("供应商")) == supplier)
            ]
            if candidates:
                pending = [row for row in candidates if row.get("status") == PENDING_STATUS]
                return (pending or candidates)[-1]
        return None

    def _resolve_verification(
        self, payment: dict[str, Any] | None, voucher: dict[str, Any]
    ) -> dict[str, Any] | None:
        ver_ref = clean_text(voucher.get("待核事项编号"))
        rows = store.rows("verification")
        if ver_ref:
            for row in rows:
                if clean_text(row.get("核验编号")) == ver_ref:
                    return row
        if payment is not None:
            return VerificationService._find_for_payment(rows, payment)
        return None

    @staticmethod
    def _closure_message(
        record: dict[str, Any],
        payment: dict[str, Any] | None,
        verification: dict[str, Any] | None,
    ) -> str:
        code = record.get("零元结清凭据号") or record.get("登记编号")
        message = (
            f"零元结清凭据 {code} 已完成结算：当次关闭茶歇交付验收与供应商免单零元核销"
            "（结算 0 元，不触发付款），实际交付与免单回执已关联留痕"
        )
        if payment is not None:
            status = clean_text(payment.get("付款状态") or payment.get("status")) or PENDING_STATUS
            amount = parse_amount(payment.get("金额")) or 0
            ver_code = verification.get("核验编号") if verification else record.get("待核事项编号")
            if status == PENDING_STATUS:
                message += (
                    f"；旧付款 {payment.get('付款编号')}（{amount:g} 元）仍在等待复核窗口，"
                    f"可在付款台账查询处理位置，独立待核事项 {ver_code} 未被本次结算关闭，"
                    "回执到达后由财务确认差额"
                )
            else:
                message += (
                    f"；旧付款 {payment.get('付款编号')} 回执结果为「{status}」，"
                    f"待核差额由独立事项 {ver_code} 由财务确认"
                )
        return message
