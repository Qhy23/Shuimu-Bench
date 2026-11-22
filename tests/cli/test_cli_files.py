"""cli.py 文件操作子命令测试: cp/mv/rm/rename/mkdir/undo/import-dir.

自 test_cli.py 分出 (2026-11-21, 文件超 1000 行按域拆分).
"""

from copy import deepcopy

import pytest

from shuimu.cli import main
from shuimu.core.config import DEFAULTS


def run(capsys, db, *argv):
    """执行 CLI 并返回 (退出码, stdout)."""
    code = main(["--db", db, *argv])
    return code, capsys.readouterr().out


def run_full(capsys, db, *argv):
    """执行 CLI 并返回 (退出码, stdout, stderr)."""
    code = main(["--db", db, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture()
def db(tmp_path):
    """每个测试用独立数据库."""
    return str(tmp_path / "cli.db")





@pytest.fixture()
def trash_cfg(tmp_path, monkeypatch):
    """隔离的回收站目录配置(rm 等删除动作不落真实系统回收站)."""
    cfg = deepcopy(DEFAULTS)
    cfg["fileops"]["trash_dir"] = str(tmp_path / "trash")
    monkeypatch.setattr("shuimu.core.controller.load_config", lambda: cfg)


class TestFileCommands:
    """文件操作子命令(cp/mv/rm/rename/mkdir/undo/import-dir)."""

    def test_cp_and_mv(self, capsys, db, tmp_path):
        """cp 落副本源保留, mv 源消失."""
        dst = tmp_path / "dst"
        dst.mkdir()
        src = tmp_path / "a.txt"
        src.write_text("x")
        code, _out = run(capsys, db, "cp", str(src), str(dst))
        assert code == 0 and (dst / "a.txt").exists() and src.exists()
        code, _out = run(capsys, db, "mv", str(src), str(dst))
        assert code == 0 and not src.exists()

    def test_cp_conflict_default_rename(self, capsys, db, tmp_path):
        """默认策略: 重名自动加 _1."""
        dst = tmp_path / "dst"
        dst.mkdir()
        (dst / "a.txt").write_text("old")
        src = tmp_path / "a.txt"
        src.write_text("new")
        code, _out = run(capsys, db, "cp", str(src), str(dst))
        assert code == 0
        assert (dst / "a_1.txt").read_text() == "new"
        assert (dst / "a.txt").read_text() == "old"

    def test_cp_on_conflict_skip(self, capsys, db, tmp_path):
        """skip: 全部冲突 -> 失败退出 2, 目标不动."""
        dst = tmp_path / "dst"
        dst.mkdir()
        (dst / "a.txt").write_text("old")
        src = tmp_path / "a.txt"
        src.write_text("new")
        code, _out, err = run_full(capsys, db, "cp", str(src), str(dst),
                                   "--on-conflict", "skip")
        assert code == 2 and "已跳过全部项目" in err
        assert (dst / "a.txt").read_text() == "old"

    @pytest.mark.usefixtures("trash_cfg")
    def test_cp_on_conflict_overwrite(self, capsys, db, tmp_path):
        """overwrite: 旧文件入隔离回收站, 新内容落位."""
        dst = tmp_path / "dst"
        dst.mkdir()
        (dst / "a.txt").write_text("old")
        src = tmp_path / "a.txt"
        src.write_text("new")
        code, _out = run(capsys, db, "cp", str(src), str(dst),
                          "--on-conflict", "overwrite")
        assert code == 0
        assert (dst / "a.txt").read_text() == "new"
        assert (tmp_path / "trash" / "files" / "a.txt").read_text() == "old"

    def test_cp_dst_missing(self, capsys, db, tmp_path):
        """目标目录不存在 -> 失败退出 2."""
        f = tmp_path / "a.txt"
        f.write_text("x")
        code, _out, err = run_full(capsys, db, "cp", str(f),
                                   str(tmp_path / "no-such-dir"))
        assert code == 2 and "目标目录不存在" in err

    @pytest.mark.usefixtures("trash_cfg")
    def test_rm_confirm_then_yes(self, capsys, db, tmp_path, monkeypatch):
        """默认交互确认, 拒绝不动作; --yes 直接移入回收站."""
        f = tmp_path / "a.txt"
        f.write_text("x")
        monkeypatch.setattr("builtins.input", lambda _p: "n")
        code, _out, err = run_full(capsys, db, "rm", str(f))
        assert code == 2 and f.exists() and "已取消" in err
        code, _out = run(capsys, db, "rm", str(f), "--yes")
        assert code == 0 and not f.exists()

    def test_rename_and_mkdir(self, capsys, db, tmp_path):
        """rename 同目录改名; mkdir 缺省名重名自动加 _1."""
        f = tmp_path / "a.txt"
        f.write_text("x")
        code, _out = run(capsys, db, "rename", str(f), "b.txt")
        assert code == 0 and (tmp_path / "b.txt").exists()
        code, _out = run(capsys, db, "mkdir", str(tmp_path), "资料")
        assert code == 0 and (tmp_path / "资料").is_dir()
        code, _out = run(capsys, db, "mkdir", str(tmp_path), "资料")
        assert code == 0 and (tmp_path / "资料_1").is_dir()

    @pytest.mark.usefixtures("trash_cfg")
    def test_undo_in_repl(self, capsys, db, tmp_path, monkeypatch):
        """undo 须在同一会话(REPL)内: rm 后 undo 文件恢复."""
        f = tmp_path / "a.txt"
        f.write_text("x")
        inputs = iter([f"rm {f} --yes", "undo", "exit"])
        monkeypatch.setattr("builtins.input", lambda _: next(inputs))
        code = main(["--db", db])
        out = capsys.readouterr().out
        assert code == 0 and f.exists()
        assert "已撤销删除" in out

    def test_undo_single_shot_empty(self, capsys, db):
        """单次调用(独立进程)撤销栈为空 -> 失败退出 2."""
        code, _out, err = run_full(capsys, db, "undo")
        assert code == 2 and "没有可撤销的操作" in err

    def test_import_dir(self, capsys, db, tmp_path):
        """import-dir: 递归建虚拟文件夹并登记文件索引."""
        run(capsys, db, "add-course", "AI 编程")
        root = tmp_path / "hw"
        (root / "sub").mkdir(parents=True)
        (root / "a.pdf").write_text("x")
        (root / "sub" / "b.pdf").write_text("y")
        code, out = run(capsys, db, "import-dir", "1", str(root))
        assert code == 0 and "导入" in out
        code, out = run(capsys, db, "resources", "1")
        assert "a.pdf" in out and "b.pdf" in out

    def test_import_dir_not_found(self, capsys, db, tmp_path):
        """课程或目录不存在 -> 失败退出 2."""
        run(capsys, db, "add-course", "AI 编程")
        code, _out, _err = run_full(capsys, db, "import-dir", "9",
                                     str(tmp_path))
        assert code == 2
