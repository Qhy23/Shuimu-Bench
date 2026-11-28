"""controller 云盘动作测试: 门禁/浏览/挂载(假 transport, 零真实账号)."""

import json

import pytest

from shuimu.core.campus_net import MemoryTransport, TransportError
from shuimu.core.campus_catalog import merge_semester, save_catalog
from shuimu.core.cloud import file_download_url, subdir_url
from tests.core.controllers import make_isolated_controller
from tests.core.test_cloud import (
    CLOUD_ORIGIN,
    SHARE_URL,
    TOKEN,
    add_dirents,
    add_share_page,
    dir_row,
)

TREE = {
    "/": [dir_row("专业核心课程")],
    "/专业核心课程/": [dir_row("核仪器原理", parent="/专业核心课程/"),
                  dir_row("无关目录", parent="/专业核心课程/")],
    "/专业核心课程/无关目录/": [],
}


class FlakyTransport(MemoryTransport):
    """全部请求抛 TransportError 的假 transport."""

    def fetch(self, url, method="GET", body=None, headers=None):
        raise TransportError(f"boom: {method} {url}")


def write_stub_plugin(tmp_path):
    """外部目录放最小 cloud 替身插件(controller 层测试与插件实现解耦)."""
    plugin_dir = tmp_path / "ext-plugins" / "cloud"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "manifest.yaml").write_text(
        "id: cloud\nname: 云盘替身\nversion: \"0.1.0\"\napi_version: 1\n"
        "description: controller 测试替身\nentry: plugin\n"
        "permissions: [network]\napplies_to: [app]\n", encoding="utf-8")
    (plugin_dir / "plugin.py").write_text(
        "\"\"\"替身: controller 测试不跑插件入口.\"\"\"\n\n\n"
        "def run(job):\n    raise NotImplementedError\n",
        encoding="utf-8")


def seed_tree(transport):
    """登记两级目录树路由."""
    add_share_page(transport, title="多课程资料库")
    for path, rows in TREE.items():
        add_dirents(transport, rows, path=None if path == "/" else path)


@pytest.fixture()
def ctl_cloud(tmp_path, monkeypatch):
    """云盘动作全隔离的 controller: 返回 (controller, transport, tmp_path).

    外部目录放 cloud 替身插件且默认未启用(门禁用例需要), 其余用例自行
    调用 enable().
    """
    monkeypatch.setattr("shuimu.core.controller.template_links_path",
                        lambda: str(tmp_path / "no-such-template.yaml"))
    monkeypatch.setattr(
        "shuimu.core.controller.default_campus_fingerprint_path",
        lambda: str(tmp_path / "campus-fingerprint"))
    write_stub_plugin(tmp_path)
    transport = MemoryTransport()
    controller, storage = make_isolated_controller(
        tmp_path, transport,
        catalog_path=str(tmp_path / "course-catalog.yaml"))
    yield controller, transport, tmp_path
    storage.close()


def enable_cloud(controller):
    """启用 cloud 插件(network 授权)."""
    controller.plugins.set_enabled("cloud", True)


def seed_courses(controller):
    """预置与目录同名的本地课程, 返回其 id."""
    return controller.storage.add_course("核仪器原理")


class TestCloudGate:
    """门禁."""

    def test_plugin_missing(self, ctl_cloud, monkeypatch):
        """未安装: 失败且零联网零留痕."""
        controller, transport, _ = ctl_cloud
        monkeypatch.setattr(controller.plugins, "get", lambda _pid: None)
        result = controller.cloud_browse(SHARE_URL)
        assert not result.ok
        assert "未安装" in result.message
        assert transport.requests == []

    def test_disabled_no_requests_no_trace(self, ctl_cloud):
        """未启用: 失败且零联网零留痕."""
        controller, transport, _ = ctl_cloud
        result = controller.cloud_mount(SHARE_URL)
        assert not result.ok
        assert "未启用" in result.message
        assert transport.requests == []
        assert all(row["action"] != "cloud_mount"
                   for row in controller.storage.list_operations())


