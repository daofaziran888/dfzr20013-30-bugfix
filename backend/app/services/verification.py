"""财务独立待核事项：原付款回执结果与免单零元核销之间的差额由财务确认。

待核事项随付款请求创建，不随善后收尾的“零元结清”关闭；
付款回执（成功已到账 / 未扣款）只更新回执结果与差额，
差额最终由财务执行「确认差额」给出唯一结论。
"""
from __future__ import annotations

from typing import Any

from app.services.base import (
    BaseModuleService,
    clean_text,
    is_blank_value,
    now_text,
    parse_amount,
)
from app.store import store


class VerificationService(BaseModuleService):
    MODULE = "verification"
    ENTITY = "待核事项"
    CODE_PREFIX = "VER"
    LIST_FIELDS = [
        "核验编号",
        "事项类型",
        "供应商",
        "费用项目",
        "付款编号",
        "付款id",
        "原付款金额",
        "免单核销金额",
        "实际支付金额",
        "待核差额",
        "回执结果",
        "处理状态",
        "确认人员",
        "确认结论",
        "确认时间",
        "备注说明",
    ]
    REQUIRED_FIELDS = ["供应商", "费用项目"]
    STATUS_ORDER = ["待核", "已确认", "已关闭"]
    ACTION_RULES = {"确认差额": "已确认", "提交复核": "待核", "关闭事项": "已关闭"}
    NEGATIVE_ACTIONS = ["关闭事项"]

    def sync_from_receipt(
        self,
        payment: dict[str, Any],
        outcome: str,
        actual_paid: float,
        difference: float,
    ) -> dict[str, Any]:
        """付款回执到达后更新对应待核事项的回执结果与差额（不自动确认）。

        与调用方处于各自独立的短事务中；若事项缺失则在本事务内补建，
        避免嵌套开启同一模块的写事务。
        """
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            item = self._find_for_payment(rows, payment)
            if item is None:
                item = self._build_item(rows, payment)
                rows.append(item)
            item["回执结果"] = outcome
            item["处理状态"] = "待财务确认差额"
            item["实际支付金额"] = canonical_money(actual_paid)
            item["免单核销金额"] = canonical_money(payment.get("免单核销金额", 0) or 0)
            item["待核差额"] = canonical_money(difference)
            item.setdefault("事件记录", []).append(
                {"时间": now_text(), "事件": f"收到回执：{outcome}；实际支付 {actual_paid:g}，待核差额 {difference:g}"}
            )
            return dict(item)

    def _build_item(self, rows: list[dict[str, Any]], payment: dict[str, Any]) -> dict[str, Any]:
        item_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        original = canonical_or_raw(payment.get("金额"))
        return {
            "id": item_id,
            "核验编号": f"VER-{item_id:04d}",
            "事项类型": "原付款与免单更正差额核验",
            "供应商": payment.get("供应商", ""),
            "费用项目": payment.get("费用项目", ""),
            "付款编号": payment.get("付款编号", ""),
            "付款id": payment.get("id"),
            "原付款金额": original,
            "免单核销金额": 0,
            "实际支付金额": None,
            "待核差额": parse_amount(original) or 0,
            "回执结果": "等待回执",
            "处理状态": "等待复核",
            "status": "待核",
            "pending": True,
            "abnormal": False,
            "确认人员": None,
            "确认结论": None,
            "确认时间": None,
            "备注说明": "零元结清只关闭茶歇交付与免单核销范围；原付款结果由本事项独立处理",
            "事件记录": [
                {"时间": now_text(), "事件": "随付款请求创建财务独立待核事项"},
            ],
        }

    def create_for_payment(self, payment: dict[str, Any]) -> dict[str, Any]:
        """为一笔付款请求创建独立待核事项（在独立事务中落库）。"""
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            item = self._build_item(rows, payment)
            rows.append(item)
            return dict(item)

    @staticmethod
    def _find_for_payment(rows: list[dict[str, Any]], payment: dict[str, Any]) -> dict[str, Any] | None:
        payment_id = payment.get("id")
        payment_no = clean_text(payment.get("付款编号"))
        for row in rows:
            if payment_id is not None and row.get("付款id") == payment_id:
                return row
            if payment_no and clean_text(row.get("付款编号")) == payment_no:
                return row
        supplier = clean_text(payment.get("供应商"))
        item_name = clean_text(payment.get("费用项目"))
        if supplier and item_name:
            for row in rows:
                if clean_text(row.get("供应商")) == supplier and clean_text(row.get("费用项目")) == item_name:
                    if row.get("status") != "已关闭":
                        return row
        return None

    def confirm_difference(
        self,
        item_id: int,
        conclusion: str | None = None,
        confirmer: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """财务确认差额；同一事项重复确认保持唯一结论，不产生新行。"""
        with store.edit(self.MODULE):
            item = store.find(self.MODULE, item_id)
            if item is None:
                return None, f"待核事项 {item_id} 不存在或已归档"
            if item.get("status") == "已确认" and item.get("确认结论"):
                return dict(item), (
                    f"待核事项 {item.get('核验编号')} 已确认过差额，最终结论唯一，未重复处理"
                )
            outcome = clean_text(item.get("回执结果"))
            diff = parse_amount(item.get("待核差额")) or 0
            original = parse_amount(item.get("原付款金额")) or 0
            paid = parse_amount(item.get("实际支付金额"))
            if not conclusion or is_blank_value(conclusion):
                if outcome == "已到账":
                    conclusion = (
                        f"原付款 {original:g} 元已到账，供应商已更正为免单（核销 0 元），"
                        f"待核差额 {diff:g} 元，由财务向供应商追回或在后续款项中抵扣"
                    )
                elif outcome == "未扣款":
                    conclusion = (
                        f"原付款 {original:g} 元未扣款，实际支付 0 元，免单核销 0 元，"
                        "差额为 0，付款结果与免单更正一致，事项结清"
                    )
                else:
                    conclusion = (
                        f"零元结清已关闭茶歇交付范围；原付款 {item.get('付款编号')} 仍在等待复核，"
                        f"待核差额 {diff:g} 元待到账回执返回后另行确认"
                    )
            item["status"] = "已确认"
            item["处理状态"] = "已确认"
            item["pending"] = False
            item["abnormal"] = False
            item["确认人员"] = clean_text(confirmer) or item.get("确认人员") or "财务"
            item["确认结论"] = conclusion
            item["确认时间"] = now_text()
            item.setdefault("事件记录", []).append(
                {"时间": now_text(), "事件": f"财务确认差额：{conclusion}"}
            )
            return dict(item), f"差额已确认：{conclusion}"

    def run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        # 「确认差额」需要写入业务结论，走专用方法（独立事务），
        # 其余状态动作复用基类骨架。
        if action == "确认差额":
            return self.confirm_difference(entry_id, conclusion=remark)
        return super().run_action(entry_id, action, remark)


def canonical_or_raw(value: Any) -> Any:
    from app.services.base import canonical_amount

    return canonical_amount(value)


def canonical_money(value: Any) -> Any:
    from app.services.base import canonical_amount

    return canonical_amount(value)
