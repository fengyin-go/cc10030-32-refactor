"""内存数据仓库：给每个业务模块准备一份可筛选、可流转的示例数据。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。
"""
from __future__ import annotations

from typing import Any

from app.seed import SEED_ROWS


class Store:
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        # 办理回执与调度交接是动作副产物，不进入业务模块清单，
        # 以免影响 /api/overview 的模块统计。
        self.operation_receipts: list[dict[str, Any]] = []
        self.dispatch_handovers: list[dict[str, Any]] = []

    def module_names(self) -> list[str]:
        return sorted(self._tables)

    def rows(self, module: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}

    # ---- 办理回执 ----

    def next_id(self, rows: list[dict[str, Any]]) -> int:
        return max((int(row.get("id", 0)) for row in rows), default=0) + 1

    def add_receipt(self, receipt: dict[str, Any]) -> dict[str, Any]:
        receipt = dict(receipt)
        receipt["id"] = self.next_id(self.operation_receipts)
        self.operation_receipts.append(receipt)
        return receipt

    def receipts(self) -> list[dict[str, Any]]:
        return self.operation_receipts

    def receipts_for(self, module: str, entry_id: int) -> list[dict[str, Any]]:
        return [
            receipt for receipt in self.operation_receipts
            if receipt.get("module") == module and int(receipt.get("entry_id", 0)) == entry_id
        ]

    def latest_receipt(self, module: str, entry_id: int, kind: str | None = None) -> dict[str, Any] | None:
        matches = [
            receipt for receipt in self.receipts_for(module, entry_id)
            if kind is None or receipt.get("kind") == kind
        ]
        return matches[-1] if matches else None

    # ---- 调度交接 ----

    def add_handover(self, handover: dict[str, Any]) -> dict[str, Any]:
        handover = dict(handover)
        handover["id"] = self.next_id(self.dispatch_handovers)
        self.dispatch_handovers.append(handover)
        return handover

    def handovers(self) -> list[dict[str, Any]]:
        return self.dispatch_handovers

    def find_handover(self, handover_id: int) -> dict[str, Any] | None:
        for handover in self.dispatch_handovers:
            if int(handover.get("id", 0)) == int(handover_id):
                return handover
        return None

    def handover_by_receipt(self, receipt_id: int) -> dict[str, Any] | None:
        for handover in self.dispatch_handovers:
            if int(handover.get("source_receipt_id", 0)) == int(receipt_id):
                return handover
        return None


store = Store()
