from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.core.project_workspace import stage_project


class ProjectWorkspaceTest(TestCase):
    def test_stages_independent_copies_with_local_dependencies(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "original"
            project.mkdir()
            source = project / "Demo.cfg"
            config = b'database="inputs/demo.dbc"\r\n'
            source.write_bytes(config)
            (project / "inputs").mkdir()
            (project / "inputs" / "demo.dbc").write_bytes(b"database")
            for name in (".git", ".venv", "cache", "__pycache__"):
                (project / name).mkdir()
                (project / name / "generated").write_bytes(b"ignored")

            runtime = root / "runtime"
            staged = stage_project(source, runtime_root=runtime)
            second = stage_project(source, runtime_root=runtime)

            self.assertEqual(staged.parent.parent, runtime.resolve())
            self.assertNotEqual(staged.parent, second.parent)
            self.assertEqual(staged.read_bytes(), config)
            self.assertEqual((staged.parent / "inputs" / "demo.dbc").read_bytes(), b"database")
            self.assertEqual({p.name for p in staged.parent.iterdir()}, {"Demo.cfg", "inputs"})
            staged.write_bytes(b"changed runtime config")
            self.assertEqual(source.read_bytes(), config)
            self.assertEqual(second.read_bytes(), config)

    def test_relocates_known_canoe_fields_only_in_copy(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            project = root / "原工程"
            project.mkdir()
            source = project / "Demo.cfg"

            def config(directory: Path) -> bytes:
                return (
                    f'<VFileName V9 QL> 1 "{directory / "network.dbc"}" \r\n'
                    '<VFileName V9 QL> 1 "node.can" \r\n'
                    '1\r\n'
                    f'{directory / "node.cbf"}\r\n'
                    '<< default >>\r\n'
                    f'{directory}\r\n'
                    'End_Of_Object VNETOptionsStreamer 3\r\n'
                ).encode("utf-8") + b"\xff unchanged payload\r\n"

            source.write_bytes(config(project))
            staged = stage_project(source, runtime_root=root / "runtime")

            self.assertEqual(staged.read_bytes(), config(staged.parent))
            self.assertEqual(source.read_bytes(), config(project))
            self.assertFalse((project / "node.cbf").exists())

    def test_rejects_unrecognized_reference_into_source(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            project = root / "original"
            project.mkdir()
            source = project / "Demo.cfg"
            original = f'opaque="{project / "output.cbf"}"'.encode("utf-8")
            source.write_bytes(original)
            runtime = root / "runtime"

            with self.assertRaisesRegex(ValueError, "第 1 行仍含未识别"):
                stage_project(source, runtime_root=runtime)

            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(list(runtime.iterdir()), [])

    def test_rejects_runtime_inside_source_before_creating_it(self) -> None:
        with TemporaryDirectory() as folder:
            project = Path(folder)
            source = project / "Demo.cfg"
            source.touch()
            runtime = project / "runtime"

            with self.assertRaisesRegex(ValueError, "不能重叠"):
                stage_project(source, runtime_root=runtime)

            self.assertFalse(runtime.exists())

    def test_rejects_external_link_and_discards_partial_copy(self) -> None:
        with TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "original"
            project.mkdir()
            source = project / "Demo.cfg"
            source.touch()
            external = root / "external.dbc"
            external.write_bytes(b"external")
            try:
                (project / "linked.dbc").symlink_to(external)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"Symbolic links are unavailable: {exc}")

            runtime = root / "runtime"
            with self.assertRaisesRegex(ValueError, "符号链接或重解析点"):
                stage_project(source, runtime_root=runtime)

            self.assertEqual(list(runtime.iterdir()), [])
            self.assertEqual(external.read_bytes(), b"external")
