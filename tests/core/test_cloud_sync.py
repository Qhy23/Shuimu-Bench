"""cloud_sync.py 单元测试: 课程匹配与挂载编排(假 transport, tmp 库)."""


import pytest

from shuimu.core.campus_net import MemoryTransport
from shuimu.core.cloud import CloudClient, CloudError, subdir_url
from shuimu.core.cloud import CloudDirent
from shuimu.core import cloud_sync
from shuimu.core.cloud_sync import (
    collect_candidates,
    download_share_dir,
    clamp_depth,
    match_course,
    mount_share,
    plan_share,
)
from shuimu.core.storage import Storage
from tests.core.test_cloud import (
    TOKEN,
    SHARE_URL,
    add_dirents,
    add_share_page,
    dir_row,
)

# 两级资料库: 根 -> 类别 -> 课程 (杂项为未匹配叶子, 其下无子目录)
TREE = {
    "/": [dir_row("专业核心课程"), dir_row("其他")],
    "/专业核心课程/": [dir_row("核仪器原理", parent="/专业核心课程/"),
                 dir_row("决策方法论", parent="/专业核心课程/")],
    "/其他/": [dir_row("杂项", parent="/其他/")],
    "/其他/杂项/": [],
}


def seed_tree(transport):
    """登记两级目录树路由."""
    add_share_page(transport, title="多课程资料库")
    for path, rows in TREE.items():
        add_dirents(transport, rows, path=None if path == "/" else path)


def seed_local(storage):
    """预置本地课程: 两门与目录同名."""
    exact = storage.add_course("核仪器原理")
    prefix = storage.add_course("决策方法论")
    return exact, prefix


class TestClampDepth:
    """深度收敛."""

    def test_default_and_bounds(self):
        """默认 3, 边界 1..3."""
        assert clamp_depth(None) == 3
        assert clamp_depth("bad") == 3
        assert clamp_depth(0) == 1
        assert clamp_depth(99) == 3
        assert clamp_depth(1) == 1


class TestMatchCourse:
    """目录名 -> 课程全等匹配 (2026-11-27 收紧)."""

    LOCAL = {1: "核仪器原理", 2: "决策方法论"}

    def test_exact(self):
        """全等命中."""
        assert match_course("核仪器原理", self.LOCAL) == 1

    def test_exact_after_strip(self):
        """两侧空白剥离后全等."""
        assert match_course(" 决策方法论 ", {5: "决策方法论\n"}) == 5

    def test_prefix_no_longer_matches(self):
        """前缀形态不再自动匹配(走手动挂载)."""
        assert match_course("核仪器原理(2026)", self.LOCAL) is None
        assert match_course("决策方法", self.LOCAL) is None

    def test_containment_no_longer_matches(self):
        """子串形态不再自动匹配(实测曾把 阶段测试 挂给 测试)."""
        assert match_course("阶段测试", {7: "测试"}) is None
        assert match_course("A", {8: "大学物理A(1)"}) is None

    def test_empty_name(self):
        """空目录名不匹配."""
        assert match_course("  ", self.LOCAL) is None

    def test_nfkc_fullwidth_equivalent(self):
        """全角/半角形态 NFKC 归一后互认 (2026-11-28)."""
        assert match_course("大学物理A(1)",
                            {3: "大学物理Ａ（１）"}) == 3
        assert match_course("大学物理Ａ（１）",
                            {3: "大学物理A(1)"}) == 3


