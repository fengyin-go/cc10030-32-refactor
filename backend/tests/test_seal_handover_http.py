"""封存/终止回执与调度交接的 HTTP 契约测试。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import store


@pytest.fixture(autouse=True)
def reset_ledgers():
    store.operation_receipts.clear()
    store.dispatch_handovers.clear()
    store.rows("dispatch_note")[:] = [
        row for row in store.rows("dispatch_note") if not row.get("handover_id")
    ]
    yield
    store.operation_receipts.clear()
    store.dispatch_handovers.clear()
    store.rows("dispatch_note")[:] = [
        row for row in store.rows("dispatch_note") if not row.get("handover_id")
    ]


@pytest.fixture()
def client():
    return TestClient(app)


def _make_confirmed_vessel(client: TestClient, name: str) -> int:
    resp = client.post("/api/vessel", json={
        "values": {"船名": name, "总吨位": "30000", "载重吨": "50000"},
    })
    vessel_id = resp.json()["entry"]["id"]
    client.post(f"/api/vessel/{vessel_id}/actions", json={"action": "确认档案"})
    return vessel_id


def _make_voyage(client: TestClient, vessel_id: int) -> int:
    resp = client.post("/api/voyage", json={
        "values": {"船舶编号": vessel_id, "航线编号": 3, "计划离港": "2026-12-01"},
    })
    return resp.json()["entry"]["id"]


class TestSealReceiptHttp:
    def test_seal_block_receipt_then_reseal_success_handover(self, client):
        vessel_id = _make_confirmed_vessel(client, "HTTP封存回执船")
        voyage_id = _make_voyage(client, vessel_id)

        blocked = client.post(f"/api/vessel/{vessel_id}/actions", json={"action": "封存船舶"})
        body = blocked.json()
        assert body["ok"] is False
        assert body["message"] == (
            f"封存失败：船舶 {vessel_id} 存在未完成航次 {voyage_id}，不能封存")

        receipts = client.get("/api/receipts", params={
            "module": "vessel", "entry_id": vessel_id}).json()["items"]
        assert len(receipts) == 1
        blocked_receipt = receipts[0]
        assert blocked_receipt["voyage_id"] == voyage_id
        assert blocked_receipt["kind"] == "blocked"

        # 末航完成，旧阻断仍可查，且快照仍是读取时的状态
        client.post(f"/api/voyage/{voyage_id}/actions", json={"action": "标记完成"})
        assert client.get(f"/api/receipts/{blocked_receipt['id']}").json()["voyage_status"] == "草稿"

        # 重新发起封存 -> 正式成功
        ok = client.post(f"/api/vessel/{vessel_id}/actions", json={
            "action": "封存船舶", "recipient": "船长甲"}).json()
        assert ok["ok"] is True
        assert ok["entry"]["status"] == "已封存"

        success = client.get("/api/receipts", params={
            "module": "vessel", "entry_id": vessel_id, "kind": "success"}).json()["items"][0]

        # 旧阻断回执不能确认交接
        assert client.post("/api/handovers/confirm", json={
            "action": "confirm", "receipt_id": blocked_receipt["id"]}).json()["ok"] is False
        # 新成功回执可以确认交接
        confirmed = client.post("/api/handovers/confirm", json={
            "action": "confirm", "receipt_id": success["id"]}).json()
        assert confirmed["ok"] is True
        # 同一正式成功不重复交接
        again = client.post("/api/handovers/confirm", json={
            "action": "confirm", "receipt_id": success["id"]}).json()
        assert again["ok"] is True
        assert len(client.get("/api/handovers", params={
            "module": "vessel", "entry_id": vessel_id}).json()["items"]) == 1

    def test_dispatch_page_finds_handover_without_seal_response(self, client):
        vessel_id = _make_confirmed_vessel(client, "HTTP丢返回船")
        client.post(f"/api/vessel/{vessel_id}/actions", json={"action": "封存船舶"})

        notes = client.get("/api/dispatch_note").json()["items"]
        matching = [note for note in notes if note.get("handover_id")]
        assert len(matching) == 1
        handover = client.get("/api/handovers", params={
            "dispatch_note_id": matching[0]["id"]}).json()["items"]
        assert len(handover) == 1
        assert handover[0]["status"] == "待接收"


class TestDispatchHandoverHttp:
    def test_reassign_flow_through_http(self, client):
        vessel_id = _make_confirmed_vessel(client, "HTTP改派船")
        client.post(f"/api/vessel/{vessel_id}/actions", json={
            "action": "封存船舶", "recipient": "原收件人"})
        handover = client.get("/api/handovers", params={
            "module": "vessel", "entry_id": vessel_id}).json()["items"][0]
        hid = handover["id"]

        received = client.post(f"/api/handovers/{hid}/actions", json={
            "action": "接收指令", "actor": "原收件人"}).json()
        assert received["ok"] is True
        assert received["entry"]["status"] == "已接收"

        reassigned = client.post(f"/api/handovers/{hid}/actions", json={
            "action": "办理改派", "successor": "接班人", "actor": "调度员"}).json()
        assert reassigned["ok"] is True
        reassign_receipt = reassigned["entry"]["reassign_receipt_id"]
        assert reassign_receipt is not None

        blocked = client.post(f"/api/handovers/{hid}/actions", json={
            "action": "确认执行", "actor": "原收件人",
            "receipt_id": reassign_receipt}).json()
        assert blocked["ok"] is False
        assert "改派" in blocked["message"]

        done = client.post(f"/api/handovers/{hid}/actions", json={
            "action": "确认执行", "actor": "接班人",
            "receipt_id": reassign_receipt}).json()
        assert done["ok"] is True
        assert done["entry"]["status"] == "已执行"

        note = client.get(f"/api/dispatch_note/{handover['dispatch_note_id']}").json()
        assert note["status"] == "已执行"
        assert note["接收船员"] == "接班人"


class TestCharterTerminateHttp:
    def test_terminate_block_and_legacy_message(self, client):
        vessel_id = _make_confirmed_vessel(client, "HTTP终止船")
        voyage_id = _make_voyage(client, vessel_id)

        charter = client.post("/api/charter", json={
            "values": {"租用船舶": vessel_id, "承租方": "测试", "日租金": "5000"}}).json()["entry"]
        client.post(f"/api/charter/{charter['id']}/actions", json={"action": "签认合约"})
        blocked = client.post(f"/api/charter/{charter['id']}/actions", json={
            "action": "终止合约"}).json()
        assert blocked["ok"] is False
        assert blocked["message"] == (
            f"终止合约失败：船舶 {vessel_id} 存在未完成航次 {voyage_id}")

        receipt = client.get("/api/receipts", params={
            "module": "charter", "entry_id": charter["id"]}).json()["items"][0]
        assert receipt["voyage_id"] == voyage_id
        assert receipt["message"] == blocked["message"]
