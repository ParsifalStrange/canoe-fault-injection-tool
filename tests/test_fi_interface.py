"""fi_interface 单元测试：混合文本 .cfg 的 FI 段注入、CAPL 节点挂载、端到端入口。

不依赖真实 CANoe：用 tmp_path 构造 CANoe 风格的混合文本配置（顶层 V* 记录 +
若干 Begin_Of_Object 二进制块 + <systemvariables version="4"> 内嵌 XML）。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core import fi_interface as fi


# 一个贴近真机结构的混合文本配置：顶层记录 + 二进制对象 + 内嵌 systemvariables
def _cfg(sysvars_body: str = "", extra_ns: str = "") -> str:
    return (
        "CANoe13Cfg\t\t\r\n"
        "Begin_Of_Object VLoggingInfo 1\r\n"
        "  VLoggingEnable 1\r\n"
        "End_Of_Object VLoggingInfo\r\n"
        "\r\n"
        "Begin_Of_Object VSimulationNode 1\r\n"
        "  VNodeType 2\r\n"
        "  <VFileName V9 QL> 1 \"doors.can\"\r\n"
        "  VActive 1\r\n"
        "End_Of_Object VSimulationNode\r\n"
        "\r\n"
        "<analysis>\r\n"
        '  <systemvariables version="4">\r\n'
        f"{extra_ns}"
        f"{sysvars_body}"
        "  </systemvariables>\r\n"
        "</analysis>\r\n"
    )


def test_capl_asset_has_handler_and_bootstrap():
    text = fi.capl_asset_text()
    # 静态命令处理器必须存在（COM 通过 sysSetVariableString 触发它）
    assert "on sysvar_update sysvar::FI::Command" in text
    # on start 自举块必须存在，且用正确的 API 名（小写 s）
    assert re.search(r"^\s*on\s+start\b", text, re.M)
    assert "sysDefineNamespace" in text
    # 不允许出现不存在的 API 或大小写错误
    assert "sysDefineNameSpace" not in text
    assert "sysExistNameSpace" not in text
    # FI_NAMESPACE 常量必须有定义
    assert "const char FI_NAMESPACE[]" in text


def test_has_command_handler_matches_canoe_style():
    src = b'on start\r\n{\r\n}\r\non sysvar_update sysvar::FI::Command\r\n{\r\n}\r\n'
    assert fi.has_command_handler(src) is True
    assert fi.has_command_handler(b"on message\r\n{\r\n}\r\n") is False


def test_ensure_fi_namespace_block_injects_numbers_only():
    cfg = _cfg()
    new_text, changed = fi.ensure_fi_namespace_block(cfg)
    assert changed is True
    assert fi.FI_BEGIN_MARKER in new_text and fi.FI_END_MARKER in new_text
    # 只静态声明 number 型（DisturbanceMode/Count），string 型交给 COM/CAPL
    ns = fi.parse_system_variable_names(new_text, "FI")
    assert set(ns) == {"DisturbanceMode", "DisturbanceCount"}
    # 采用真机 version="4" 写法
    assert 'encoding="65001"' in new_text
    # 内容幂等：再跑一次，解析出的变量集合与标记数量不变（允许空白归一化）
    again, _changed2 = fi.ensure_fi_namespace_block(new_text)
    assert fi.parse_system_variable_names(again, "FI") == fi.parse_system_variable_names(new_text, "FI")
    assert again.count(fi.FI_BEGIN_MARKER) == 1
    assert again.count("<namespace") == new_text.count("<namespace")
    # 注入后仍不是良构 XML（顶层是混合文本），但 systemvariables 段应能独立解析
    with pytest.raises(Exception):
        _ = __import__("xml.etree.ElementTree", fromlist=["ET"]).fromstring(new_text)


def test_missing_when_no_namespace():
    assert fi.fi_namespace_present(_cfg()) is False
    assert set(fi.fi_missing_variables(_cfg())) == {n for n, _ in fi.FI_SYSTEM_VARIABLES}


def test_missing_partial_namespace():
    partial = (
        '    <namespace name="FI" comment="" interface="">\n'
        '      <variable name="Command" encoding="65001" type="string" startValue="" />\n'
        "    </namespace>\n"
    )
    cfg = _cfg(extra_ns=partial)
    assert fi.fi_namespace_present(cfg) is True
    missing = fi.fi_missing_variables(cfg)
    assert "Command" not in missing
    assert "FaultId" in missing


def test_strip_fi_namespace_block_roundtrip():
    cfg = _cfg()
    injected, _ = fi.ensure_fi_namespace_block(cfg)
    stripped = fi.strip_fi_namespace_block(injected)
    assert fi.fi_namespace_present(stripped) is False
    assert fi.FI_BEGIN_MARKER not in stripped


def test_no_systemvariables_section_raises():
    with pytest.raises(ValueError):
        fi.ensure_fi_namespace_block("CANoe13Cfg\r\nBegin_Of_Object VFoo 1\r\nEnd_Of_Object VFoo\r\n")


def test_write_capl_asset_idempotent(tmp_path):
    cfg = tmp_path / "test.cfg"
    cfg.write_text(_cfg(), encoding="utf-8")
    p1 = fi.write_capl_asset(cfg)
    p2 = fi.write_capl_asset(cfg)
    assert p1 == p2
    assert p1.name == "FaultInjectionAdapter.can"
    assert p1.read_bytes() == fi.capl_asset_bytes()
    assert p1.parent.name == ".canoe_tool"


def test_mount_capl_node_creates_node(tmp_path):
    cfg = tmp_path / "test.cfg"
    cfg.write_text(_cfg(), encoding="utf-8")
    result = fi.mount_capl_node(cfg)
    assert result["mode"] == "mounted"
    text = cfg.read_text(encoding="utf-8")
    # 新增了一个 VSimulationNode 指向 .canoe_tool/FaultInjectionAdapter.can
    assert ".canoe_tool/FaultInjectionAdapter.can" in text
    assert text.count("Begin_Of_Object VSimulationNode") == 2
    # 二次挂载幂等：不再追加
    fi.mount_capl_node(cfg)
    assert cfg.read_text(encoding="utf-8").count("Begin_Of_Object VSimulationNode") == 2


def test_mount_capl_node_reuses_existing_handler(tmp_path):
    # 工程已引用一个含处理器的真实 can 文件
    real = tmp_path / "my_fi.can"
    real.write_text("on sysvar_update sysvar::FI::Command\n{\n}\n", encoding="utf-8")
    cfg_text = (
        "CANoe13Cfg\r\n"
        "Begin_Of_Object VSimulationNode 1\r\n"
        '  <VFileName V9 QL> 1 "my_fi.can"\r\n'
        "End_Of_Object VSimulationNode\r\n"
        '<systemvariables version="4">\n</systemvariables>\r\n'
    )
    cfg = tmp_path / "test.cfg"
    cfg.write_text(cfg_text, encoding="utf-8")
    result = fi.mount_capl_node(cfg)
    assert result["mode"] == "reuse"
    assert result["node"] == "my_fi.can"
    # 复用时不应再追加新节点
    assert cfg.read_text(encoding="utf-8").count("Begin_Of_Object VSimulationNode") == 1


def test_ensure_fi_interface_end_to_end_injects(tmp_path):
    cfg = tmp_path / "test.cfg"
    cfg.write_text(_cfg(), encoding="utf-8")
    result = fi.ensure_fi_interface(cfg)
    assert result["capl"]["mode"] == "mounted"
    assert result["system_variables"] == "injected"
    text = cfg.read_text(encoding="utf-8")
    assert fi.fi_namespace_present(text)
    assert ".canoe_tool/FaultInjectionAdapter.can" in text


def test_ensure_fi_interface_adopts_preferred_user_ns(tmp_path):
    user_ns = (
        '    <namespace name="FI" comment="user" interface="">\n'
        '      <variable name="Command" encoding="65001" type="string" startValue="" />\n'
        "    </namespace>\n"
    )
    preferred = tmp_path / "original.cfg"
    preferred.write_text(_cfg(extra_ns=user_ns), encoding="utf-8")

    # 暂存副本里没有 FI 段
    staged = tmp_path / "staged"
    staged.mkdir()
    staged_cfg = staged / "test.cfg"
    staged_cfg.write_text(_cfg(), encoding="utf-8")

    result = fi.ensure_fi_interface(staged_cfg, preferred_config=preferred)
    assert result["system_variables"] == "user"
    text = staged_cfg.read_text(encoding="utf-8")
    assert 'comment="user"' in text  # 采用用户整段而非工具整数兜底段


def test_ensure_fi_interface_present_when_own_has_fi(tmp_path):
    own = (
        '    <namespace name="FI" comment="" interface="">\n'
        '      <variable name="Command" encoding="65001" type="string" startValue="" />\n'
        "    </namespace>\n"
    )
    cfg = tmp_path / "test.cfg"
    cfg.write_text(_cfg(extra_ns=own), encoding="utf-8")
    result = fi.ensure_fi_interface(cfg)
    assert result["system_variables"] == "present"
    # 用户已有 FI，不重复注入工具兜底段
    assert fi.FI_BEGIN_MARKER not in cfg.read_text(encoding="utf-8")
