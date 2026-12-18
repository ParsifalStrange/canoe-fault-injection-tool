"""故障注入接口在工程副本里的落地：CAPL 节点挂载 + FI 系统变量声明。

连接 CANoe 前，工具需要保证工程副本里同时具备两样东西，缺一不可：

1. **CAPL 执行节点**：仿真节点里有一个 ``.can`` 脚本内含
   ``on sysvar FI::Command`` 处理器，负责把 FI::* 指令变成真实总线故障并回写
   FI::Ack。缺失时本模块把随包分发的 ``FaultInjectionAdapter.can`` 复制到工程
   目录并注册一个仿真节点。
2. **FI 命名空间的系统变量**：CAPL 用 ``on sysvar FI::Command`` 订阅事件、用
   ``sysSetVariableString("FI", "Ack", ...)`` 回写。这些变量必须在工程的
   ``<systemvariables>`` 段里声明存在，否则 CAPL 编译不过。

关于格式
--------
CANoe 12/13 的 ``.cfg`` 是**文本 + 内嵌 XML** 的混合格式（文件头是
``;CANoe Version |4|13|...``，段落用 ``Begin_Of_Object`` / ``End_Of_Object`` 包裹），
其中 ``<systemvariables version="4">...</systemvariables>`` 是真正的 XML 子树。
本模块只对这段子树做文本级处理，绝不整文件当作 XML 解析（那会直接抛
``ParseError``），也不触碰工程其余部分。

变量类型约定
------------
CAPL 需要 **字符串** 类型的 Command/FaultId/…/Ack/ActiveList。字符串系统变量的
静态 XML 写法在不同 CANoe 版本间不一致，因此本模块默认的静态注入只声明可安全
表达的整数型（number）变量；字符串型由 :func:`define_capl_sysvars` 在 CAPL
``on start`` 里用 ``sysDefineVariableString`` 运行时创建（见
``assets/FaultInjectionAdapter.can``），Python 侧的 COM ``Variables.Add(name, "")``
也能创建字符串变量。二者任一生效即可，静态整数段仅作为兜底与可见性提示。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

CAPL_ASSET_NAME = "FaultInjectionAdapter.can"
CAPL_DIR_NAME = ".canoe_tool"

# 上一版工具写入工程的占位脚本（只写 Ack、不产生真实故障），用于识别并自动升级
LEGACY_CAPL_HASH = "7a445c5ab817e5d0b7075be1310fb04bf2fc0a34347c8d854c2ba68942fe3a93"

FI_NAMESPACE = "FI"

#: (name, kind) —— kind 为 "string" 或 "number"。number 会写进静态 XML；
#: string 依赖 CAPL 运行时 sysDefineVariableString 或 COM Add 创建。
FI_SYSTEM_VARIABLES: tuple[tuple[str, str], ...] = (
    ("Command", "string"),
    ("FaultId", "string"),
    ("FaultType", "string"),
    ("Bus", "string"),
    ("Message", "string"),
    ("Signal", "string"),
    ("Value", "string"),
    ("DisturbanceMode", "number"),
    ("DisturbanceCount", "number"),
    ("Ack", "string"),
    ("ActiveList", "string"),
)

FI_BEGIN_MARKER = "<!-- canoe_tool:fi-begin -->"
FI_END_MARKER = "<!-- canoe_tool:fi-end -->"

# 真机验证的 CANoe 13 <systemvariables version="4"> 整数变量写法（无 anlas: 前缀，
# 属性平铺，encoding="65001"，与 testNS::Velocity 完全同构）。
_VAR_TEMPLATE = (
    '      <variable anlyzLocal="2" readOnly="false" valueSequence="false" unit=""'
    ' name="{name}" comment="canoe_tool 故障注入接口" bitcount="32" isSigned="true"'
    ' encoding="65001" type="int" startValue="0" minValue="0" minValuePhys="0"'
    ' maxValue="2147483647" maxValuePhys="2147483647" />'
)

_SYSTEM_VARIABLES_OPEN_RE = re.compile(r"<systemvariables\b[^<>]*?>", re.IGNORECASE)
_FI_NAMESPACE_RE = re.compile(
    r'<namespace\b[^<>]*?\bname="FI"[^<>]*?>.*?</namespace>',
    re.IGNORECASE | re.DOTALL,
)
_CAPL_HANDLER_RE = re.compile(
    rb"^[ \t]*on[ \t]+sysvar(?:_update)?[ \t]+(?:sysvar::)?FI::Command\b",
    re.IGNORECASE | re.MULTILINE,
)
# 混合文本里一行 VFileName 记录： <VFileName V9 QL> 1 "doors.can"
_VFILENAME_RE = re.compile(
    r'(?P<prefix>[ \t]*<VFileName V\d+ QL>[ \t]+\d+[ \t]+")(?P<path>[^"\r\n]*)(?P<suffix>"[ \t]*)'
)
_VSIMNODE_RE = re.compile(
    r"Begin_Of_Object VSimulationNode.*?End_Of_Object VSimulationNode",
    re.DOTALL,
)


# ---------------------------------------------------------------------------
# CAPL 资产
# ---------------------------------------------------------------------------

def capl_asset_text() -> str:
    """读取随包分发的 CAPL 执行器源码。"""
    return (Path(__file__).resolve().parent / "assets" / CAPL_ASSET_NAME).read_text(encoding="utf-8")


def capl_asset_bytes() -> bytes:
    return capl_asset_text().encode("utf-8")


def capl_asset_hash(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def is_legacy_capl(contents: bytes) -> bool:
    """是否为上一版工具写入的占位脚本（需要被本次的真实实现替换）。"""
    return hashlib.sha256(contents).hexdigest() == LEGACY_CAPL_HASH


def has_command_handler(can_bytes: bytes) -> bool:
    """CAPL 源码里是否含 FI::Command 处理器（能作为故障执行体复用）。"""
    return _CAPL_HANDLER_RE.search(can_bytes) is not None


# ---------------------------------------------------------------------------
# FI 系统变量静态段（真机 version="4" 模式）
# ---------------------------------------------------------------------------

def _fi_block_text() -> str:
    """FI 命名空间的系统变量 XML 片段（仅整数型，带工具标记便于幂等替换）。"""
    lines = [
        _VAR_TEMPLATE.format(name=name)
        for name, kind in FI_SYSTEM_VARIABLES
        if kind == "number"
    ]
    if not lines:
        return ""
    body = "\n".join(lines)
    namespace = (
        f'    <namespace name="{FI_NAMESPACE}" comment="canoe_tool 故障注入接口" interface="">\n'
        f"{body}\n"
        f"    </namespace>"
    )
    return f"{FI_BEGIN_MARKER}\n{namespace}\n{FI_END_MARKER}"


def _insert_block(config_text: str, block: str) -> str:
    open_match = _SYSTEM_VARIABLES_OPEN_RE.search(config_text)
    if open_match is None:
        raise ValueError("配置中未找到 <systemvariables> 段，无法声明 FI 系统变量")
    insert_at = open_match.end()
    # 保留插入点所在行的原有缩进（通常是 </systemvariables> 前导空白），
    # 只在其前面插入 FI 段，避免幂等重写时缩进逐次丢失。
    line_start = config_text.rfind("\n", 0, insert_at) + 1
    indent = config_text[line_start:insert_at]
    prefix = config_text[:line_start]
    rest = config_text[line_start:]
    return prefix + indent + "\n" + block + "\n" + rest


def ensure_fi_namespace_block(config_text: str) -> tuple[str, bool]:
    """保证 ``<systemvariables>`` 段里存在 FI 命名空间（整数兜底段）。

    返回 ``(新文本, 是否修改)``。为避免破坏 CANoe 专有配置的其余部分，只在
    ``<systemvariables ...>`` 开标签之后插入/替换 FI 片段，其余原文照抄。已存在
    工具写入的 FI 片段时先整段替换，保证幂等且能随工具版本升级。
    """
    if _SYSTEM_VARIABLES_OPEN_RE.search(config_text) is None:
        raise ValueError("配置中未找到 <systemvariables> 段，无法声明 FI 系统变量")

    # 先删除旧的 FI 段（含命名空间本体），再重新插入
    stripped = strip_fi_namespace_block(config_text)
    was_replace = stripped != config_text
    new_text = _insert_block(stripped, _fi_block_text())
    return new_text, (new_text != config_text or was_replace)


def fi_namespace_present(config_text: str) -> bool:
    """配置里是否已声明 FI 命名空间（工具注入或用户手工添加都算）。"""
    return _FI_NAMESPACE_RE.search(config_text) is not None


def fi_missing_variables(config_text: str) -> list[str]:
    """FI 命名空间里缺失的变量名列表；命名空间整体缺失时返回全部变量。"""
    match = _FI_NAMESPACE_RE.search(config_text)
    if match is None:
        return [name for name, _kind in FI_SYSTEM_VARIABLES]
    block = match.group(0)
    missing = []
    for name, _kind in FI_SYSTEM_VARIABLES:
        if not re.search(rf'\bname="{re.escape(name)}"', block, re.IGNORECASE):
            missing.append(name)
    return missing


def strip_fi_namespace_block(config_text: str) -> str:
    """删除 FI 命名空间（含工具标记），用于"先清理再整体重写"。"""
    text, _ = re.subn(
        r"\s*" + re.escape(FI_BEGIN_MARKER) + r".*?" + re.escape(FI_END_MARKER) + r"\s*",
        "\n",
        config_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text, _ = re.subn(
        r"\s*" + _FI_NAMESPACE_RE.pattern + r"\s*",
        "\n",
        text,
        count=1,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return text


def parse_system_variable_names(config_text: str, namespace: str) -> list[str]:
    """列出某命名空间下已声明的系统变量名（用于诊断提示）。"""
    match = re.search(
        r'<namespace\b[^<>]*?\bname="' + re.escape(namespace) + r'"[^<>]*?>(.*?)</namespace>',
        config_text,
        re.IGNORECASE | re.DOTALL,
    )
    if match is None:
        return []
    return re.findall(r'<variable\b[^<>]*?\bname="([^"]+)"', match.group(1), re.IGNORECASE)


# ---------------------------------------------------------------------------
# CAPL 节点挂载（混合文本格式）
# ---------------------------------------------------------------------------

def write_capl_asset(config_path: str | Path) -> Path:
    """把 CAPL 执行器写入工程目录下的 ``.canoe_tool`` 子目录，返回其路径。

    已存在且内容与随包一致时不重复写；内容不同（含上一版占位脚本）则覆盖升级。
    """
    config_root = Path(config_path).resolve().parent
    capl_dir = config_root / CAPL_DIR_NAME
    capl_dir.mkdir(parents=True, exist_ok=True)
    capl_path = capl_dir / CAPL_ASSET_NAME
    desired = capl_asset_bytes()
    if not capl_path.exists() or capl_path.read_bytes() != desired:
        capl_path.write_bytes(desired)
    return capl_path


def find_command_node_source(config_path: str | Path) -> Path | None:
    """在配置引用的 ``.can`` 文件里查找含 FI::Command 处理器的脚本，返回其绝对路径。

    相对路径按配置文件所在目录解析；只在工程目录内查找，越界引用忽略。
    """
    config_path = Path(config_path).resolve()
    config_root = config_path.parent
    text = config_path.read_text(encoding="utf-8", errors="replace")
    seen: set[Path] = set()
    for match in _VFILENAME_RE.finditer(text):
        raw = match.group("path").strip()
        if not raw or not raw.lower().endswith(".can"):
            continue
        candidate = (config_root / raw).resolve()
        if candidate in seen or not candidate.is_relative_to(config_root) or not candidate.is_file():
            continue
        seen.add(candidate)
        if has_command_handler(candidate.read_bytes()):
            return candidate
    return None


def mount_capl_node(config_path: str | Path) -> dict:
    """保证工程里有一个含 FI::Command 处理器的 CAPL 节点。

    步骤：
    1. 把随包的 ``FaultInjectionAdapter.can`` 写入 ``<工程目录>/.canoe_tool/``；
    2. 若配置已引用某个含处理器的 ``.can``（真实实现），直接复用，不重复挂载；
    3. 否则把适配器文件注册为一个新的仿真节点（文本级追加，格式安全）。

    返回 ``{"path": ..., "mode": "reuse"|"mounted", "node": <相对路径或复用的文件名>}``。
    """
    config_path = Path(config_path).resolve()
    capl_path = write_capl_asset(config_path)
    target_ref = (capl_path.resolve().relative_to(config_path.parent.resolve())).as_posix()

    reused = find_command_node_source(config_path)
    if reused is not None and not is_legacy_capl(reused.read_bytes()):
        return {"path": str(capl_path), "mode": "reuse", "node": reused.name}

    text = config_path.read_text(encoding="utf-8", errors="replace")
    if f'"{target_ref}"' in text:
        return {"path": str(capl_path), "mode": "mounted", "node": target_ref}

    text = _append_programmed_node(text, target_ref)
    config_path.write_text(text, encoding="utf-8")
    return {"path": str(capl_path), "mode": "mounted", "node": target_ref}


def _append_programmed_node(config_text: str, relative_can: str) -> str:
    """向混合文本追加一个 VSimulationNode 记录，指向 ``relative_can``。

    CANoe 打开工程时按该记录加载 CAPL 节点。使用最简 VProgrammedNode 结构，
    紧跟最后一个已有仿真节点之后；若无既有节点，追加到文件末尾（CANoe 对
    顶层段落顺序容忍度较高，打开时会重建对象表）。
    """
    block = (
        "\r\nBegin_Of_Object VSimulationNode 1\r\n"
        "  VNodeType 2\r\n"
        "  VNodeName\r\n"
        + '  <VFileName V9 QL> 1 "{ref}"\r\n'.format(ref=relative_can)
        + "  VActive 1\r\n"
        "End_Of_Object VSimulationNode\r\n"
    )
    matches = list(_VSIMNODE_RE.finditer(config_text))
    if matches:
        end = matches[-1].end()
        return config_text[:end] + block + config_text[end:]
    return config_text + block


def define_capl_sysvars() -> list[str]:
    """返回随包 CAPL 在 ``on start`` 里用 sysDefineVariable* 运行时创建的变量清单。

    纯信息函数：字符串型系统变量的规范落地位置是 CAPL 侧
    ``sysDefineNamespace`` / ``sysDefineVariableString``，此处集中列出以便 UI/诊断引用，
    与 ``assets/FaultInjectionAdapter.can`` 的 ``on start`` 保持一致。
    """
    return [name for name, _kind in FI_SYSTEM_VARIABLES]


# ---------------------------------------------------------------------------
# 一次性入口
# ---------------------------------------------------------------------------

def ensure_fi_interface(
    config_path: str | Path,
    preferred_config: str | Path | None = None,
) -> dict:
    """一次性保证 CAPL 节点与 FI 系统变量齐备。

    ``preferred_config`` 是用户原始配置路径：若其文本里已声明 FI 命名空间，说明
    用户自己配好了系统变量，工具只补 CAPL 节点、不再重复注入静态段。
    返回 ``{"capl": {...}, "system_variables": "user"|"present"|"injected"}``。
    """
    config_path = Path(config_path).resolve()
    result: dict = {"capl": mount_capl_node(config_path), "system_variables": "injected"}

    own_text = config_path.read_text(encoding="utf-8", errors="replace")
    if fi_namespace_present(own_text):
        result["system_variables"] = "present"
        return result

    if preferred_config is not None:
        original = Path(preferred_config)
        if original.exists():
            original_text = original.read_text(encoding="utf-8", errors="replace")
            if fi_namespace_present(original_text):
                match = _FI_NAMESPACE_RE.search(original_text)
                if match:
                    text = config_path.read_text(encoding="utf-8", errors="replace")
                    config_path.write_text(_insert_block(text, match.group(0)), encoding="utf-8")
                    result["system_variables"] = "user"
                    return result

    text = config_path.read_text(encoding="utf-8", errors="replace")
    new_text, _changed = ensure_fi_namespace_block(text)
    config_path.write_text(new_text, encoding="utf-8")
    return result