class TestCloudBrowse:
    """浏览(只读, 不留痕)."""

    def test_browse_ok(self, ctl_cloud):
        """成功: 匹配明细入 detail, 零留痕."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        seed_courses(controller)
        seed_tree(transport)
        result = controller.cloud_browse(SHARE_URL)
        assert result.ok
        assert "多课程资料库" in result.message
        assert "匹配到课程 1 个" in result.message
        detail = result.detail
        assert detail["share"] == "多课程资料库"
        assert detail["token"] == SHARE_URL.rstrip("/").rsplit("/", 1)[-1]
        assert [m["name"] for m in detail["mounts"]] == ["核仪器原理"]
        assert detail["unmatched"] == \
            ["/专业核心课程/", "/专业核心课程/无关目录/"]
        assert all(row["action"] != "cloud_mount"
                   for row in controller.storage.list_operations())

    def test_browse_invalid_url_no_requests(self, ctl_cloud):
        """非法链接: 本地解析失败, 零请求."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        result = controller.cloud_browse("https://example.com/d/x/")
        assert not result.ok
        assert "不是清华云盘" in result.message
        assert transport.requests == []

    def test_browse_network_error(self, ctl_cloud):
        """网络异常: network_error 状态."""
        controller, _transport, _ = ctl_cloud
        enable_cloud(controller)

        def flaky_factory():
            return FlakyTransport()

        controller._campus_transport_factory = flaky_factory
        result = controller.cloud_browse(SHARE_URL)
        assert not result.ok
        assert result.detail["state"] == "network_error"

    def test_browse_404(self, ctl_cloud):
        """链接失效: cloud_error 状态."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        add_share_page(transport, status=404)
        result = controller.cloud_browse(SHARE_URL)
        assert not result.ok
        assert result.detail["state"] == "cloud_error"
        assert "不存在或已过期" in result.message

    def test_browse_subdir_scopes_scan(self, ctl_cloud):
        """?p= 链接: 只扫子树(根 dirents 未注册, 被请求即 AssertionError),
        detail 带 path/url, unmatched 含扫描根本身."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        seed_courses(controller)
        add_share_page(transport, title="多课程资料库")
        add_dirents(transport,
                    [dir_row("核仪器原理", parent="/专业核心课程/"),
                     dir_row("无关目录", parent="/专业核心课程/")],
                    path="/专业核心课程/")
        add_dirents(transport, [], path="/专业核心课程/无关目录/")
        result = controller.cloud_browse(
            subdir_url(TOKEN, "/专业核心课程/"))
        assert result.ok
        assert [m["path"] for m in result.detail["mounts"]] == \
            ["/专业核心课程/核仪器原理/"]
        assert result.detail["unmatched"] == \
            ["/专业核心课程/", "/专业核心课程/无关目录/"]
        assert result.detail["path"] == "/专业核心课程/"
        assert result.detail["url"] == subdir_url(TOKEN, "/专业核心课程/")
        assert "?p=" in result.detail["url"]

    def test_browse_subdir_root_matched_zero_dirents(self, ctl_cloud):
        """扫描根本身命中课程: 零 dirents 请求即完成浏览."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        course_id = controller.storage.add_course("专业核心课程")
        add_share_page(transport, title="多课程资料库")
        result = controller.cloud_browse(
            subdir_url(TOKEN, "/专业核心课程/"))
        assert result.ok
        assert result.detail["mounts"] == \
            [{"path": "/专业核心课程/", "name": "专业核心课程",
              "url": subdir_url(TOKEN, "/专业核心课程/"),
              "course_id": course_id,
              "course_name": "专业核心课程"}]
        assert result.detail["unmatched"] == []
        assert all("dirents" not in url
                   for _m, url, _b, _h in transport.requests)


class TestCloudMount:
    """挂载(登记 + 留痕)."""

    def test_mount_registers_and_traces(self, ctl_cloud):
        """成功: 资源登记(显示名为目录名) + cloud_mount 留痕."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        course_id = seed_courses(controller)
        seed_tree(transport)
        result = controller.cloud_mount(SHARE_URL)
        assert result.ok
        assert "新挂载 1" in result.message
        resources = controller.storage.list_resources(course_id)
        assert len(resources) == 1
        assert resources[0]["display_name"] == "核仪器原理"
        assert resources[0]["kind"] == "link"
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_mount"]
        assert len(ops) == 1
        params = json.loads(ops[0]["params"])
        assert params["url"] == SHARE_URL
        detail = json.loads(ops[0]["detail"])
        assert detail["mounted"][0]["dir"] == "核仪器原理"

    def test_mount_subdir_traces_canonical_url(self, ctl_cloud):
        """?p= 链接挂载: 留痕 url 记含 ?p= 的规范链接, 资源为子目录链接."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        course_id = seed_courses(controller)
        add_share_page(transport, title="多课程资料库")
        add_dirents(transport,
                    [dir_row("核仪器原理", parent="/专业核心课程/")],
                    path="/专业核心课程/")
        result = controller.cloud_mount(
            subdir_url(TOKEN, "/专业核心课程/"))
        assert result.ok
        resources = controller.storage.list_resources(course_id)
        assert resources[0]["path_or_url"] == \
            subdir_url(TOKEN, "/专业核心课程/核仪器原理/")
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_mount"]
        assert json.loads(ops[0]["params"])["url"] == \
            subdir_url(TOKEN, "/专业核心课程/")

    def test_mount_twice_idempotent(self, ctl_cloud):
        """重复挂载: 第二次全部 skipped, 不重复登记."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        course_id = seed_courses(controller)
        seed_tree(transport)
        assert controller.cloud_mount(SHARE_URL).ok
        transport2 = MemoryTransport()
        seed_tree(transport2)

        def second_factory():
            return transport2

        controller._campus_transport_factory = second_factory
        result = controller.cloud_mount(SHARE_URL)
        assert result.ok
        assert "新挂载 0" in result.message
        assert "已挂载 1" in result.message
        assert len(controller.storage.list_resources(course_id)) == 1
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_mount"]
        assert len(ops) == 2

    def test_mount_network_error_no_trace(self, ctl_cloud):
        """网络异常: 失败且不留痕."""
        controller, _transport, _ = ctl_cloud
        enable_cloud(controller)

        def flaky_factory():
            return FlakyTransport()

        controller._campus_transport_factory = flaky_factory
        result = controller.cloud_mount(SHARE_URL)
        assert not result.ok
        assert result.detail["state"] == "network_error"
        assert all(row["action"] != "cloud_mount"
                   for row in controller.storage.list_operations())


