"""CLI 课程真实文件目录子命令测试: add-course --dir / set-course-dir."""

import os

import pytest

from shuimu.cli import main
from shuimu.core import config as config_module


def run_full(capsys, db, *argv):
    """执行 CLI 并返回 (退出码, stdout, stderr)."""
    code = main(["--db", db, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture()
def db(tmp_path):
    """每个测试用独立数据库."""
    return str(tmp_path / "cli.db")

class TestCourseRealDirCommands:
    """课程真实文件目录相关子命令."""

    def test_add_course_default_workspace_dir(self, capsys, db):
        """缺省 --dir: 管理区自动建同名目录并记录."""
        code, out, _err = run_full(capsys, db, "add-course", "高等数学")
        assert code == 0 and "文件目录" in out
        expected = os.path.join(
            config_module.default_courses_workspace(), "高等数学")
        assert os.path.isdir(expected)
        code, out, _err = run_full(capsys, db, "courses")
        assert f"文件目录: {expected}" in out

    def test_add_course_with_dir(self, capsys, db, tmp_path):
        """--dir 指定现有目录: 记录该目录."""
        target = tmp_path / "math"
        target.mkdir()
        code, out, _err = run_full(capsys, db, "add-course", "高数",
                                   "--dir", str(target))
        assert code == 0 and str(target) in out

    def test_add_course_missing_dir(self, capsys, db, tmp_path):
        """--dir 不存在: 退出 2 不建课."""
        code, _out, err = run_full(
            capsys, db, "add-course", "新课", "--dir",
            str(tmp_path / "nope"))
        assert code == 2 and "目录不存在" in err
        code, out, _err = run_full(capsys, db, "courses")
        assert "新课" not in out

    def test_add_course_duplicate(self, capsys, db):
        """重名: 退出 2 提示已存在(不再裸抛 UNIQUE)."""
        run_full(capsys, db, "add-course", "重复课")
        code, _out, err = run_full(capsys, db, "add-course", "重复课")
        assert code == 2 and "课程已存在" in err

    def test_set_course_dir(self, capsys, db, tmp_path):
        """set-course-dir 修改并回显."""
        run_full(capsys, db, "add-course", "改目录课")
        new_dir = tmp_path / "elsewhere"
        new_dir.mkdir()
        code, out, _err = run_full(capsys, db, "set-course-dir", "2",
                                   str(new_dir))
        assert code == 0 and "已设" in out
        code, out, _err = run_full(capsys, db, "courses")
        assert str(new_dir) in out

    def test_set_course_dir_bad_path(self, capsys, db, tmp_path):
        """set-course-dir 目录不存在/课程不存在: 退出 2."""
        run_full(capsys, db, "add-course", "课")
        code, _out, err = run_full(
            capsys, db, "set-course-dir", "2", str(tmp_path / "nope"))
        assert code == 2 and "目录不存在" in err
        code, _out, err = run_full(
            capsys, db, "set-course-dir", "99", str(tmp_path))
        assert code == 2 and "课程不存在" in err


class TestAddCourseImport:
    """add-course --dir: 目录内容随建课导入左栏 (2026-11-24 todo#4)."""

    def test_import_reported_and_listed(self, capsys, db, tmp_path):
        """导入计数出现在输出, resources 可见条目."""
        src = tmp_path / "src"
        (src / "d").mkdir(parents=True)
        (src / "f.txt").write_text("x", encoding="utf-8")
        (src / "d" / "g.pdf").write_text("p", encoding="utf-8")
        code, out, _err = run_full(capsys, db, "add-course", "导入课",
                                   "--dir", str(src))
        assert code == 0 and "已导入 1 个文件夹 2 个文件" in out
        code, out, _err = run_full(capsys, db, "courses")
        assert "导入课" in out
        for token in (str(src / "f.txt"), str(src / "d" / "g.pdf")):
            code, out, _err = run_full(capsys, db, "resources", "2")
            assert token in out