class TestCollectCandidates:
    """未命中才下降的候选收集 (2026-11-27)."""

    LOCAL = {1: "核电子学", 2: "线性代数"}

    def _client(self, transport):
        return CloudClient(transport)

    def test_three_layer_group(self):
        """分类/课组/课程三层: 课组未命中会下降, 课程被全等命中."""
        tree = {
            "/": [dir_row("数学课"), dir_row("专业课")],
            "/数学课/": [dir_row("线性代数", parent="/数学课/")],
            "/专业课/": [dir_row("课组一", parent="/专业课/")],
            "/专业课/课组一/": [dir_row("核电子学",
                                    parent="/专业课/课组一/")],
        }
        transport = MemoryTransport()
        add_share_page(transport)
        for path, rows in tree.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        matched, _recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/", 3, self.LOCAL)
        assert {item.name for item, _cid in matched} == \
            {"线性代数", "核电子学"}
        assert unmatched == ["/数学课/", "/专业课/", "/专业课/课组一/"]

    def test_matched_dir_not_descended(self):
        """全等命中的目录不再下降(不注册其子目录路由, 请求即失败)."""
        transport = MemoryTransport()
        add_share_page(transport)
        add_dirents(transport, [dir_row("核电子学")])
        matched, _recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/", 3, self.LOCAL)
        assert [item.name for item, _cid in matched] == ["核电子学"]
        assert not unmatched

    def test_subfolder_names_not_matched(self):
        """未命中目录内部的子文件夹不再因模糊规则误匹配(真实回归)."""
        tree = {
            "/": [dir_row("射线源导论")],
            "/射线源导论/": [dir_row("阶段测试", parent="/射线源导论/"),
                        dir_row("A", parent="/射线源导论/")],
            "/射线源导论/阶段测试/": [],
            "/射线源导论/A/": [],
        }
        local = {1: "测试", 2: "大学物理A(1)"}
        transport = MemoryTransport()
        add_share_page(transport)
        for path, rows in tree.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        matched, _recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/", 3, local)
        assert not matched
        assert "/射线源导论/阶段测试/" in unmatched
        assert "/射线源导论/A/" in unmatched

    def test_depth_cap_three(self):
        """未命中链条最多下降到第 3 层."""
        tree = {
            "/": [dir_row("一")],
            "/一/": [dir_row("二", parent="/一/")],
            "/一/二/": [dir_row("三", parent="/一/二/")],
        }
        transport = MemoryTransport()
        add_share_page(transport)
        for path, rows in tree.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        _matched, _recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/", 3, self.LOCAL)
        assert unmatched == ["/一/", "/一/二/", "/一/二/三/"]

    def test_catalog_recognized(self):
        """名录命中: 识别为未建课程, 不再下降 (2026-11-28)."""
        tree = {
            "/": [dir_row("专业课")],
            "/专业课/": [dir_row("课组一", parent="/专业课/")],
            "/专业课/课组一/": [dir_row("核电子学",
                                    parent="/专业课/课组一/"),
                          dir_row("核医学仪器与方法",
                                  parent="/专业课/课组一/")],
        }
        transport = MemoryTransport()
        add_share_page(transport)
        for path, rows in tree.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        matched, recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/", 3, self.LOCAL,
            catalog={"核医学仪器与方法"})
        assert [item.name for item, _cid in matched] == ["核电子学"]
        assert [item.name for item in recognized] == ["核医学仪器与方法"]
        assert unmatched == ["/专业课/", "/专业课/课组一/"]

    def test_catalog_absent_no_recognition(self):
        """无名录: 课程目录落 unmatched 并继续下降 (旧行为)."""
        tree = {
            "/": [dir_row("核医学仪器与方法")],
            "/核医学仪器与方法/": [dir_row("习题",
                                      parent="/核医学仪器与方法/")],
            "/核医学仪器与方法/习题/": [],
        }
        transport = MemoryTransport()
        add_share_page(transport)
        for path, rows in tree.items():
            add_dirents(transport, rows,
                        path=None if path == "/" else path)
        matched, recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/", 3, self.LOCAL)
        assert not matched and not recognized
        assert unmatched == ["/核医学仪器与方法/",
                             "/核医学仪器与方法/习题/"]

    def test_walk_dirs_limit(self, monkeypatch):
        """目录总数超上限抛 CloudError."""
        monkeypatch.setattr(cloud_sync, "MAX_WALK_DIRS", 2)
        transport = MemoryTransport()
        add_share_page(transport)
        add_dirents(transport, [dir_row("一"), dir_row("二"), dir_row("三")])
        with pytest.raises(CloudError, match="目录过多"):
            collect_candidates(self._client(transport), TOKEN, "/", 3, {})

    def test_progress_callback(self):
        """on_progress 逐层回调, 终值等于目录总数."""
        transport = MemoryTransport()
        add_share_page(transport)
        add_dirents(transport, [dir_row("一"), dir_row("二")])
        add_dirents(transport, [], path="/一/")
        add_dirents(transport, [], path="/二/")
        seen = []
        collect_candidates(self._client(transport), TOKEN, "/", 3,
                           self.LOCAL, on_progress=seen.append)
        assert seen and seen[-1] == 2

    def test_subdir_root_scans_subtree_only(self):
        """?p= 子目录为扫描根: 只请求子树路由(根 dirents 未注册,
        被请求即 AssertionError), 扫描根落 unmatched 首位."""
        transport = MemoryTransport()
        add_share_page(transport)
        add_dirents(transport, [dir_row("课组一", parent="/专业课/")],
                    path="/专业课/")
        add_dirents(transport, [dir_row("核电子学",
                                        parent="/专业课/课组一/")],
                    path="/专业课/课组一/")
        matched, _recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/专业课/", 3, self.LOCAL)
        assert [item.name for item, _cid in matched] == ["核电子学"]
        assert unmatched == ["/专业课/", "/专业课/课组一/"]

    def test_subdir_root_matched_not_descended(self):
        """扫描根本身命中本地课程: 仅合成根项, 零 dirents 请求."""
        transport = MemoryTransport()
        add_share_page(transport)
        matched, recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/核电子学/", 3, self.LOCAL)
        assert [(item.name, item.path, cid)
                for item, cid in matched] == [("核电子学", "/核电子学/", 1)]
        assert not recognized and not unmatched
        assert not [req for req in transport.requests if "dirents" in req]

    def test_subdir_root_recognized_not_descended(self):
        """扫描根本身命中课程名录: recognized, 零 dirents 请求."""
        transport = MemoryTransport()
        add_share_page(transport)
        matched, recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/核医学仪器与方法/", 3,
            self.LOCAL, catalog={"核医学仪器与方法"})
        assert not matched and not unmatched
        assert [(item.name, item.path)
                for item in recognized] == [("核医学仪器与方法",
                                             "/核医学仪器与方法/")]

    def test_subdir_depth_counts_from_scan_root(self):
        """深度从扫描根起算: max_depth=1 只到直接子项, 孙层零请求."""
        transport = MemoryTransport()
        add_share_page(transport)
        add_dirents(transport, [dir_row("课组一", parent="/专业课/")],
                    path="/专业课/")
        # 故意不注册 /专业课/课组一/ 路由: 被请求即 AssertionError
        _matched, _recognized, unmatched = collect_candidates(
            self._client(transport), TOKEN, "/专业课/", 1, self.LOCAL)
        assert unmatched == ["/专业课/", "/专业课/课组一/"]

    def test_subdir_root_counts_progress(self):
        """合成扫描根计入 on_progress 口径(根 + 子项数)."""
        transport = MemoryTransport()
        add_share_page(transport)
        add_dirents(transport, [dir_row("一", parent="/专业课/"),
                                dir_row("二", parent="/专业课/")],
                    path="/专业课/")
        add_dirents(transport, [], path="/专业课/一/")
        add_dirents(transport, [], path="/专业课/二/")
        seen = []
        collect_candidates(self._client(transport), TOKEN, "/专业课/", 3,
                           self.LOCAL, on_progress=seen.append)
        assert seen and seen[-1] == 3


