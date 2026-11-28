"""封存/终止回执与调度交接链路测试。

覆盖任务要求：
1. 封存与终止共用同一份未完成航次判断，各自保留旧消息格式与状态字段变化。
2. 阻断回执关联本次已读取到的未完成航次快照，旧阻断始终可查。
3. 末航完成后重新发起，从旧办理回执恢复限制说明，再按新办理回执确认交接。
4. 旧回执不能兑换交接；正式成功后交接可被调度指令页面找到，且不重复交接。
5. 改派：原收件人确认执行被拦，接班人凭改派回执完成交接。
"""
from __future__ import annotations

import pytest

from app.services import dispatch_handover, receipts
from app.services.charter import CharterService
from app.services.cross_module import (
    charter_terminate_cascade,
    find_unfinished_voyage,
    seal_vessel_cascade,
)
from app.services.dispatch_note import DispatchNoteService
from app.services.vessel import VesselService
from app.services.voyage import VoyageService
from app.store import store


@pytest.fixture(autouse=True)
def reset_ledgers():
    """每个用例前后清空回执/交接，避免内存仓库跨用例串味。"""
    store.operation_receipts.clear()
    store.dispatch_handovers.clear()
    yield
    store.operation_receipts.clear()
    store.dispatch_handovers.clear()


def _vessel(name: str = "回执测试船", dwt: str = "50000") -> int:
    vessel_svc = VesselService()
    entry, result = vessel_svc.create_entry({"船名": name, "总吨位": "30000", "载重吨": dwt})
    assert entry is not None, result
    vessel_svc.run_action(entry["id"], "确认档案")
    return entry["id"]


def _voyage(vessel_id: int) -> int:
    entry, result = VoyageService().create_entry({
        "船舶编号": vessel_id, "航线编号": 3, "计划离港": "2026-12-01",
    })
    assert entry is not None, result
    return entry["id"]


def _charter(vessel_name: str) -> int:
    entry, result = CharterService().create_entry({
        "租用船舶": vessel_name, "承租方": "测试", "日租金": "5000",
    })
    assert entry is not None, result
    CharterService().run_action(entry["id"], "签认合约")
    return entry["id"]


class TestSharedVoyageRead:
    def test_both_paths_use_same_unfinished_voyage(self):
        vessel_id = _vessel("共用读取船A")
        voyage_id = _voyage(vessel_id)
        assert find_unfinished_voyage(vessel_id)["id"] == voyage_id
        assert seal_vessel_cascade(vessel_id) == (
            False, f"船舶 {vessel_id} 存在未完成航次 {voyage_id}，不能封存")
        assert charter_terminate_cascade(vessel_id) == (
            False, f"船舶 {vessel_id} 存在未完成航次 {voyage_id}")


class TestLegacyBehaviourPreserved:
    def test_seal_block_keeps_legacy_message_and_state(self):
        vessel_id = _vessel("旧格式封存船B")
        voyage_id = _voyage(vessel_id)
        entry, message = VesselService().run_action(vessel_id, "封存船舶")
        assert entry is None
        assert message == f"封存失败：船舶 {vessel_id} 存在未完成航次 {voyage_id}，不能封存"
        # 阻断时状态字段不变
        assert store.find("vessel", vessel_id)["status"] == "已确认"

    def test_charter_block_keeps_legacy_message_and_state(self):
        vessel_id = _vessel("旧格式终止船C")
        # 租船合约的「租用船舶」与航次「船舶编号」按同一标识比对；
        # 这里用船舶编号，才与航次记录指向同一艘船。
        vessel_name = vessel_id
        charter_id = _charter(vessel_name)
        voyage_id = _voyage(vessel_id)
        entry, message = CharterService().run_action(charter_id, "终止合约")
        assert entry is None
        assert message == f"终止合约失败：船舶 {vessel_name} 存在未完成航次 {voyage_id}"
        assert store.find("charter", charter_id)["status"] == "已签认"

    def test_success_keeps_legacy_state_fields(self):
        vessel_id = _vessel("成功状态船D")
        entry, message = VesselService().run_action(vessel_id, "封存船舶")
        assert entry is not None
        assert message == "船舶已封存船舶"
        assert entry["status"] == "已封存"
        assert entry["pending"] is False
        assert entry["abnormal"] is False


