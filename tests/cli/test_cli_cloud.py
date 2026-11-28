"""CLI 云盘子命令测试: cloud-download 按结构下载 (2026-11-24 todo#6)."""


import json
import re

import pytest

from shuimu.cli import main
from shuimu.core.campus_net import MemoryTransport
from shuimu.core.cloud import CLOUD_ORIGIN, file_download_url
from tests.cli.test_cli import campus_cli as cloud_cli  # pylint: disable=unused-import
from tests.core.test_cloud import (
    TOKEN,
    add_dirents,
    add_share_page,
    dir_row,
)
from tests.core.test_campus_catalog import (
    PAGE1_URL,
    PAGE2_URL,
    ROWS_PAGE1,
    ROWS_PAGE2,
    catalog_html,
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


@pytest.fixture()
def catalog_cli(tmp_path, monkeypatch):
    """名录 CLI 隔离: 会话/名录路径, 预写已登录会话 (learn_cli 同款)."""
    transport = MemoryTransport()
    monkeypatch.setattr("shuimu.core.pluginman.default_plugins_state_path",
                        lambda: str(tmp_path / "plugins.yaml"))
    monkeypatch.setattr("shuimu.core.pluginman.external_plugins_dir",
                        lambda: str(tmp_path / "ext-plugins"))
    monkeypatch.setattr("shuimu.core.controller.default_campus_session_path",
                        lambda: str(tmp_path / "campus-session.json"))
    monkeypatch.setattr(
        "shuimu.core.controller.default_campus_fingerprint_path",
        lambda: str(tmp_path / "campus-fingerprint"))
    monkeypatch.setattr(
        "shuimu.core.campus_actions.default_course_catalog_path",
        lambda: str(tmp_path / "course-catalog.yaml"))
    monkeypatch.setattr("shuimu.core.controller.UrllibTransport",
                        lambda: transport)
    with open(tmp_path / "campus-session.json", "w",
              encoding="utf-8") as f:
        json.dump({"username": "u", "cookies": {}}, f)
    return transport


class TestCampusCatalogCommands:
    """campus-catalog / campus-catalog-refresh (2026-11-28)."""

    @pytest.mark.usefixtures("catalog_cli")
    def test_catalog_status_without_file(self, capsys, db):
        """无缓存: 提示未生成, 退出 0."""
        code, out, err = _run(capsys, db, "campus-catalog")
        assert code == 0, err
        assert "未生成" in out

    def test_catalog_refresh_flow(self, capsys, db, catalog_cli):
        """刷新指定学期: 落缓存, 状态可查 (假 transport 两页)."""
        assert catalog_cli is not None
        catalog_cli.add("GET", PAGE1_URL,
                        content=catalog_html(ROWS_PAGE1).encode("gbk"))
        catalog_cli.add("GET", PAGE2_URL,
                        content=catalog_html(ROWS_PAGE2,
                                             page=2).encode("gbk"))
        _run(capsys, db, "plugin-enable", "campus", "--yes")
        code, out, err = _run(capsys, db, "campus-catalog-refresh",
                              "--semester", "2026-2027-1")
        assert code == 0, err
        assert "3 门" in out
        code, out, _err = _run(capsys, db, "campus-catalog")
        assert "2026-2027-1" in out and "3 门" in out