class TestPlanShare:
    """浏览: 目录收集 + 课程匹配(零登记)."""

    def test_plan_counts(self, tmp_path):
        """两级树: 5 目录, 2 匹配, 3 未匹配(未匹配为完整路径)."""
        storage = Storage(str(tmp_path / "p.db"))
        try:
            seed_local(storage)
            transport = MemoryTransport()
            seed_tree(transport)
            outcome = plan_share(storage, CloudClient(transport), SHARE_URL)
            assert outcome.share.token == TOKEN
            assert outcome.share_title == "多课程资料库"
            assert outcome.dir_count() == 5
            assert {m.name for m in outcome.mounts} == \
                {"核仪器原理", "决策方法论"}
            assert all(m.course_name == m.name for m in outcome.mounts)
            assert {m.url for m in outcome.mounts} == {
                subdir_url(TOKEN, f"/专业核心课程/{m}/")
                for m in ("核仪器原理", "决策方法论")}
            assert outcome.unmatched == \
                ["/专业核心课程/", "/其他/", "/其他/杂项/"]
            # 未登记
            for course in storage.list_courses():
                assert storage.list_resources(course["id"]) == []
        finally:
            storage.close()

    def test_depth_one_only_root_children(self, tmp_path):
        """深度 1: 只匹配根下目录."""
        storage = Storage(str(tmp_path / "p.db"))
        try:
            storage.add_course("专业核心课程")
            transport = MemoryTransport()
            seed_tree(transport)
            outcome = plan_share(storage, CloudClient(transport),
                                 SHARE_URL, max_depth=1)
            assert [m.name for m in outcome.mounts] == ["专业核心课程"]
        finally:
            storage.close()

    def test_invalid_url_raises(self, tmp_path):
        """非法链接: 解析失败, 零请求."""
        storage = Storage(str(tmp_path / "p.db"))
        try:
            transport = MemoryTransport()
            with pytest.raises(CloudError, match="不是清华云盘"):
                plan_share(storage, CloudClient(transport), "https://x/")
            assert not transport.requests
        finally:
            storage.close()

    def test_plan_subdir_url_uses_scan_root(self, tmp_path):
        """?p= 链接: 扫描根为该子目录(根 dirents 未注册, 被请求即
        AssertionError), share 保真 path/url, 匹配来自子树."""
        storage = Storage(str(tmp_path / "p.db"))
        try:
            seed_local(storage)
            transport = MemoryTransport()
            add_share_page(transport, title="多课程资料库")
            add_dirents(transport,
                        [dir_row("核仪器原理", parent="/专业核心课程/"),
                         dir_row("决策方法论", parent="/专业核心课程/")],
                        path="/专业核心课程/")
            outcome = plan_share(storage, CloudClient(transport),
                                 subdir_url(TOKEN, "/专业核心课程/"))
            assert outcome.share.path == "/专业核心课程/"
            assert outcome.share.url == subdir_url(TOKEN, "/专业核心课程/")
            assert {m.name for m in outcome.mounts} == \
                {"核仪器原理", "决策方法论"}
            assert outcome.unmatched == ["/专业核心课程/"]
        finally:
            storage.close()


