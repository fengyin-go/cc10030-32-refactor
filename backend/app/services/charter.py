"""租船合约领域服务：跨模块业务链路（合约→航次）校验。

终止判断统一走 ``find_unfinished_voyage``，与船舶封存共用同一份读取逻辑。
阻断时把本次读取到的未完成航次固化进回执；正式终止后登记成功回执，
保持原有「终止合约失败：…」消息格式与状态字段变化不变。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import (
    charter_terminate_block_message,
    unfinished_voyage_block,
)
from app.services.receipts import record_blocked_receipt, record_success_receipt
from app.store import store


class CharterService(BaseModuleService):
    MODULE = "charter"
    ENTITY = "合约单"
    OPERATION_TERM = "签认合约"
    LIST_FIELDS = ["租用船舶", "承租方", "日租金", "起租日期", "退租日期", "航区限制", "合约状态", "备注说明"]
    REQUIRED_FIELDS = ["租用船舶", "承租方", "日租金"]
    STATUS_ORDER = ["草稿", "待签认", "已签认", "已终止"]
    ACTION_RULES = {"签认合约": "已签认", "调整条款": "待签认", "终止合约": "已终止"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, **options: Any
    ) -> tuple[dict[str, Any] | None, str]:
        # 终止合约时级联检查：该船舶是否有进行中航次。
        if action == "终止合约":
            entry = store.find(self.MODULE, entry_id)
            if entry:
                vessel_name = entry.get("租用船舶", "")
                voyage, reason = unfinished_voyage_block(
                    vessel_name, charter_terminate_block_message)
                if voyage is not None:
                    message = f"终止合约失败：{reason}"
                    record_blocked_receipt(
                        module=self.MODULE,
                        entry_id=entry_id,
                        entity=self.ENTITY,
                        action=action,
                        message=message,
                        reason=reason,
                        vessel=vessel_name,
                        voyage=voyage,
                        actor=options.get("actor"),
                    )
                    return None, message

        prior = store.find(self.MODULE, entry_id)
        prior_status = prior.get("status") if prior else None
        result, message = super().run_action(entry_id, action, **options)
        if result is not None and action == "终止合约" and prior_status != self.STATUS_ORDER[-1]:
            record_success_receipt(
                module=self.MODULE,
                entry_id=entry_id,
                entity=self.ENTITY,
                action=action,
                message=message,
                vessel=result.get("租用船舶", ""),
                actor=options.get("actor"),
                recipient=options.get("recipient"),
            )
        return result, message
