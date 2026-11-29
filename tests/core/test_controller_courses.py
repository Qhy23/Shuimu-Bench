"""课程真实文件目录 controller 测试: 建课/修改/回填(2026-11-23)."""

import json
import os

from shuimu.core import config as config_module
from shuimu.core.controller import Controller
from shuimu.core.storage import Storage
from tests.core.test_controller import ctl


def _ws_root():
    """本组的管理区根(conftest 隔离到 tmp, 经模块属性命中补丁)."""
    return config_module.default_courses_workspace()


class TestCourseRealDir:
    """课程真实文件目录: 建课自动建目录, 显式选择, 修改与查询."""

    def test_add_course_creates_workspace_dir(self, ctl):
        """默认: 管理区内自动建同名目录并记录为 real_dir."""
        result = ctl.add_course("高等数学")
        assert result.ok
        real_dir = result.detail["real_dir"]
        assert real_dir == os.path.join(_ws_root(), "高等数学")
        assert os.path.isdir(real_dir)
        assert ctl.course_real_dir(result.detail["course_id"]) == real_dir
        assert "文件目录" in result.message
        ops = ctl.storage.list_operations()
        assert ops[0]["action"] == "add_course"
        assert json.loads(ops[0]["detail"])["real_dir"] == real_dir

    def test_add_course_explicit_dir(self, ctl, tmp_path):
        """显式指定现有目录: 记录该目录, 管理区同名目录仍建出(默认选项)."""
        chosen = tmp_path / "my-course"
        chosen.mkdir()
        result = ctl.add_course("线性代数", real_dir=str(chosen))
        assert result.ok
        assert result.detail["real_dir"] == str(chosen)
        assert os.path.isdir(os.path.join(_ws_root(), "线性代数"))

    def test_add_course_rejects_missing_dir(self, ctl, tmp_path):
        """显式目录不存在: 拒绝且不建课不建目录."""
        result = ctl.add_course("新课", real_dir=str(tmp_path / "nope"))
        assert not result.ok and "目录不存在" in result.message
        assert ctl.storage.list_courses() == [] or all(
            row["name"] != "新课" for row in ctl.storage.list_courses())

    def test_add_course_duplicate_name(self, ctl):
        """重名拒绝(此前会撞 UNIQUE 裸抛), 且不预建目录."""
        assert ctl.add_course("同一门课").ok
        result = ctl.add_course("同一门课")
        assert not result.ok and "课程已存在" in result.message
        assert not os.path.exists(os.path.join(_ws_root(),
                                               "同一门课", "x"))

    def test_add_course_dir_failure_degrades(self, ctl, tmp_path, monkeypatch):
        """管理区建盘失败: 课程仍建立, real_dir 留空."""
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        monkeypatch.setattr(
            "shuimu.core.controller.workspace_root_value",
            lambda cfg: str(blocker / "courses"))
        result = ctl.add_course("无盘课程")
        assert result.ok and result.detail["real_dir"] == ""
        assert "文件目录" not in result.message

    def test_prepare_course_dir(self, ctl):
        """预建目录返回路径(GUI 选择器定位用); 空名返回空."""
        path = ctl.prepare_course_dir("预备课")
        assert path == os.path.join(_ws_root(), "预备课")
        assert os.path.isdir(path)
        assert ctl.prepare_course_dir("  ") == ""

    def test_set_course_real_dir(self, ctl, tmp_path):
        """修改目录: 须为现有目录, 留痕, course_real_dir 同步."""
        cid = ctl.add_course("可改课").detail["course_id"]
        new_dir = tmp_path / "elsewhere"
        new_dir.mkdir()
        result = ctl.set_course_real_dir(cid, str(new_dir))
        assert result.ok
        assert ctl.course_real_dir(cid) == str(new_dir)
        assert ctl.storage.list_operations()[0]["action"] == \
            "set_course_real_dir"
        bad = ctl.set_course_real_dir(cid, str(tmp_path / "nope"))
        assert not bad.ok and "目录不存在" in bad.message
        unknown = ctl.set_course_real_dir(999, str(new_dir))
        assert not unknown.ok and "课程不存在" in unknown.message


