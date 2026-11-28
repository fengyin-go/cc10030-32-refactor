"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。

另提供办理回执与调度交接的查询/动作接口，供调度指令页面在没有拿到
封存返回值时仍能找到当次交接。固定路径 /receipts、/handovers 必须注册在
/{module} 之前，否则会被动态模块路径抢先匹配。
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import dispatch_handover, receipts, service_for

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


# ---- 办理回执 ----

@router.get("/receipts", response_model=PageResult[dict])
def list_receipts(
    module: str | None = Query(default=None),
    entry_id: int | None = Query(default=None),
    kind: str | None = Query(default=None),
    handover_id: int | None = Query(default=None),
) -> PageResult[dict]:
    items = receipts.list_receipts(
        module=module, entry_id=entry_id, kind=kind, handover_id=handover_id)
    return PageResult(items=items, total=len(items), page=1, size=len(items) or 20)


@router.get("/receipts/{receipt_id}", response_model=dict)
def get_receipt(receipt_id: int) -> dict[str, Any]:
    receipt = receipts.get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"办理回执 {receipt_id} 不存在")
    return receipt


# ---- 调度交接 ----

@router.get("/handovers", response_model=PageResult[dict])
def list_handovers(
    module: str | None = Query(default=None),
    entry_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    dispatch_note_id: int | None = Query(default=None),
) -> PageResult[dict]:
    items = dispatch_handover.list_handovers(
        module=module, entry_id=entry_id, status=status,
        dispatch_note_id=dispatch_note_id)
    return PageResult(items=items, total=len(items), page=1, size=len(items) or 20)


@router.get("/handovers/{handover_id}", response_model=dict)
def get_handover(handover_id: int) -> dict[str, Any]:
    handover = dispatch_handover.find_handover(handover_id)
    if handover is None:
        raise HTTPException(status_code=404, detail=f"调度交接 {handover_id} 不存在")
    return handover


@router.post("/handovers/confirm", response_model=ActionResult)
def confirm_handover(payload: ActionPayload) -> ActionResult:
    """按正式成功回执编号确认调度交接；重复确认不会重复交接。"""
    handover, message = dispatch_handover.confirm_handover(payload.receipt_id or 0)
    return ActionResult(
        ok=handover is not None,
        message=message,
        entry=None if handover is None else dict(handover),
    )


@router.post("/handovers/{handover_id}/actions", response_model=ActionResult)
def run_handover_action(handover_id: int, payload: ActionPayload) -> ActionResult:
    handover, message = dispatch_handover.run_handover_action(
        handover_id,
        payload.action,
        actor=payload.actor,
        recipient=payload.recipient,
        successor=payload.successor,
        receipt_id=payload.receipt_id,
    )
    return ActionResult(
        ok=handover is not None,
        message=message,
        entry=None if handover is None else dict(handover),
    )


# ---- 通用资源 ----

@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(
        entry_id,
        payload.action.strip(),
        actor=payload.actor,
        recipient=payload.recipient,
        successor=payload.successor,
        receipt_id=payload.receipt_id,
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)
