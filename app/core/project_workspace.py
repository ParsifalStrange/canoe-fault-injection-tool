"""Stage a CANoe project without opening or modifying the source project."""
from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
from xml.etree import ElementTree
from pathlib import Path


_IGNORED_NAMES = frozenset({
    ".git", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".cache", "cache",
})
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
_CFG_FILENAME = re.compile(
    rb'(?P<prefix>[ \t]*<VFileName V\d+ QL>[ \t]+\d+[ \t]+")'
    rb'(?P<path>[^"\r\n]*)(?P<suffix>"[ \t]*)'
)
_CFG_PATH_CODECS = ("utf-8", "mbcs") if os.name == "nt" else ("utf-8",)


def project_runtime_root() -> Path:
    local_data = os.environ.get("LOCALAPPDATA")
    local_root = Path(local_data) if local_data else Path.home() / "AppData" / "Local"
    return local_root / "Codex" / "canoe_tool" / "projects"


def stage_project(source_cfg: Path, *, runtime_root: Path | None = None) -> Path:
    """Copy a configuration and its local tree into a new run directory.

    Relocate recognized absolute paths into the copy before CANoe opens it.
    Abort if another reference into the source directory is still present.
    """
    source_cfg = Path(source_cfg).absolute()
    _check_path(source_cfg)
    source_cfg = source_cfg.resolve(strict=True)
    if source_cfg.suffix.casefold() != ".cfg" or not source_cfg.is_file():
        raise ValueError(f"请选择 CANoe .cfg 工程文件：{source_cfg}")
    source_root = source_cfg.parent

    if runtime_root is None:
        runtime_root = project_runtime_root()
    runtime_root = Path(runtime_root).absolute()
    _check_path(runtime_root, allow_missing=True)
    runtime_root = runtime_root.resolve(strict=False)
    if runtime_root.is_relative_to(source_root) or source_root.is_relative_to(runtime_root):
        raise ValueError("工程目录和运行副本目录不能重叠")
    runtime_root.mkdir(parents=True, exist_ok=True)
    _check_path(runtime_root)

    run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=runtime_root))
    staged_cfg = run_dir / source_cfg.name
    try:
        _copy_tree(source_root, run_dir)
        _relocate_project_paths(staged_cfg, source_root)
    except (OSError, ValueError):
        _remove_failed_copy(run_dir, runtime_root)
        raise
    return staged_cfg



def prepare_demo_velocity_range(staged_cfg: Path) -> None:
    """Expand only the copied demo's system-variable range, keeping the DBC intact."""
    original = staged_cfg.read_bytes()
    candidates = []
    for block in re.finditer(rb"<systemvariables\b[^<>]*>.*?</systemvariables>", original, re.DOTALL):
        tree = ElementTree.fromstring(block[0])
        velocity = tree.find("./namespace/namespace[@name='testNS']/variable[@name='Velocity']")
        if velocity is not None:
            candidates.append((block, velocity))
    if len(candidates) != 1:
        raise ValueError("示例副本未找到唯一的 testNS::Velocity 范围定义")
    block, variable = candidates[0]
    limits = (variable.get("maxValue"), variable.get("maxValuePhys"))
    if limits == ("255", "255"):
        return
    if variable.get("type") != "int" or limits != ("200", "200"):
        raise ValueError("示例副本的车速变量范围与预期不符")

    tags = list(re.finditer(rb'<variable\b[^<>]*\bname="Velocity"[^<>]*/>', block[0]))
    if len(tags) != 1:
        raise ValueError("无法唯一定位示例车速变量的配置标签")
    tag = tags[0]
    updated, count = re.subn(rb'(\smaxValue(?:Phys)?=")200(")', rb'\g<1>255\2', tag[0])
    if count != 2 or len(updated) != len(tag[0]):
        raise ValueError("示例副本的车速变量配置格式不支持安全替换")
    start = block.start() + tag.start()
    end = block.start() + tag.end()
    staged_cfg.write_bytes(original[:start] + updated + original[end:])