class TestMountShare:
    """挂载: 引用式登记与幂等."""

    def _mount(self, storage, transport):
        return mount_share(storage, CloudClient(transport), SHARE_URL)

    def test_mount_registers_link_resources(self, tmp_path):
        """匹配目录登记为 link 资源(显示名为目录名)."""
        storage = Storage(str(tmp_path / "m.db"))
        try:
            exact, prefix = seed_local(storage)
            transport = MemoryTransport()
            seed_tree(transport)
            outcome = self._mount(storage, transport)
            assert len(outcome.mounted) == 2
            assert sorted(c for c, _d, _u, _r in outcome.mounted) == \
                ["决策方法论", "核仪器原理"]
            resources = storage.list_resources(exact)
            assert len(resources) == 1
            assert resources[0]["kind"] == "link"
            assert resources[0]["display_name"] == "核仪器原理"
            assert resources[0]["path_or_url"].startswith(SHARE_URL)
            assert len(storage.list_resources(prefix)) == 1
            # unmatched 原样透出
            assert len(outcome.unmatched) == 3
        finally:
            storage.close()

    def test_mount_idempotent(self, tmp_path):
        """重复挂载: UNIQUE 冲突转 skipped, 不重复登记."""
        storage = Storage(str(tmp_path / "m.db"))
        try:
            seed_local(storage)
            transport = MemoryTransport()
            seed_tree(transport)
            first = self._mount(storage, transport)
            assert len(first.mounted) == 2
            assert not first.skipped
            # 第二轮: 换一套全新路由(MemoryTransport 按序消费后会复用末条,
            # 这里重新 seed 保证响应稳定)
            transport2 = MemoryTransport()
            seed_tree(transport2)
            second = self._mount(storage, transport2)
            assert not second.mounted
            assert sorted(d for _c, d in second.skipped) == \
                ["决策方法论", "核仪器原理"]
            for course in storage.list_courses():
                assert len(storage.list_resources(course["id"])) <= 1
        finally:
            storage.close()

    def test_mount_summary(self, tmp_path):
        """汇总计数."""
        storage = Storage(str(tmp_path / "m.db"))
        try:
            seed_local(storage)
            transport = MemoryTransport()
            seed_tree(transport)
            outcome = self._mount(storage, transport)
            assert "新挂载 2" in outcome.summary()
            assert "未匹配 3" in outcome.summary()
        finally:
            storage.close()