class TestCloudMountOne:
    """右键单独挂载 (2026-11-24 todo#5): 只登记指定目录."""

    TREE2 = {
        "/": [dir_row("课程A资料"), dir_row("课程B资料")],
    }

    def _seed_two(self, controller, transport):
        """两个匹配目录 + 两门同名课程."""
        add_share_page(transport, title="双课库")
        for path, rows in self.TREE2.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        id_a = controller.storage.add_course("课程A资料")
        id_b = controller.storage.add_course("课程B资料")
        return id_a, id_b

    def test_mount_one_registers_only_that_dir(self, ctl_cloud):
        """单挂载 /课程A资料: 只登记课程A, 课程B 不受影响."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        id_a, id_b = self._seed_two(controller, transport)
        result = controller.cloud_mount_one(SHARE_URL, "/课程A资料/")
        assert result.ok
        assert "课程A资料 -> 课程A资料" in result.message
        assert len(controller.storage.list_resources(id_a)) == 1
        assert controller.storage.list_resources(id_b) == []
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_mount"]
        assert json.loads(ops[0]["params"])["single"] == "/课程A资料/"

    def test_mount_one_idempotent_and_unknown(self, ctl_cloud):
        """重复单挂载转跳过提示; 未匹配路径失败且零登记."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        id_a, _id_b = self._seed_two(controller, transport)
        first = controller.cloud_mount_one(SHARE_URL, "/课程A资料/")
        assert first.ok and "已挂载 " in first.message
        second = controller.cloud_mount_one(SHARE_URL, "/课程A资料/")
        assert second.ok and "已挂载过" in second.message
        assert len(controller.storage.list_resources(id_a)) == 1
        unknown = controller.cloud_mount_one(SHARE_URL, "/不存在目录/")
        assert not unknown.ok and "未匹配" in unknown.message
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_mount"]
        assert len(ops) == 2  # 两次成功留痕, 失败不留

    def test_mount_one_with_subdir_url(self, ctl_cloud):
        """?p= 链接单挂载: 扫描根为容器子目录, 子树内 path 定位成功,
        留痕 url 含 ?p=."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        id_a = controller.storage.add_course("课程A资料")
        add_share_page(transport, title="容器库")
        add_dirents(transport,
                    [dir_row("课程A资料", parent="/资料/")],
                    path="/资料/")
        result = controller.cloud_mount_one(
            subdir_url(TOKEN, "/资料/"), "/资料/课程A资料/")
        assert result.ok
        assert "课程A资料 -> 课程A资料" in result.message
        assert len(controller.storage.list_resources(id_a)) == 1
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_mount"]
        params = json.loads(ops[0]["params"])
        assert params["single"] == "/资料/课程A资料/"
        assert params["url"] == subdir_url(TOKEN, "/资料/")


class TestCloudMountOneManual:
    """手动挂载未匹配目录 (2026-11-27): 显式指定课程."""

    TREE3 = {
        "/": [dir_row("专业课")],
        "/专业课/": [dir_row("课组一", parent="/专业课/")],
        "/专业课/课组一/": [dir_row("核电子学", parent="/专业课/课组一/")],
    }

    def _seed(self, controller, transport):
        """三层树 + 一门在课组内的课程, 返回课程 id."""
        add_share_page(transport, title="三层库")
        for path, rows in self.TREE3.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        return controller.storage.add_course("核电子学")

    def test_manual_mount_unmatched_dir(self, ctl_cloud):
        """课组目录手动挂到指定课程: 登记显示名为目录名, 留痕含 course_id."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        course_id = self._seed(controller, transport)
        result = controller.cloud_mount_one(
            SHARE_URL, "/专业课/课组一/", course_id=course_id)
        assert result.ok
        assert "课组一 -> 核电子学" in result.message
        resources = controller.storage.list_resources(course_id)
        assert len(resources) == 1
        assert resources[0]["display_name"] == "课组一"
        assert resources[0]["kind"] == "link"
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_mount"]
        assert len(ops) == 1
        params = json.loads(ops[0]["params"])
        assert params["single"] == "/专业课/课组一/"
        assert params["course_id"] == course_id

    def test_manual_mount_matched_dir_redirect(self, ctl_cloud):
        """匹配目录也可改挂到指定课程(以显式课程为准)."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        course_id = self._seed(controller, transport)
        other = controller.storage.add_course("别的课")
        result = controller.cloud_mount_one(
            SHARE_URL, "/专业课/课组一/核电子学/", course_id=other)
        assert result.ok
        assert "核电子学 -> 别的课" in result.message
        assert len(controller.storage.list_resources(other)) == 1
        assert controller.storage.list_resources(course_id) == []

    def test_manual_mount_unknown_course(self, ctl_cloud):
        """课程不存在: 失败且零登记."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        self._seed(controller, transport)
        result = controller.cloud_mount_one(
            SHARE_URL, "/专业课/课组一/", course_id=999)
        assert not result.ok and "课程不存在" in result.message
        assert all(row["action"] != "cloud_mount"
                   for row in controller.storage.list_operations())

    def test_manual_mount_unknown_path(self, ctl_cloud):
        """浏览结果中没有的目录: 失败且零登记."""
        controller, transport, _ = ctl_cloud
        enable_cloud(controller)
        course_id = self._seed(controller, transport)
        result = controller.cloud_mount_one(
            SHARE_URL, "/不存在的目录/", course_id=course_id)
        assert not result.ok and "没有该目录" in result.message
        assert all(row["action"] != "cloud_mount"
                   for row in controller.storage.list_operations())