def _relocate_project_paths(staged_cfg: Path, source_root: Path) -> None:
    original = staged_cfg.read_bytes()
    lines = original.splitlines(keepends=True)
    for index, line in enumerate(lines):
        body = line.rstrip(b"\r\n")
        ending = line[len(body):]
        file_record = _CFG_FILENAME.fullmatch(body)
        if file_record:
            path = _relocate_path(file_record["path"], source_root, staged_cfg.parent)
            lines[index] = file_record["prefix"] + path + file_record["suffix"] + ending
        elif _is_compiler_output(lines, index) or (
            index + 1 < len(lines)
            and lines[index + 1].strip().startswith(b"End_Of_Object VNETOptionsStreamer ")
        ):
            path = body.strip(b" \t")
            # A relocated example may still carry absolute compiler output paths
            # from a prior installation. Resolve only recognized fields of this copy.
            if _is_compiler_output(lines, index):
                node = _CFG_FILENAME.fullmatch(lines[index-2].rstrip(b"\r\n"))
                stem = node["path"].replace(b"\\", b"/").split(b"/")[-1][:-4]
                if (re.match(rb"^[A-Za-z]:[\\/]", path)
                    and path.replace(b"\\", b"/").split(b"/")[-1].lower() == stem.lower()+b".cbf"
                    and node["path"] == stem+b".can"):
                    path = str(staged_cfg.parent).encode("utf-8") + b"\\" + stem + b".cbf"
            elif re.match(rb"^[A-Za-z]:[\\/]", path) and path.replace(b"\\",b"/").split(b"/")[-1].lower()==source_root.name.encode("utf-8").lower():
                path = str(staged_cfg.parent).encode("utf-8")
            left = len(body) - len(body.lstrip(b" \t"))
            right = left + len(path)
            lines[index] = (
                body[:left] + _relocate_path(path, source_root, staged_cfg.parent)
                + body[right:] + ending
            )

    updated = b"".join(lines)
    updated_lower = updated.lower()
    for separator in ("\\", "/"):
        prefix = str(source_root).replace("\\", separator).replace("/", separator)
        prefix = prefix.rstrip("/\\") + separator
        for encoding in (*_CFG_PATH_CODECS, "utf-16-le"):
            try:
                marker = prefix.encode(encoding).lower()
            except UnicodeEncodeError:
                continue
            position = updated_lower.find(marker)
            if position >= 0:
                line_number = updated.count(b"\n", 0, position) + 1
                raise ValueError(
                    f"工程副本第 {line_number} 行仍含未识别的原目录路径。"
                    "已停止打开副本，以免访问原工程。"
                )
    if updated != original:
        staged_cfg.write_bytes(updated)


def _is_compiler_output(lines: list[bytes], index: int) -> bool:
    # CANoe 13 stores the CAPL node CBF path two lines after its .can record.
    if index < 2 or not lines[index].strip().lower().endswith(b".cbf"):
        return False
    if lines[index - 1].strip() != b"1":
        return False
    source = _CFG_FILENAME.fullmatch(lines[index - 2].rstrip(b"\r\n"))
    return bool(source and source["path"].lower().endswith(b".can"))


def _relocate_path(raw: bytes, source_root: Path, staged_root: Path) -> bytes:
    for encoding in _CFG_PATH_CODECS:
        try:
            path = Path(raw.decode(encoding))
        except UnicodeDecodeError:
            continue
        if not path.is_absolute() or not path.is_relative_to(source_root):
            continue
        relative = path.relative_to(source_root)
        if ".." in relative.parts:
            raise ValueError(f"工程路径包含无法安全重定位的上级引用：{path}")
        return str(staged_root / relative).encode(encoding)
    return raw


def _check_path(path: Path, *, allow_missing: bool = False) -> None:
    for component in (*reversed(path.parents), path):
        try:
            _plain_mode(component)
        except FileNotFoundError:
            if not allow_missing:
                raise
            break


def _plain_mode(path: Path) -> int:
    metadata = path.lstat()
    if stat.S_ISLNK(metadata.st_mode) or (
        getattr(metadata, "st_file_attributes", 0) & _REPARSE_POINT
    ):
        raise ValueError(f"工程副本不支持符号链接或重解析点：{path}")
    return metadata.st_mode


def _copy_tree(source: Path, destination: Path) -> None:
    for item in source.iterdir():
        if item.name.casefold() in _IGNORED_NAMES:
            continue
        target = destination / item.name
        mode = _plain_mode(item)
        if stat.S_ISDIR(mode):
            target.mkdir()
            _copy_tree(item, target)
        elif stat.S_ISREG(mode):
            shutil.copyfile(item, target, follow_symlinks=False)
            _plain_mode(target)
        else:
            raise ValueError(f"工程副本仅支持普通文件和目录：{item}")


def _remove_failed_copy(run_dir: Path, runtime_root: Path) -> None:
    try:
        _check_path(run_dir)
        resolved = run_dir.resolve(strict=True)
        if resolved == run_dir and resolved.parent == runtime_root:
            shutil.rmtree(resolved)
    except (OSError, ValueError):
        # Keep the staging exception as the error reported to the caller.
        pass
