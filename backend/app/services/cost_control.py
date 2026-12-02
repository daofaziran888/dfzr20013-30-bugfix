"""费用管控领域服务：数字零免单入账、免单依据留存、回执幂等与唯一核销。

业务规则：
1. 数字 ``0`` / 字符串 ``"0"`` 都是有效实际支出；空值才是“未填支出”
   （基类必填校验已按此区分，修复 ``0 or ""`` 把数字零误判为缺失的缺陷）。
2. 零元条目必须保留明确的免单依据（免单回执编号或供应商赠送说明），
   依据缺失时不允许执行最终核销。
3. 零元核销不产生任何付款动作（``付款触发=False``）。
4. 同一供应商 + 同一费用项目只有一笔最终核销结果；免单回执重发按
   「回执编号 / 供应商+费用项目」并入既有记录，只追加回执事件，
   绝不新增已结清行。
"""
from __future__ import annotations

from typing import Any

from app.services.base import (
    BaseModuleService,
    RegisterOutcome,
    clean_text,
    is_blank_value,
    is_zero_amount,
    now_text,
    parse_amount,
    pick_value,
)
from app.store import store


class CostControlService(BaseModuleService):
    MODULE = "cost_control"
    ENTITY = "支出记录"
    OPERATION_TERM = "核销支出"
    ACTION_HOLD = None
    CODE_PREFIX = "COST"
    LIST_FIELDS = [
        "费用项目",
        "预算额度",
        "实际支出",
        "差额分析",
        "供应商",
        "免单依据",
        "免单回执",
        "登记编号",
        "负责人",
        "生效版本",
        "备注说明",
    ]
    REQUIRED_FIELDS = ["费用项目", "预算额度", "实际支出"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"核销支出": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    ALIASES: dict[str, tuple[str, ...]] = {
        "费用项目": (
            "费用名称", "项目名称", "费用项", "项目", "费用", "item", "item_name", "expense_item",
        ),
        "预算额度": ("预算", "预算金额", "预算额", "budget", "budget_amount"),
        "实际支出": (
            "实际金额", "实付金额", "实付", "支出金额", "实际支付", "actual", "actual_amount",
            "amount", "paid_amount",
        ),
        "差额分析": ("差额", "差额说明", "差异分析", "差额分析说明", "variance", "difference"),
        "供应商": (
            "供应商名称", "供应商名", "供货方", "supplier", "supplier_name", "vendor", "vendor_name",
        ),
        "免单依据": (
            "免单说明", "赠送依据", "减免依据", "免单原因", "供应商赠送说明",
            "free_basis", "comp_reason", "basis", "free_reason",
        ),
        "免单回执": (
            "免单回执编号", "回执编号", "免单单号", "免单凭证号", "免单确认号",
            "free_receipt", "receipt_no", "receipt_number", "comp_receipt", "free_order_no",
        ),
        "登记编号": ("支出编号", "费用编号", "cost_no", "cost_code", "code"),
        "负责人": ("经办人", "负责人姓名", "owner", "manager"),
        "生效版本": ("版本", "version", "effective_version"),
        "备注说明": ("备注", "说明", "remark", "note"),
    }

    # ------------------------------------------------------------------ 入参规整

    def normalize_values(self, values: dict[str, Any]) -> dict[str, Any]:
        """把各种键名/包装归一到规范中文字段；数字 0 原样保留。"""
        values = values or {}
        normalized: dict[str, Any] = {}
        for canonical, aliases in self.ALIASES.items():
            value = pick_value(values, canonical, *aliases)
            if value is None:
                continue
            if canonical == "免单回执" and isinstance(value, dict):
                normalized[canonical] = clean_text(value)
                detail = dict(value)
                if detail:
                    normalized["免单回执详情"] = detail
            else:
                normalized[canonical] = value
        # 透传业务扩展字段（如结构化交付信息），落库时保留在行内。
        for key in ("交付验收", "验收情况", "结算方式", "单据类型"):
            if key in values and not is_blank_value(values[key]):
                normalized[key] = values[key]
        return normalized

    def register(self, values: dict[str, Any]) -> RegisterOutcome:
        """登记支出；零元免单场景执行回执幂等合并。"""
        norm = self.normalize_values(values or {})
        missing = [
            field for field in self.REQUIRED_FIELDS
            if is_blank_value(norm.get(field))
        ]
        if missing:
            return RegisterOutcome(entry=None, missing=missing)

        supplier = clean_text(norm.get("供应商"))
        item_name = clean_text(norm.get("费用项目"))
        receipt_no = clean_text(norm.get("免单回执"))
        basis = clean_text(norm.get("免单依据"))
        actual_raw = norm.get("实际支出")
        zero = is_zero_amount(actual_raw)
        has_evidence = bool(basis or receipt_no or norm.get("免单回执详情"))

        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            target = self._find_receipt_target(rows, supplier, item_name, receipt_no)
            if target is not None:
                self._merge_receipt(target, norm, receipt_no, basis)
                return RegisterOutcome(
                    entry=dict(target),
                    message=(
                        f"免单回执重发已并入 {target.get('登记编号')}：同一供应商同一费用项目"
                        "仅保留一笔最终核销结果，未新增已结清行"
                    ),
                    duplicated=True,
                    extra={"merged": True, "canonical_id": target["id"]},
                )

            entry, _missing = self._create_entry(norm)
            assert entry is not None
            # _create_entry 已按 LIST_FIELDS 拷贝规范字段并生成登记编号。
            entry["供应商"] = supplier
            entry["费用项目"] = item_name
            entry["金额类型"] = "免单零元" if zero else (
                "正常金额" if parse_amount(actual_raw) is not None else "未填金额"
            )
            entry["免单状态"] = (
                "依据齐全" if has_evidence else ("零元待补依据" if zero else "非免单")
            )
            entry["付款触发"] = False if zero else bool(entry.get("付款触发", False))
            entry["核销结果"] = None
            entry["回执记录"] = [
                self._receipt_event(receipt_no, basis, norm.get("免单回执详情"), "免单回执随登记提交")
            ] if has_evidence else []
            if zero and not clean_text(entry.get("差额分析")):
                entry["差额分析"] = "实际支出0元：供应商更正为免单，按免单零元核销，不触发付款"
            if zero and has_evidence:
                # 带免单回执的零元登记即具备最终核销证据，但状态流转仍由核销动作/
                # 收尾结算统一落定，保证“最终核销结果”只有一处写入。
                entry["免单依据"] = basis or f"免单回执 {receipt_no}"
            return RegisterOutcome(
                entry=dict(entry),
                message=self._register_message(entry, zero, has_evidence),
                duplicated=False,
            )

    def register_free_receipt(self, payload: Any) -> RegisterOutcome:
        """免单回执登记/重发专用入口：允许只给回执与供应商项目（金额默认零元）。"""
        values = payload.get("values") if isinstance(payload, dict) and isinstance(payload.get("values"), dict) else payload
        values = dict(values or {})
        has_receipt = bool(clean_text(pick_value(
            values, "免单回执", "免单回执编号", "回执编号", "receipt_no",
        )))
        if is_blank_value(values.get("实际支出")) and has_receipt:
            values["实际支出"] = 0
        if is_blank_value(values.get("预算额度")) and has_receipt:
            values["预算额度"] = 0
        return self.register(values)

    # ------------------------------------------------------------------ 幂等匹配

    @staticmethod
    def _receipt_event(
        receipt_no: str,
        basis: str,
        detail: Any,
        source: str,
    ) -> dict[str, Any]:
        event: dict[str, Any] = {
            "回执编号": receipt_no or "",
            "免单依据": basis or "",
            "来源": source,
            "接收时间": now_text(),
        }
        if isinstance(detail, dict) and detail:
            event["回执详情"] = detail
        return event

    def _find_receipt_target(
        self,
        rows: list[dict[str, Any]],
        supplier: str,
        item_name: str,
        receipt_no: str,
    ) -> dict[str, Any] | None:
        # 1) 按回执编号精确命中（回执重发）。
        if receipt_no:
            for row in rows:
                if clean_text(row.get("免单回执")) == receipt_no:
                    return row
                for event in row.get("回执记录", []) or []:
                    if clean_text(event.get("回执编号")) == receipt_no:
                        return row
        # 2) 按 供应商 + 费用项目 命中唯一业务对象（免单更正/回执换发）。
        if supplier and item_name:
            for row in rows:
                if clean_text(row.get("供应商")) == supplier and clean_text(row.get("费用项目")) == item_name:
                    if (
                        is_zero_amount(row.get("实际支出"))
                        or clean_text(row.get("免单依据"))
                        or clean_text(row.get("免单回执"))
                        or receipt_no
                    ):
                        return row
        return None

    def _merge_receipt(
        self,
        target: dict[str, Any],
        norm: dict[str, Any],
        receipt_no: str,
        basis: str,
    ) -> None:
        events = target.setdefault("回执记录", [])
        already = bool(
            receipt_no
            and any(clean_text(event.get("回执编号")) == receipt_no for event in events)
        )
        if not already:
            events.append(
                self._receipt_event(receipt_no, basis, norm.get("免单回执详情"), "免单回执重发/更正")
            )
        for canonical in (
            "供应商", "费用项目", "预算额度", "实际支出", "差额分析",
            "免单依据", "免单回执", "登记编号", "负责人", "备注说明",
        ):
            if canonical in norm and not is_blank_value(norm.get(canonical)):
                target[canonical] = norm[canonical]
        if receipt_no:
            target["免单回执"] = receipt_no
        if basis:
            target["免单依据"] = basis
        if is_zero_amount(target.get("实际支出")):
            target["金额类型"] = "免单零元"
            target["免单状态"] = "依据齐全"
            target["付款触发"] = False
            if not clean_text(target.get("差额分析")):
                target["差额分析"] = "实际支出0元：供应商更正为免单，按免单零元核销，不触发付款"
        # 已存在的唯一最终核销结果保持不动；重发回执绝不额外生成结清行。

    @staticmethod
    def _register_message(entry: dict[str, Any], zero: bool, has_evidence: bool) -> str:
        code = entry.get("登记编号")
        if zero and has_evidence:
            return f"零元免单支出已登记（{code}）：数字 0 入账，免单依据与回执已留存，不会触发付款"
        if zero:
            return f"零元支出已登记（{code}）：数字 0 与未填已区分；执行核销前需补录明确免单依据"
        return f"支出记录已登记（{code}）"

    # ------------------------------------------------------------------ 核销

    def _run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "核销支出":
            return self.finalize_writeoff(entry, remark)
        if action == "登记免单回执":
            return self._append_receipt_action(entry, remark)
        return super()._run_action(entry_id, action, remark)

    def _append_receipt_action(
        self, entry: dict[str, Any], remark: str | None
    ) -> tuple[dict[str, Any], str]:
        note = clean_text(remark)
        events = entry.setdefault("回执记录", [])
        events.append(self._receipt_event("", note, None, "工作台补录免单回执"))
        if note and not clean_text(entry.get("免单依据")):
            entry["免单依据"] = note
        if is_zero_amount(entry.get("实际支出")):
            entry["免单状态"] = "依据齐全"
        return entry, f"免单回执已补录到 {entry.get('登记编号')}，未新增支出行"

    def finalize_writeoff(
        self,
        entry: dict[str, Any],
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """把一条支出记录落为唯一最终核销结果（在调用方事务内直接改进行）。"""
        amount = parse_amount(entry.get("实际支出"))
        zero = amount is not None and abs(amount) < 1e-9
        basis = (
            clean_text(entry.get("免单依据"))
            or clean_text(entry.get("免单回执"))
            or ("；".join(
                [clean_text(ev.get("免单依据")) for ev in entry.get("回执记录", [])
                 if clean_text(ev.get("免单依据"))]
            ))
        )
        if zero and not basis:
            return None, (
                "零元支出必须保留明确的免单依据（免单回执编号或供应商赠送说明），"
                "缺少依据不能核销；有效零元与未填支出已分开，请先补录免单依据"
            )

        supplier = clean_text(entry.get("供应商"))
        item_name = clean_text(entry.get("费用项目"))
        if supplier and item_name:
            for row in store.rows(self.MODULE):
                if row["id"] == entry["id"]:
                    continue
                if (
                    row.get("status") == "已确认"
                    and isinstance(row.get("核销结果"), dict)
                    and clean_text(row.get("供应商")) == supplier
                    and clean_text(row.get("费用项目")) == item_name
                ):
                    return dict(row), (
                        f"同一供应商同一费用项目已有唯一最终核销结果"
                        f"（{row.get('登记编号')}），本次不重复核销、不多留已结清行"
                    )

        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        settled_amount = 0 if zero else (amount if amount is not None else entry.get("实际支出"))
        entry["核销结果"] = {
            "核销编号": f"WO-{entry.get('登记编号') or entry['id']}",
            "核销金额": settled_amount,
            "核销结论": "免单零元结清" if zero else "实际支出核销",
            "结清方式": "免单回执零元入账" if zero else "按实际支出核销",
            "免单依据": basis or None,
            "触发付款": False if zero else bool(entry.get("付款触发", False)),
            "核销时间": now_text(),
            "操作备注": clean_text(remark),
        }
        entry["付款触发"] = False if zero else entry.get("付款触发", False)
        if zero:
            entry["金额类型"] = "免单零元"
            entry["免单状态"] = "依据齐全"
            if not clean_text(entry.get("差额分析")):
                entry["差额分析"] = "供应商更正为免单，实际支出0元，零元核销且不触发付款"
        return entry, (
            f"支出记录 {entry.get('登记编号')} 已完成最终核销："
            f"按{'免单零元（0 元，不触发付款）' if zero else f'实际支出 {amount:g} 元'}结清"
        )
