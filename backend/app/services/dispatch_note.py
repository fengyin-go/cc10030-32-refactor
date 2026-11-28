"""调度指令领域服务：指令单自身流转 + 封存/终止成功后的调度交接。

写在交接上的指令单（带 ``handover_id``）接收、确认执行时转交交接领域逻辑；
普通指令单仍走原有状态流转，消息与状态字段变化保持不变。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.dispatch_handover import (
    complete_handover,
    find_handover_for_dispatch_note,
    receive_handover,
    reassign_handover,
)
from app.store import store


class DispatchNoteService(BaseModuleService):
    MODULE = "dispatch_note"
    ENTITY = "指令单"
    OPERATION_TERM = "接收指令"
    LIST_FIELDS = ["接收船舶", "指令内容", "发出时间", "执行期限", "发出人员", "接收船员", "执行状态", "备注说明"]
    REQUIRED_FIELDS = ["接收船舶", "指令内容", "发出时间"]
    STATUS_ORDER = ["草稿", "待接收", "已接收", "已执行"]
    ACTION_RULES = {
        "接收指令": "已接收",
        "申请延期": "待接收",
        "确认执行": "已执行",
        "办理改派": "已接收",
    }
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, **options: Any
    ) -> tuple[dict[str, Any] | None, str]:
        note = store.find(self.MODULE, entry_id)
        handover = find_handover_for_dispatch_note(entry_id) if note else None

        if handover is not None and action in ("接收指令", "确认执行", "办理改派"):
            if action == "接收指令":
                result, message = receive_handover(
                    handover["id"],
                    actor=options.get("actor"),
                    recipient=options.get("recipient"),
                )
            elif action == "确认执行":
                result, message = complete_handover(
                    handover["id"],
                    receipt_id=options.get("receipt_id"),
                    actor=options.get("actor"),
                )
            else:
                result, message = reassign_handover(
                    handover["id"],
                    successor=options.get("successor"),
                    actor=options.get("actor"),
                )
            # 指令单页面始终拿到本行，状态字段随交接同步更新。
            return (store.find(self.MODULE, entry_id) if result is not None else None), message

        return super().run_action(entry_id, action, **options)