def _file_row(name, parent):
    """构造文件行(与服务端实测形态一致)."""
    return {"is_dir": False, "file_name": name,
            "file_path": f"{parent}{name}", "size": len(name)}


def _add_download_routes(transport, payload_map: dict):
    """逐文件下载端点: files/?p=..&dl=1 -> 302 -> 字节."""
    for index, (file_path, payload) in enumerate(payload_map.items()):
        transport.add("GET", file_download_url(TOKEN, file_path),
                      status=302, location=f"/seafhttp/files/f{index}")
        transport.add("GET", f"{CLOUD_ORIGIN}/seafhttp/files/f{index}",
                      headers=[("Content-Type", "application/pdf")],
                      content=payload)


class TestCloudDownload:
    """按结构下载目录到课程真实文件目录 (2026-11-24 todo#6)."""

    def _prepare(self, ctl_cloud, real_dir=None):
        """一个匹配目录 + 两门课程 + zip 路由, 返回 (ctl, transport, id_a)."""
        controller, transport, tmp_path = ctl_cloud
        enable_cloud(controller)
        add_share_page(transport, title="双课库")
        add_dirents(transport, [dir_row("课程A资料"), dir_row("课程B资料")])
        target = real_dir or (tmp_path / "real-a")
        target.mkdir(exist_ok=True)
        id_a = controller.storage.add_course("课程A资料", str(target))
        controller.storage.add_course("课程B资料",
                                      str(tmp_path / "real-b"))
        add_dirents(transport, [
            _file_row("讲义.txt", "/课程A资料/"),
            dir_row("子目录", parent="/课程A资料/"),
            _file_row("题.pdf", "/课程A资料/")])
        add_dirents(transport, [
            _file_row("文.pdf", "/课程A资料/子目录/")], path="/课程A资料/子目录/")
        _add_download_routes(transport, {
            "/课程A资料/讲义.txt": b"x",
            "/课程A资料/题.pdf": b"q",
            "/课程A资料/子目录/文.pdf": b"p"})
        return controller, transport, id_a, target

    def test_download_defaults_to_real_dir(self, ctl_cloud):
        """缺省落课程真实文件目录, 结构保留, 留痕 cloud_download."""
        controller, _transport, _id_a, target = self._prepare(ctl_cloud)
        result = controller.cloud_download(SHARE_URL, "/课程A资料/")
        assert result.ok
        assert "3 个文件 1 个文件夹" in result.message
        assert str(target) in result.message
        assert (target / "讲义.txt").read_bytes() == b"x"
        assert (target / "题.pdf").read_bytes() == b"q"
        assert (target / "子目录" / "文.pdf").read_bytes() == b"p"
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_download"]
        assert len(ops) == 1
        assert json.loads(ops[0]["detail"])["files"] == 3

    def test_download_explicit_out_dir(self, ctl_cloud, tmp_path):
        """显式 out_dir 落指定目录."""
        controller, _transport, _id_a, _target = self._prepare(ctl_cloud)
        custom = tmp_path / "custom"
        custom.mkdir()
        result = controller.cloud_download(SHARE_URL, "/课程A资料/",
                                           out_dir=str(custom))
        assert result.ok
        assert (custom / "讲义.txt").exists()

    def test_download_subdir_root_itself(self, ctl_cloud):
        """?p= 链接下载扫描根本身: 根目录名命中课程即整树落盘,
        留痕 url 含 ?p= (根 dirents 未注册, 被请求即 AssertionError)."""
        controller, transport, tmp_path = ctl_cloud
        enable_cloud(controller)
        add_share_page(transport, title="单课库")
        add_dirents(transport,
                    [_file_row("讲义.txt", "/课程A资料/")],
                    path="/课程A资料/")
        _add_download_routes(transport, {"/课程A资料/讲义.txt": b"x"})
        target = tmp_path / "real-sub"
        target.mkdir(exist_ok=True)
        controller.storage.add_course("课程A资料", str(target))
        result = controller.cloud_download(
            subdir_url(TOKEN, "/课程A资料/"), "/课程A资料/")
        assert result.ok
        assert (target / "讲义.txt").read_bytes() == b"x"
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "cloud_download"]
        params = json.loads(ops[0]["params"])
        assert params["url"] == subdir_url(TOKEN, "/课程A资料/")
        assert params["path"] == "/课程A资料/"

    def test_download_unmatched_path_fails(self, ctl_cloud):
        """未匹配路径失败且零落盘零留痕."""
        controller, _transport, _id_a, target = self._prepare(ctl_cloud)
        result = controller.cloud_download(SHARE_URL, "/不存在/")
        assert not result.ok and "未匹配" in result.message
        assert not list(target.iterdir())
        assert not [row for row in controller.storage.list_operations()
                    if row["action"] == "cloud_download"]

    def test_download_without_real_dir_prompts(self, ctl_cloud):
        """课程无真实文件目录: 明确提示指定目录或先设置."""
        controller, _transport, _ia, _target = self._prepare(ctl_cloud)
        course_b = next(row for row in controller.storage.list_courses()
                        if row["name"] == "课程B资料")
        controller.storage.set_course_real_dir(course_b["id"], "")
        result = controller.cloud_download(SHARE_URL, "/课程B资料/")
        assert not result.ok and "真实文件目录" in result.message