class TestBlockedReceipt:
    def test_blocked_receipt_carries_snapshot_of_read_voyage(self):
        vessel_id = _vessel("快照回执船E")
        voyage_id = _voyage(vessel_id)
        VesselService().run_action(vessel_id, "封存船舶")

        blocked = store.latest_receipt("vessel", vessel_id, receipts.KIND_BLOCKED)
        assert blocked is not None
        assert blocked["voyage_id"] == voyage_id
        assert blocked["voyage_status"] == "草稿"
        assert blocked["message"] == (
            f"封存失败：船舶 {vessel_id} 存在未完成航次 {voyage_id}，不能封存")

    def test_blocked_receipt_survives_later_completion(self):
        """末航标记完成后，旧阻断回执仍按旧格式可查，且快照不变。"""
        vessel_id = _vessel("旧阻断可查船F")
        voyage_id = _voyage(vessel_id)
        VesselService().run_action(vessel_id, "封存船舶")

        VoyageService().run_action(voyage_id, "标记完成")

        blocked = store.latest_receipt("vessel", vessel_id, receipts.KIND_BLOCKED)
        assert blocked["voyage_status"] == "草稿"  # 快照保持读取时状态
        listed = receipts.list_receipts(kind=receipts.KIND_BLOCKED)
        assert any(item["id"] == blocked["id"] for item in listed)


class TestRecoverThenConfirmHandover:
    def test_reseal_from_old_receipt_then_confirm_new_success(self):
        vessel_id = _vessel("恢复限制说明船G")
        voyage_id = _voyage(vessel_id)

        # 1. 首次封存：在途中断，旧办理回执可恢复限制说明
        first_entry, first_message = VesselService().run_action(vessel_id, "封存船舶")
        assert first_entry is None
        old_blocked = store.latest_receipt("vessel", vessel_id, receipts.KIND_BLOCKED)
        assert f"未完成航次 {voyage_id}" in old_blocked["reason"]

        # 2. 完成末航后重新发起封存 -> 正式成功
        VoyageService().run_action(voyage_id, "标记完成")
        entry, message = VesselService().run_action(
            vessel_id, "封存船舶", recipient="船长甲")
        assert entry is not None, message

        success = store.latest_receipt("vessel", vessel_id, receipts.KIND_SUCCESS)
        assert success is not None
        handover = dispatch_handover.find_handover_for_source("vessel", vessel_id, "封存船舶")
        assert handover is not None
        assert success["handover_id"] == handover["id"]

        # 3. 旧阻断回执不能确认交接
        bad, bad_msg = dispatch_handover.confirm_handover(old_blocked["id"])
        assert bad is None
        assert "正式成功" in bad_msg

        # 4. 按新正式成功回执确认交接，且重复确认不重复交接
        confirmed, _ = dispatch_handover.confirm_handover(success["id"])
        assert confirmed is not None
        again, again_msg = dispatch_handover.confirm_handover(success["id"])
        assert again is not None
        assert len(store.handovers()) == 1
        assert "已存在" in again_msg


class TestHandoverDiscoverability:
    def test_dispatch_page_finds_handover_even_if_seal_response_lost(self):
        vessel_id = _vessel("丢返回船H")
        VesselService().run_action(vessel_id, "封存船舶", recipient="船长乙")

        # 客户端未收到返回值，仅从调度指令列表查找当次交接
        handovers = dispatch_handover.list_handovers(module="vessel", entry_id=vessel_id)
        assert len(handovers) == 1
        handover = handovers[0]
        note = store.find("dispatch_note", handover["dispatch_note_id"])
        assert note is not None
        assert note["handover_id"] == handover["id"]
        assert note["status"] == "待接收"

    def test_same_success_does_not_repeat_handover(self):
        vessel_id = _vessel("不重复船I")
        VesselService().run_action(vessel_id, "封存船舶")
        VesselService().run_action(vessel_id, "封存船舶")
        assert len(dispatch_handover.list_handovers(module="vessel", entry_id=vessel_id)) == 1


