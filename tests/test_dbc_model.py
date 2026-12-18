"""DbcModel 测试（T-02：树与 DBC 定义一致）。"""
from __future__ import annotations

import os

from app.core.dbc_model import DbcModel

_DBC = os.path.join(os.path.dirname(__file__), "..", "示例工程", "sample_dbc", "demo.dbc")


def test_tree_matches_dbc() -> None:
    model = DbcModel(_DBC)
    tree = model.build_tree()
    names = {m["message_name"] for m in tree}
    assert "EngineData" in names
    assert "VehicleSpeed" in names

    eng = next(m for m in tree if m["message_name"] == "EngineData")
    sig_names = {s["name"] for s in eng["signals"]}
    assert {"EngineSpeed", "EngineTemp", "ThrottlePos"} <= sig_names


def test_get_signal_range() -> None:
    model = DbcModel(_DBC)
    sig = model.get_signal("EngineData", "EngineSpeed")
    assert sig.minimum == 0
    assert sig.maximum == 8000


def test_build_bus_tree_groups_by_bus() -> None:
    model = DbcModel(_DBC)
    tree = model.build_bus_tree()
    assert tree
    all_messages = [m for g in tree for m in g["messages"]]
    assert {m["message_name"] for m in all_messages} >= {"EngineData", "VehicleSpeed"}
    for group in tree:
        assert "bus" in group
        for msg in group["messages"]:
            assert msg["bus"] == group["bus"]


def test_search_signals() -> None:
    model = DbcModel(_DBC)
    hits = model.search("Engine")
    names = {s.name for s in hits}
    assert "EngineSpeed" in names
    assert "EngineTemp" in names

    hits_bus = model.search("", bus="CAN1")
    assert hits_bus