class TestCloudBrowseWithCatalog:
    """有课程名录缓存时的浏览三态 (2026-11-28)."""

    TREE3 = {
        "/": [dir_row("专业课")],
        "/专业课/": [dir_row("课组一", parent="/专业课/")],
        "/专业课/课组一/": [dir_row("核电子学", parent="/专业课/课组一/"),
                      dir_row("核医学仪器与方法",
                              parent="/专业课/课组一/")],
    }

    def _seed(self, ctl_cloud, with_catalog):
        """三层树 + 本地课 核电子学; with_catalog 时写名录缓存."""
        controller, transport, _tmp = ctl_cloud
        enable_cloud(controller)
        controller.storage.add_course("核电子学")
        add_share_page(transport, title="三层库")
        for path, rows in self.TREE3.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        if with_catalog:
            catalog = merge_semester(
                {"semesters": {}}, "2026-2027-1",
                [{"dept": "工物系", "code": "1", "seq": "01",
                  "name": "核医学仪器与方法", "credits": "2"}])
            save_catalog(controller._course_catalog_path(), catalog)
        return controller

    def test_browse_recognizes_catalog_courses(self, ctl_cloud):
        """名录命中: detail.recognized 带路径与名字, unmatched 收窄."""
        controller = self._seed(ctl_cloud, with_catalog=True)
        result = controller.cloud_browse(SHARE_URL)
        assert result.ok
        assert "识别为未建课程 1 个" in result.message
        recognized = result.detail["recognized"]
        assert recognized == [{"path": "/专业课/课组一/核医学仪器与方法/",
                               "name": "核医学仪器与方法"}]
        assert result.detail["unmatched"] == \
            ["/专业课/", "/专业课/课组一/"]

    def test_browse_without_catalog_stays_two_state(self, ctl_cloud):
        """无名录: recognized 为空, 行为与旧两态一致."""
        controller = self._seed(ctl_cloud, with_catalog=False)
        result = controller.cloud_browse(SHARE_URL)
        assert result.ok
        assert result.detail["recognized"] == []

    def test_mount_one_accepts_recognized_path(self, ctl_cloud):
        """手动挂载接受识别为课程的目录路径."""
        controller = self._seed(ctl_cloud, with_catalog=True)
        course_id = controller.storage.add_course("目标课")
        result = controller.cloud_mount_one(
            SHARE_URL, "/专业课/课组一/核医学仪器与方法/",
            course_id=course_id)
        assert result.ok
        assert "核医学仪器与方法 -> 目标课" in result.message
