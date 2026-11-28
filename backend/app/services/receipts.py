"""办理回执：动作结果的持久化凭据。

船舶封存与租船终止共用同一套阻断判断，但各自把本次读取到的未完成航次
连同既有消息格式固化到回执里。回执只追加不覆盖，所以旧阻断始终可按原
消息格式查询；正式成功生成的成功回执才会进一步生成调度交接。
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Any

from app.store import store

KIND_BLOCKED = "blocked"
KIND_SUCCESS = "success"
KIND_REASSIGN = "reassign"

KIND_LABELS = {
    KIND_BLOCKED: "阻断",
    KIND_SUCCESS: "成功",
    KIND_REASSIGN: "改派",
}

def voyage_snapshot(voyage: dict[str, Any] | None) -> dict[str, Any] | None:
    """把本次读取到的航次整行复制成快照，后续航次状态再变也不影响该回执。"""
    if voyage is None:
        return None
    return dict(voyage)


def record_receipt(
    *,
    kind: str,
    module: str,
    entry_id: int,
    entity: str,
    action: str,
    message: str,
    vessel: str | int | None = None,
    voyage: dict[str, Any] | None = None,
    reason: str | None = None,
    handover_id: int | None = None,
    actor: str | None = None,
    recipient: str | None = None,
    successor: str | None = None,
) -> dict[str, Any]:
    """追加一条办理回执；``message`` 永远保持该动作原有的消息格式。"""
    snapshot = voyage_snapshot(voyage)
    return store.add_receipt({
        "kind": kind,
        "kind_label": KIND_LABELS.get(kind, kind),
        "module": module,
        "entry_id": int(entry_id),
        "entity": entity,
        "action": action,
        "vessel": None if vessel is None else str(vessel),
        # 阻断回执关联本次读取到的未完成航次，便于旧阻断回溯。
        "voyage_id": snapshot.get("id") if snapshot else None,
        "voyage_status": snapshot.get("status") if snapshot else None,
        "voyage": snapshot,
        "message": message,
        "reason": reason if reason is not None else message,
        "handover_id": handover_id,
        "actor": actor,
        "recipient": recipient,
        "successor": successor,
        "created_at": date_type.today().isoformat(),
    })


def record_blocked_receipt(
    *,
    module: str,
    entry_id: int,
    entity: str,
    action: str,
    message: str,
    reason: str,
    vessel: str | int,
    voyage: dict[str, Any],
    actor: str | None = None,
) -> dict[str, Any]:
    """记录阻断航次回执：回执绑定本次读取到的未完成航次快照。"""
    return record_receipt(
        kind=KIND_BLOCKED,
        module=module,
        entry_id=entry_id,
        entity=entity,
        action=action,
        message=message,
        reason=reason,
        vessel=vessel,
        voyage=voyage,
        actor=actor,
    )


def record_success_receipt(
    *,
    module: str,
    entry_id: int,
    entity: str,
    action: str,
    message: str,
    vessel: str | int,
    handover_id: int | None = None,
    actor: str | None = None,
    recipient: str | None = None,
) -> dict[str, Any]:
    """记录正式成功回执；只有这种回执才能继续生成或确认调度交接。

    交接在这里同步落库，所以即使客户端没拿到封存接口的返回，调度指令页面
    仍能在列表里找到当次交接；同一来源的正式成功只会有一笔交接。
    """
    receipt = record_receipt(
        kind=KIND_SUCCESS,
        module=module,
        entry_id=entry_id,
        entity=entity,
        action=action,
        message=message,
        vessel=vessel,
        handover_id=handover_id,
        actor=actor,
        recipient=recipient,
    )
    # 交接在这里同步落库，所以即使客户端没拿到封存接口的返回，调度指令页面
    # 仍能在列表里找到当次交接；同一来源的正式成功只会有一笔交接。
    # 延迟导入避免 receipts ↔ dispatch_handover 的循环依赖。
    from app.services.dispatch_handover import ensure_handover_for_receipt
    ensure_handover_for_receipt(receipt, recipient=recipient)
    return receipt


def record_reassign_receipt(
    *,
    entry_id: int,
    entity: str,
    action: str,
    message: str,
    vessel: str | int | None,
    handover_id: int,
    actor: str | None,
    recipient: str | None,
    successor: str,
) -> dict[str, Any]:
    """记录改派回执；接班人凭该笔回执完成交接。"""
    return record_receipt(
        kind=KIND_REASSIGN,
        module="dispatch_note",
        entry_id=entry_id,
        entity=entity,
        action=action,
        message=message,
        vessel=vessel,
        handover_id=handover_id,
        actor=actor,
        recipient=recipient,
        successor=successor,
    )


def list_receipts(
    *,
    module: str | None = None,
    entry_id: int | None = None,
    kind: str | None = None,
    handover_id: int | None = None,
) -> list[dict[str, Any]]:
    """按模块/条目/类型/交接筛选回执；旧回执按写入顺序原样返回。"""
    receipts: list[dict[str, Any]] = []
    for receipt in store.receipts():
        if module is not None and receipt.get("module") != module:
            continue
        if entry_id is not None and int(receipt.get("entry_id", 0)) != int(entry_id):
            continue
        if kind is not None and receipt.get("kind") != kind:
            continue
        if handover_id is not None and receipt.get("handover_id") != int(handover_id):
            continue
        receipts.append(receipt)
    return receipts


def get_receipt(receipt_id: int) -> dict[str, Any] | None:
    for receipt in store.receipts():
        if int(receipt.get("id", 0)) == int(receipt_id):
            return receipt
    return None