class TestDispatchHandoverReassign:
    def _prepare(self, recipient: str = "原收件人"):
        vessel_id = _vessel("改派船J")
        VesselService().run_action(vessel_id, "封存船舶", recipient=recipient)
        handover = dispatch_handover.list_handovers(module="vessel", entry_id=vessel_id)[0]
        return handover

    def test_original_recipient_cannot_execute_after_reassign(self):
        handover = self._prepare(recipient="原收件人")

        # 先由原收件人接收调度指令
        result, message = dispatch_handover.receive_handover(
            handover["id"], actor="原收件人")
        assert result is not None, message
        assert result["status"] == "已接收"

        # 交接未执行，办理改派给接班人
        result, message = dispatch_handover.reassign_handover(
            handover["id"], successor="接班人", actor="调度员")
        assert result is not None, message
        reassign_receipt_id = result["reassign_receipt_id"]
        assert reassign_receipt_id is not None

        # 原收件人再次确认执行被拦
        blocked, blocked_msg = dispatch_handover.complete_handover(
            handover["id"], actor="原收件人", receipt_id=reassign_receipt_id)
        assert blocked is None
        assert "改派" in blocked_msg

        # 接班人凭该笔改派回执完成交接
        done, done_msg = dispatch_handover.complete_handover(
            handover["id"], actor="接班人", receipt_id=reassign_receipt_id)
        assert done is not None, done_msg
        assert done["status"] == "已执行"
        assert done["executed_by"] == "接班人"

    def test_reassigned_handover_runs_through_dispatch_note_service(self):
        handover = self._prepare(recipient="原收件人")
        note_id = handover["dispatch_note_id"]
        service = DispatchNoteService()

        entry, _ = service.run_action(note_id, "接收指令", actor="原收件人")
        assert entry is not None

        entry, _ = service.run_action(note_id, "办理改派", successor="接班人", actor="调度员")
        assert entry is not None
        assert entry["接收船员"] == "接班人"

        blocked_entry, blocked_msg = service.run_action(
            note_id, "确认执行", actor="原收件人")
        assert blocked_entry is None
        assert "改派" in blocked_msg

        done_entry, done_msg = service.run_action(note_id, "确认执行", actor="接班人")
        assert done_entry is not None, done_msg
        assert done_entry["status"] == "已执行"
        assert done_entry["pending"] is False

    def test_reassign_requires_pending_handover(self):
        handover = self._prepare(recipient="原收件人")
        dispatch_handover.receive_handover(handover["id"], actor="原收件人")
        dispatch_handover.reassign_handover(handover["id"], successor="接班人", actor="调度员")
        dispatch_handover.complete_handover(
            handover["id"], actor="接班人", receipt_id=handover["reassign_receipt_id"])

        blocked, message = dispatch_handover.reassign_handover(
            handover["id"], successor="第三人", actor="调度员")
        assert blocked is None
        assert "已执行" in message


class TestCharterTerminateHandover:
    def test_charter_terminate_success_creates_handover(self):
        vessel_name = "终止交接船K"
        charter_id = _charter(vessel_name)
        entry, message = CharterService().run_action(charter_id, "终止合约")
        assert entry is not None, message

        success = store.latest_receipt("charter", charter_id, receipts.KIND_SUCCESS)
        assert success is not None
        handovers = dispatch_handover.list_handovers(module="charter", entry_id=charter_id)
        assert len(handovers) == 1
        assert handovers[0]["source_action"] == "终止合约"
