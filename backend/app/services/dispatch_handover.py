"""调度交接领域逻辑：正式成功回执 → 有效交接 → 接收 / 改派 / 确认执行。

交接只在船舶封存（或租船终止）正式成功之后产生；阻断回执永远不能
兑换成交接。交接与调度指令模块里的一张指令单对应，所以调度指令页面
即使没拿到封存接口的返回，也仍能在列表里找到当次交接。
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Any

from app.services.receipts import (
    KIND_REASSIGN,
    KIND_SUCCESS,
    get_receipt,
    record_reassign_receipt,
)
from app.store import store

STATUS_PENDING = "待接收"
STATUS_RECEIVED = "已接收"
STATUS_EXECUTED = "已执行"

SOURCE_LABELS = {
    "封存船舶": "船舶封存",
    "终止合约": "租船终止",
}

ACTION_RECEIVE = "接收交接"
ACTION_REASSIGN = "办理改派"
ACTION_COMPLETE = "确认交接"


def _source_label(action: str) -> str:
    return SOURCE_LABELS.get(action, action)


def list_handovers(
    *,
    module: str | None = None,
    entry_id: int | None = None,
    status: str | None = None,
    dispatch_note_id: int | None = None,
) -> list[dict[str, Any]]:
    handovers: list[dict[str, Any]] = []
    for handover in store.handovers():
        if module is not None and handover.get("module") != module:
            continue
        if entry_id is not None and int(handover.get("entry_id", 0)) != int(entry_id):
            continue
        if status is not None and handover.get("status") != status:
            continue
        if dispatch_note_id is not None and int(handover.get("dispatch_note_id", 0)) != int(dispatch_note_id):
            continue
        handovers.append(handover)
    return handovers


def find_handover(handover_id: str | int) -> dict[str, Any] | None:
    return store.find_handover(int(handover_id))


def find_handover_for_source(
    module: str,
    entry_id: int,
    action: str | None = None,
) -> dict[str, Any] | None:
    """同一正式成功只对应一笔交接；按来源（模块+条目+动作）幂等查找。"""
    matches = [
        handover for handover in store.handovers()
        if handover.get("module") == module
        and int(handover.get("entry_id", 0)) == int(entry_id)
        and (action is None or handover.get("source_action") == action)
    ]
    return matches[0] if matches else None


def find_handover_for_dispatch_note(dispatch_note_id: str | int) -> dict[str, Any] | None:
    for handover in store.handovers():
        if int(handover.get("dispatch_note_id", 0)) == int(dispatch_note_id):
            return handover
    return None


def _create_dispatch_note(handover: dict[str, Any]) -> dict[str, Any]:
    """为交接落一张调度指令，让调度指令页面无需回执接口也能找到当次交接。"""
    notes = store.rows("dispatch_note")
    today = date_type.today().isoformat()
    note = {
        "id": store.next_id(notes),
        "status": STATUS_PENDING,
        "pending": True,
        "abnormal": False,
        "接收船舶": str(handover.get("vessel", "")),
        "指令内容": f"{_source_label(handover['source_action'])}调度交接（办理回执 {handover['source_receipt_id']}）",
        "发出时间": today,
        "执行期限": today,
        "发出人员": "航运调度员",
        "接收船员": handover.get("recipient") or "原收件人",
        "执行状态": STATUS_PENDING,
        "备注说明": "",
        "handover_id": handover["id"],
        "来源回执": handover["source_receipt_id"],
    }
    notes.append(note)
    return note


def ensure_handover_for_receipt(
    receipt: dict[str, Any] | None,
    *,
    recipient: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """按正式成功回执确认调度交接；重复调用返回同一笔，不重复交接。"""
    if receipt is None:
        return None, "办理回执不存在，无法确认调度交接"
    if receipt.get("kind") != KIND_SUCCESS:
        return None, "调度交接未生成：只有正式成功回执才能确认有效交接"

    existing = find_handover_for_source(
        receipt.get("module", ""),
        int(receipt.get("entry_id", 0)),
        receipt.get("action"),
    )
    if existing is not None:
        return existing, "调度交接已存在，无需重复交接"

    handover = store.add_handover({
        "module": receipt.get("module", ""),
        "entry_id": int(receipt.get("entry_id", 0)),
        "entity": receipt.get("entity", ""),
        "source_action": receipt.get("action", ""),
        "source_receipt_id": receipt.get("id"),
        "vessel": receipt.get("vessel"),
        "status": STATUS_PENDING,
        "recipient": recipient or receipt.get("recipient") or "原收件人",
        "original_recipient": recipient or receipt.get("recipient") or "原收件人",
        "successor": None,
        "reassigned": False,
        "reassign_receipt_id": None,
        "dispatch_note_id": None,
        "executed_at": None,
        "executed_by": None,
        "executed_receipt_id": None,
        "created_at": date_type.today().isoformat(),
    })
    note = _create_dispatch_note(handover)
    handover["dispatch_note_id"] = note["id"]
    receipt["handover_id"] = handover["id"]
    return handover, f"{_source_label(receipt.get('action', ''))}调度交接已确认"


def confirm_handover(receipt_id: str | int) -> tuple[dict[str, Any] | None, str]:
    """按回执编号确认交接；阻断回执明确拒绝。"""
    return ensure_handover_for_receipt(get_receipt(int(receipt_id)))


def receive_handover(
    handover_id: str | int,
    *,
    actor: str | None = None,
    recipient: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """原收件人（或改派后的接班人）接收调度指令。"""
    handover = find_handover(handover_id)
    if handover is None:
        return None, f"调度交接 {handover_id} 不存在"
    if handover.get("status") == STATUS_EXECUTED:
        return None, "调度交接已执行，不能再接收"

    current_recipient = handover.get("recipient") or "原收件人"
    if handover.get("reassigned"):
        allowed = {str(handover.get("successor") or ""), current_recipient}
    else:
        allowed = {current_recipient}
    candidate = actor or recipient
    if candidate and candidate not in allowed and current_recipient != "原收件人":
        return None, f"调度交接当前收件人为 {current_recipient}，{candidate} 不能接收"

    target = recipient or actor or current_recipient
    handover["recipient"] = target
    handover["status"] = STATUS_RECEIVED
    handover["received_by"] = target
    if not handover.get("original_recipient") or handover["original_recipient"] == "原收件人":
        handover["original_recipient"] = target
    _sync_dispatch_note(handover)
    return handover, "调度指令已接收"


def reassign_handover(
    handover_id: str | int,
    *,
    successor: str | None = None,
    actor: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """交接未执行时办理改派：原收件人被替换为接班人，并留下改派回执。"""
    handover = find_handover(handover_id)
    if handover is None:
        return None, f"调度交接 {handover_id} 不存在"
    if not str(successor or "").strip():
        return None, "办理改派失败：缺少接班人"
    if handover.get("status") == STATUS_EXECUTED:
        return None, "调度交接已执行，不能改派"

    previous = handover.get("recipient") or handover.get("original_recipient") or "原收件人"
    was_received = handover.get("status") == STATUS_RECEIVED
    handover["previous_recipient"] = previous
    handover["recipient"] = successor
    handover["successor"] = successor
    handover["reassigned"] = True
    # 已接收的交接改派后直接转给接班人，不必重新接收；
    # 尚未接收的交接改派后仍待接班人接收。
    handover["status"] = STATUS_RECEIVED if was_received else STATUS_PENDING
    handover["received_by"] = successor if was_received else None

    receipt = record_reassign_receipt(
        entry_id=int(handover.get("dispatch_note_id") or 0),
        entity="指令单",
        action="办理改派",
        message=f"调度交接已改派：{previous} → {successor}",
        vessel=handover.get("vessel"),
        handover_id=int(handover.get("id", 0)),
        actor=actor or previous,
        recipient=previous,
        successor=successor,
    )
    handover["reassign_receipt_id"] = receipt["id"]
    _sync_dispatch_note(handover)
    return handover, f"调度交接已改派给 {successor}"


def complete_handover(
    handover_id: str | int,
    *,
    receipt_id: str | int | None = None,
    actor: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """确认执行交接；改派后只有接班人凭改派回执能完成。"""
    handover = find_handover(handover_id)
    if handover is None:
        return None, f"调度交接 {handover_id} 不存在"

    if handover.get("status") == STATUS_EXECUTED:
        # 同一笔交接不重复执行，重复调用返回原结果。
        return handover, "调度交接已执行，无需重复交接"

    current_recipient = handover.get("successor") if handover.get("reassigned") else handover.get("recipient")
    if actor and current_recipient and actor != current_recipient:
        if handover.get("reassigned"):
            return None, f"调度交接已改派给 {current_recipient}，{actor} 不能确认执行"
        return None, f"调度交接需由收件人 {current_recipient} 确认执行"

    if handover.get("status") != STATUS_RECEIVED:
        return None, "调度指令尚未接收，不能确认执行"

    receipt: dict[str, Any] | None = None
    if receipt_id is not None:
        receipt = get_receipt(int(receipt_id))
        if receipt is None:
            return None, f"办理回执 {receipt_id} 不存在"

    if handover.get("reassigned"):
        # 改派后的交接只认本笔改派回执；接班人也可以凭身份直接完成，
        # 原收件人既过不了身份检查，也拿不出该笔改派回执。
        expected_id = handover.get("reassign_receipt_id")
        if receipt is None:
            if actor and actor == current_recipient:
                receipt = get_receipt(int(expected_id)) if expected_id else None
            elif receipt_id is None:
                return None, "调度交接已改派，需凭该笔改派回执完成交接"
        if receipt is None or receipt.get("kind") != KIND_REASSIGN:
            return None, "调度交接已改派，需凭该笔改派回执完成交接"
        if int(receipt.get("id", 0)) != int(expected_id or 0):
            return None, "调度交接已改派，需凭该笔改派回执完成交接"
    else:
        success_id = handover.get("source_receipt_id")
        if receipt is not None and receipt.get("kind") != KIND_SUCCESS:
            return None, "调度交接未生成：只有正式成功回执才能确认有效交接"
        if receipt is not None and int(receipt.get("id", 0)) != int(success_id or 0):
            return None, "调度交接需凭本笔正式成功回执确认"
        receipt = receipt or get_receipt(int(success_id or 0))
        if receipt is None or receipt.get("kind") != KIND_SUCCESS:
            return None, "调度交接未生成：只有正式成功回执才能确认有效交接"

    handover["status"] = STATUS_EXECUTED
    handover["executed_at"] = date_type.today().isoformat()
    handover["executed_by"] = actor or current_recipient
    handover["executed_receipt_id"] = receipt.get("id")
    _sync_dispatch_note(handover)
    return handover, "调度交接已确认执行"


def _sync_dispatch_note(handover: dict[str, Any]) -> None:
    """把交接状态同步回对应的调度指令行。"""
    note_id = handover.get("dispatch_note_id")
    if note_id is None:
        return
    note = store.find("dispatch_note", int(note_id))
    if note is None:
        return
    note["接收船员"] = handover.get("recipient")
    note["status"] = handover.get("status", STATUS_PENDING)
    note["pending"] = note["status"] != STATUS_EXECUTED
    note["执行状态"] = note["status"]
    note["handover_id"] = handover.get("id")
    note["reassigned"] = bool(handover.get("reassigned"))


def run_handover_action(
    handover_id: str | int,
    action: str,
    *,
    actor: str | None = None,
    recipient: str | None = None,
    successor: str | None = None,
    receipt_id: str | int | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """按动作名分派交接操作，兼容中文/英文别名。"""
    normalized = str(action or "").strip()
    if normalized in (ACTION_RECEIVE, "接收指令", "receive", "receive_handover"):
        return receive_handover(handover_id, actor=actor, recipient=recipient)
    if normalized in (ACTION_REASSIGN, "改派", "reassign", "reassign_handover"):
        return reassign_handover(handover_id, successor=successor, actor=actor)
    if normalized in (ACTION_COMPLETE, "确认执行", "confirm", "complete", "complete_handover"):
        return complete_handover(handover_id, receipt_id=receipt_id, actor=actor)
    return None, f"动作「{action}」不属于调度交接可执行范围"
