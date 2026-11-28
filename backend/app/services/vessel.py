"""船舶档案领域服务：跨模块业务链路（船舶→航次→封存级联）校验。

封存判断统一走 ``find_unfinished_voyage``，与租船终止共用同一份读取逻辑；
本模块只负责把本次读取到的未完成航次固化成阻断回执，并在正式成功后
登记一条成功回执，供调度交接确认。动作返回值与旧消息格式保持不变。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import unfinished_voyage_block, vessel_seal_block_message
from app.services.receipts import record_blocked_receipt, record_success_receipt
from app.store import store


class VesselService(BaseModuleService):
    MODULE = "vessel"
    ENTITY = "船舶"
    OPERATION_TERM = "确认档案"
    LIST_FIELDS = ["船名", "总吨位", "载重吨", "建造年份", "船籍港", "船长姓名", "当前状态", "备注说明"]
    REQUIRED_FIELDS = ["船名", "总吨位", "载重吨"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已封存"]
    ACTION_RULES = {"确认档案": "已确认", "更新状态": "已确认", "封存船舶": "已封存"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, **options: Any
    ) -> tuple[dict[str, Any] | None, str]:
        # 封存船舶时级联检查所有进行中航次；判断与租船终止共用同一个入口。
        if action == "封存船舶":
            voyage, reason = unfinished_voyage_block(entry_id, vessel_seal_block_message)
            if voyage is not None:
                message = f"封存失败：{reason}"
                record_blocked_receipt(
                    module=self.MODULE,
                    entry_id=entry_id,
                    entity=self.ENTITY,
                    action=action,
                    message=message,
                    reason=reason,
                    vessel=entry_id,
                    voyage=voyage,
                    actor=options.get("actor"),
                )
                return None, message

        prior = store.find(self.MODULE, entry_id)
        prior_status = prior.get("status") if prior else None
        result, message = super().run_action(entry_id, action, **options)
        if result is not None and action == "封存船舶" and prior_status != self.STATUS_ORDER[-1]:
            # 同一正式成功只登记一次回执，重复封存不会重复生成交接。
            record_success_receipt(
                module=self.MODULE,
                entry_id=entry_id,
                entity=self.ENTITY,
                action=action,
                message=message,
                vessel=entry_id,
                actor=options.get("actor"),
                recipient=options.get("recipient"),
            )
        return result, message
