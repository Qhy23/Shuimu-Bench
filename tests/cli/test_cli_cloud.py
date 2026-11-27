"""CLI 云盘子命令测试: cloud-download 按结构下载 (2026-11-24 todo#6)."""


import re

import pytest

from shuimu.cli import main
from shuimu.core.cloud import CLOUD_ORIGIN, file_download_url
from tests.cli.test_cli import campus_cli as cloud_cli  # pylint: disable=unused-import
from tests.core.test_cloud import (
    TOKEN,
    add_dirents,
    add_share_page,
    dir_row,
)


def _run(capsys, db, *argv):
    """执行 CLI 并返回 (退出码, stdout, stderr)."""
    code = main(["--db", db, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture()
def db(tmp_path):
    """每个测试用独立数据库."""
    return str(tmp_path / "cli.db")


def _seed(transport, tmp_path):
    """浏览 + 下载路由与一门带真实目录的课程; 返回课程 real_dir."""
    add_share_page(transport, title="下载库")
    add_dirents(transport, [dir_row("下载课")])
    add_dirents(transport, [
        {"is_dir": False, "file_name": "讲义.txt",
         "file_path": "/下载课/讲义.txt", "size": 1},
        dir_row("子", parent="/下载课/"),
        {"is_dir": False, "file_name": "文.pdf",
         "file_path": "/下载课/子/文.pdf", "size": 1},
    ])
    add_dirents(transport, [
        {"is_dir": False, "file_name": "文.pdf",
         "file_path": "/下载课/子/文.pdf", "size": 1}], path="/下载课/子/")
    for index, (fpath, payload) in enumerate(
            {"/下载课/讲义.txt": b"x", "/下载课/子/文.pdf": b"p"}.items()):
        transport.add("GET", file_download_url(TOKEN, fpath),
                      status=302, location=f"/seafhttp/files/f{index}")
        transport.add("GET", f"{CLOUD_ORIGIN}/seafhttp/files/f{index}",
                      headers=[("Content-Type", "application/pdf")],
                      content=payload)
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    return str(real_dir)


class TestCloudDownloadCommand:
    """cloud-download: 默认落课程真实文件目录."""

    def test_download_default_real_dir(self, capsys, db, cloud_cli,
                                       tmp_path):
        """缺省 --out: 落课程真实目录, 结构保留."""
        real_dir = _seed(cloud_cli, tmp_path)
        _run(capsys, db, "plugin-enable", "cloud", "--yes")
        _run(capsys, db, "add-course", "下载课", "--dir", real_dir)
        code, out, err = _run(capsys, db, "cloud-download",
                              f"https://cloud.tsinghua.edu.cn/d/{TOKEN}/",
                              "--path", "/下载课/")
        assert code == 0, err
        assert "3 个文件 1 个文件夹" in out
        assert (tmp_path / "real" / "讲义.txt").read_text() == "x"
        assert (tmp_path / "real" / "子" / "文.pdf").read_bytes() == b"p"

    def test_download_explicit_out(self, capsys, db, cloud_cli, tmp_path):
        """--out 指定落点."""
        real_dir = _seed(cloud_cli, tmp_path)
        custom = tmp_path / "custom"
        custom.mkdir()
        _run(capsys, db, "plugin-enable", "cloud", "--yes")
        _run(capsys, db, "add-course", "下载课", "--dir", real_dir)
        code, _out, _err = _run(
            capsys, db, "cloud-download",
            f"https://cloud.tsinghua.edu.cn/d/{TOKEN}/",
            "--path", "/下载课/", "--out", str(custom))
        assert code == 0
        assert (custom / "讲义.txt").exists()

    def test_download_unknown_path(self, capsys, db, cloud_cli, tmp_path):
        """未匹配路径退出 2."""
        real_dir = _seed(cloud_cli, tmp_path)
        _run(capsys, db, "plugin-enable", "cloud", "--yes")
        _run(capsys, db, "add-course", "下载课", "--dir", real_dir)
        code, _out, err = _run(
            capsys, db, "cloud-download",
            f"https://cloud.tsinghua.edu.cn/d/{TOKEN}/",
            "--path", "/不存在/")
        assert code == 2 and "未匹配" in err


class TestCloudMountManual:
    """cloud-mount --only --course: 手动挂载未匹配目录 (2026-11-27)."""

    def _seed_group(self, transport):
        """三层树: 课组目录未匹配, 内部课程与本地课同名."""
        add_share_page(transport, title="三层库")
        add_dirents(transport, [dir_row("专业课")])
        add_dirents(transport, [dir_row("课组一", parent="/专业课/")],
                    path="/专业课/")
        add_dirents(transport, [dir_row("核电子学", parent="/专业课/课组一/")],
                    path="/专业课/课组一/")

    def test_manual_mount_group_dir(self, capsys, db, cloud_cli):
        """未匹配的课组目录手动挂到指定课程."""
        self._seed_group(cloud_cli)
        _run(capsys, db, "plugin-enable", "cloud", "--yes")
        _code, out, _err = _run(capsys, db, "add-course", "核电子学")
        course_id = re.search(r"#(\d+)", out).group(1)
        code, out, err = _run(
            capsys, db, "cloud-mount",
            f"https://cloud.tsinghua.edu.cn/d/{TOKEN}/",
            "--only", "/专业课/课组一/", "--course", course_id)
        assert code == 0, err
        assert "课组一 -> 核电子学" in out

    def test_course_without_only_rejected(self, capsys, db, cloud_cli):
        """--course 不与 --only 搭配: 退出 2."""
        self._seed_group(cloud_cli)
        _run(capsys, db, "plugin-enable", "cloud", "--yes")
        code, _out, err = _run(
            capsys, db, "cloud-mount",
            f"https://cloud.tsinghua.edu.cn/d/{TOKEN}/",
            "--course", "1")
        assert code == 2 and "--only" in err
