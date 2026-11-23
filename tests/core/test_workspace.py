"""workspace.py 单元测试: 课程目录命名与管理区布局."""

import os

import pytest

from shuimu.core.workspace import (
    course_workspace_dir,
    ensure_course_workspace_dir,
    sanitize_course_dir_name,
)


class TestSanitizeCourseDirName:
    """课程名 -> 目录名."""

    def test_plain_name_unchanged(self):
        """普通中文名与英文名原样保留."""
        assert sanitize_course_dir_name("高等数学") == "高等数学"
        assert sanitize_course_dir_name("CS101 Intro") == "CS101 Intro"

    def test_illegal_chars_replaced(self):
        """路径分隔符与 Windows 非法字符被替换."""
        assert "/" not in sanitize_course_dir_name("a/b\\c:d")
        assert "*" not in sanitize_course_dir_name("作业*重点?\"<>|")

    def test_control_chars_and_whitespace(self):
        """控制符替换, 连续空白折叠, 首尾空白去除."""
        assert sanitize_course_dir_name("  多  个\t空格 ") == "多 个 空格"
        assert sanitize_course_dir_name("a\nb") == "a b"

    def test_dots_stripped(self):
        """结尾点/空格去除, 点开头的隐藏目录样式去除."""
        assert sanitize_course_dir_name("课程. ") == "课程"
        assert sanitize_course_dir_name(".hidden") == "hidden"
        assert sanitize_course_dir_name(".._x") == "_x"

    def test_empty_falls_back(self):
        """空/全非法名回退通用名, 保证路径可建."""
        assert sanitize_course_dir_name("") == "课程"
        assert sanitize_course_dir_name("///") == "课程"
        assert sanitize_course_dir_name(None) == "课程"


class TestWorkspaceDirs:
    """管理区目录路径与建盘."""

    def test_course_workspace_dir_joins_sanitized(self):
        """路径 = 根目录拼接清洗后的课程名."""
        assert course_workspace_dir(
            "/ws", "高数/下") == os.path.join("/ws", "高数 下")

    def test_ensure_creates_nested(self, tmp_path):
        """建目录含缺失的上级, 幂等可重复."""
        root = tmp_path / "ws"
        path = ensure_course_workspace_dir(str(root), "高等数学")
        assert os.path.isdir(path)
        again = ensure_course_workspace_dir(str(root), "高等数学")
        assert again == path  # 已存在不报错

    def test_ensure_raises_on_file_conflict(self, tmp_path):
        """同名位置被文件占用时上抛 OSError(调用方决定降级)."""
        blocked = tmp_path / "blocked"
        blocked.write_text("x", encoding="utf-8")
        with pytest.raises(OSError):
            ensure_course_workspace_dir(str(tmp_path), "blocked")