class TestRealDirBackfill:
    """存量课程 real_dir 回填(Controller 打开时, 幂等迁移)."""

    def test_backfill_legacy_courses(self, tmp_path, monkeypatch):
        """2026-11-23 前建的课无 real_dir: 新 Controller 打开即补齐."""
        monkeypatch.setattr("shuimu.core.controller.template_links_path",
                            lambda: str(tmp_path / "no-template.yaml"))
        storage = Storage(str(tmp_path / "bf.db"))
        cid = storage.add_course("存量课")          # real_dir 为空
        storage.close()
        storage = Storage(str(tmp_path / "bf.db"))
        controller = Controller(
            storage, schedule_path=str(tmp_path / "s.yaml"),
            links_path=str(tmp_path / "links.yaml"))
        try:
            expected = os.path.join(_ws_root(), "存量课")
            assert controller.course_real_dir(cid) == expected
            assert os.path.isdir(expected)
            # 幂等: 已有目录的课程不再动
            controller._backfill_course_real_dirs()  # pylint: disable=protected-access
            assert controller.course_real_dir(cid) == expected
        finally:
            storage.close()

    def test_backfill_dir_failure_keeps_empty(self, tmp_path, monkeypatch):
        """管理区不可写: real_dir 保持空串, 下次启动重试."""
        monkeypatch.setattr("shuimu.core.controller.template_links_path",
                            lambda: str(tmp_path / "no-template.yaml"))
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        monkeypatch.setattr(
            "shuimu.core.controller.workspace_root_value",
            lambda cfg: str(blocker / "courses"))
        storage = Storage(str(tmp_path / "bf2.db"))
        controller = Controller(
            storage, schedule_path=str(tmp_path / "s2.yaml"),
            links_path=str(tmp_path / "links2.yaml"))
        try:
            for row in controller.storage.list_courses():
                assert controller.course_real_dir(row["id"]) == ""
        finally:
            storage.close()


class TestAddCourseImportsContents:
    """建课指定目录时内容递归导入左栏 (2026-11-24 todo#4)."""

    def test_explicit_dir_imported_with_structure(self, ctl, tmp_path):
        """指定目录: 顶层同名文件夹 + 子目录/文件结构一致, 双留痕."""
        src = tmp_path / "资料"
        (src / "第一章").mkdir(parents=True)
        (src / "讲义.txt").write_text("x", encoding="utf-8")
        (src / "第一章" / "a.pdf").write_text("p", encoding="utf-8")
        result = ctl.add_course("导入课", real_dir=str(src))
        assert result.ok
        cid = result.detail["course_id"]
        # as_root: 不建"资料"同名包裹文件夹, 子目录直接在课程根
        assert result.detail["imported"] == {"folders": 1, "files": 2,
                                             "skipped": 0}
        assert "已导入 1 个文件夹 2 个文件" in result.message
        folders = {row["name"]: row for row in
                   ctl.storage.list_folders(cid)}
        assert set(folders) == {"第一章"}
        assert folders["第一章"]["parent_id"] is None
        paths = {row["path_or_url"] for row in
                 ctl.storage.list_resources(cid)}
        assert paths == {str(src / "讲义.txt"),
                         str(src / "第一章" / "a.pdf")}
        actions = [op["action"] for op in ctl.storage.list_operations()]
        assert "add_course" in actions and "import_directory" in actions

    def test_default_dir_not_imported(self, ctl):
        """缺省(管理区自动目录)不触发导入: 新目录为空, 语义留给显式指定."""
        result = ctl.add_course("默认课")
        assert result.ok
        assert "imported" not in result.detail
        assert "已导入" not in result.message
        assert ctl.storage.list_folders(result.detail["course_id"]) == []