class _FakeDownloadClient:
    """download_share_dir 的假客户端: 目录树 + 文件字节由表驱动."""

    def __init__(self, tree, payloads):
        """tree: {目录路径: [CloudDirent...]}; payloads: {文件路径: 字节}."""
        self._tree = tree
        self._payloads = payloads
        self.downloaded = []

    def dirents(self, _token, path):
        """按目录路径回条目."""
        return self._tree.get(path, [])

    def download_file(self, _token, file_path):
        """记录并回文件字节."""
        self.downloaded.append(file_path)
        return self._payloads[file_path]


class TestDownloadShareDir:
    """递归遍历逐文件下载 (2026-11-24 todo#6 v2)."""

    def _client(self):
        """两级结构: 子目录 + 两个文件."""
        tree = {"/课/": [
            CloudDirent(name="讲义.txt", path="/课/讲义.txt",
                        is_dir=False, size=1),
            CloudDirent(name="子", path="/课/子/", is_dir=True),
            CloudDirent(name="题.pdf", path="/课/题.pdf",
                        is_dir=False, size=1),
        ], "/课/子/": [
            CloudDirent(name="文.pdf", path="/课/子/文.pdf",
                        is_dir=False, size=1),
        ]}
        return _FakeDownloadClient(
            tree, {"/课/讲义.txt": b"x", "/课/题.pdf": b"q",
                   "/课/子/文.pdf": b"p"})

    def test_structure_rebuilt(self, tmp_path):
        """子目录与文件按原结构落盘."""
        client = self._client()
        stats = download_share_dir(client, "t", "/课/", str(tmp_path))
        assert stats["files"] == 3 and stats["folders"] == 1
        assert (tmp_path / "讲义.txt").read_bytes() == b"x"
        assert (tmp_path / "子" / "文.pdf").read_bytes() == b"p"

    def test_existing_same_size_skipped(self, tmp_path):
        """已存在且同大小跳过, 不重复请求."""
        (tmp_path / "讲义.txt").write_text("x", encoding="utf-8")
        client = self._client()
        stats = download_share_dir(client, "t", "/课/", str(tmp_path))
        assert stats["skipped"] == 1 and stats["files"] == 2
        assert "/课/讲义.txt" not in client.downloaded

    def test_existing_different_size_renamed(self, tmp_path):
        """同名不同大小加 _1, 不覆盖."""
        (tmp_path / "讲义.txt").write_text("old-content", encoding="utf-8")
        client = self._client()
        stats = download_share_dir(client, "t", "/课/", str(tmp_path))
        assert stats["renamed"] == 1
        assert (tmp_path / "讲义.txt").read_text(
            encoding="utf-8") == "old-content"
        assert (tmp_path / "讲义_1.txt").read_bytes() == b"x"

    def test_progress_callback(self, tmp_path):
        """on_progress 逐文件回调."""
        seen = []
        download_share_dir(self._client(), "t", "/课/", str(tmp_path),
                           on_progress=lambda i, n, name:
                           seen.append((i, n, name)))
        assert len(seen) == 3 and seen[0][1] == 3
