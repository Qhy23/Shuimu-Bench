"""cloud_page 测试: 两态/浏览/挂载(offscreen, 假 controller + 真临时库)."""

from types import SimpleNamespace

from PySide6.QtCore import Qt

from shuimu.core.actions import ActionResult
from shuimu.core.storage import Storage
from shuimu.plugins.cloud.cloud_page import (
    CloudPage,
    PAGE_DISABLED,
    PAGE_MAIN,
    _ROLE_COURSE,
    _ROLE_PATH,
    _ROLE_RECOGNIZED,
)

SHARE_URL = "https://cloud.tsinghua.edu.cn/d/0123456789abcdef0123/"

BROWSE_DETAIL = {
    "share": "多课程资料库",
    "token": "0123456789abcdef0123",
    "mounts": [{"path": "/专业核心课程/核仪器原理/", "name": "核仪器原理",
                "url": SHARE_URL + "?p=x", "course_id": 2,
                "course_name": "核仪器原理"}],
    "recognized": [{"path": "/专业课/课组一/核医学仪器与方法/",
                    "name": "核医学仪器与方法"}],
    "unmatched": ["/其他/"],
}

MOUNT_DETAIL = {
    "share": "多课程资料库",
    "token": "0123456789abcdef0123",
    "depth": 3,
    "mounted": [{"course": "核仪器原理", "dir": "核仪器原理",
                 "url": SHARE_URL + "?p=x", "resource_id": 7}],
    "skipped": [],
    "unmatched": ["/其他/"],
}


def make_record(status="ok"):
    """cloud 插件记录替身."""
    return SimpleNamespace(status=status, error="",
                           manifest=SimpleNamespace(name="清华云盘"))


def iter_items(tree):
    """递归遍历树的全部行 (含子行)."""
    def walk(item):
        yield item
        for index in range(item.childCount()):
            yield from walk(item.child(index))
    for row in range(tree.topLevelItemCount()):
        yield from walk(tree.topLevelItem(row))


def find_row(tree, name):
    """按首列文本取第一行."""
    return next((item for item in iter_items(tree)
                 if item.text(0) == name), None)


class FakeController:
    """CloudPage 依赖的 controller 替身(动作记录, 零网络)."""

    def __init__(self, storage, status="ok", browse_ok=True,
                 browse_detail=None):
        self.storage = storage
        self.record = make_record(status)
        self.browse_ok = browse_ok
        self.browse_detail = browse_detail or BROWSE_DETAIL
        self.confirm = None
        self.plugins = SimpleNamespace(get=lambda _pid: self.record)
        self.browse_calls = []
        self.mount_calls = []
        self.mount_one_calls = []
        self.download_calls = []
        self.enabled_calls = []
        self.add_course_calls = []

    def cloud_browse(self, url, max_depth=3, on_progress=None):
        """浏览替身(回放一次进度回调, 忠实还原 GUI 刷标签路径)."""
        self.browse_calls.append((url, max_depth))
        if on_progress is not None:
            on_progress(2)
        if not self.browse_ok:
            return ActionResult(False, "分享链接不存在或已过期",
                                {"state": "cloud_error"})
        return ActionResult(True, "资料库 «多课程资料库»: 2 个目录,"
                                  " 匹配到课程 1 个",
                            dict(self.browse_detail))

    def cloud_mount(self, url, max_depth=3):
        """挂载替身."""
        self.mount_calls.append((url, max_depth))
        return ActionResult(True, "资料库 «多课程资料库»: 新挂载 1,"
                                  " 已挂载 0, 未匹配 1", dict(MOUNT_DETAIL))

    def cloud_mount_one(self, url, path, course_id=None, _max_depth=3):
        """单挂载替身: 记录 path 与 course_id."""
        self.mount_one_calls.append((url, path, course_id))
        return ActionResult(True, f"已挂载 {path} -> 核仪器原理", {})

    def cloud_download(self, url, path, out_dir=None, on_progress=None):
        """下载替身: 记录入参并回放一次进度回调."""
        self.download_calls.append((url, path, out_dir))
        if on_progress is not None:
            on_progress(1, 2, "讲义.pdf")
        return ActionResult(True, f"已下载 {path}: 2 个文件 1 个文件夹 "
                                  f"到 {out_dir}", {"files": 2})

    def course_real_dir(self, course_id):
        """真实文件目录替身."""
        return f"/real/{course_id}"

    def set_plugin_enabled(self, plugin_id, enabled, confirm=None):
        """启用替身(confirm 回调由真实 controller 内部触发, 替身不弹框)."""
        self.confirm = confirm
        self.enabled_calls.append((plugin_id, enabled))
        return ActionResult(True, "已启用", {})

    def add_course(self, name, real_dir=None):
        """建课替身: 入库并返回带 course_id 的结果."""
        course_id = self.storage.add_course(name, real_dir or "")
        self.add_course_calls.append(name)
        return ActionResult(True, f"已建课程 #{course_id} {name}",
                            {"course_id": course_id})


def make_page(qtbot, tmp_path, **kwargs):
    """构造被测页与替身(挂 qtbot 保活); 返回 (page, ctl, storage)."""
    storage = Storage(str(tmp_path / "cloud.db"))
    ctl = FakeController(storage, **kwargs)
    page = CloudPage(ctl)
    qtbot.addWidget(page)
    return page, ctl, storage


class TestStates:
    """两态切换."""

    def test_plugin_missing(self, qtbot, tmp_path):
        """插件未安装: 引导页."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        ctl.record = None
        page.refresh_state()
        assert page.stack.currentIndex() == PAGE_DISABLED
        storage.close()

    def test_disabled(self, qtbot, tmp_path):
        """插件未启用: 引导页."""
        page, _ctl, storage = make_page(qtbot, tmp_path, status="disabled")
        assert page.stack.currentIndex() == PAGE_DISABLED
        storage.close()

    def test_enabled_main(self, qtbot, tmp_path):
        """已启用: 主视图."""
        page, _ctl, storage = make_page(qtbot, tmp_path)
        assert page.stack.currentIndex() == PAGE_MAIN
        storage.close()


class TestActions:
    """浏览与挂载."""

    def test_enable_button(self, qtbot, tmp_path):
        """启用按钮调用 controller 并刷新状态."""
        page, ctl, storage = make_page(qtbot, tmp_path, status="disabled")
        assert page.stack.currentIndex() == PAGE_DISABLED
        page.enable_button.click()
        assert ctl.enabled_calls == [("cloud", True)]
        # 替身未真正启用, 仍在引导页(状态以 controller 为准)
        assert page.stack.currentIndex() == PAGE_DISABLED
        storage.close()

    def test_browse_fills_table(self, qtbot, tmp_path):
        """浏览: 上栏结构树嵌套 + 下栏课程两类, 挂载按钮可用."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        page.url_edit.setText(SHARE_URL)
        page.browse_button.click()
        assert ctl.browse_calls == [(SHARE_URL, 3)]
        tree = page.dir_tree
        # 上栏: 顶层为容器目录 (含识别路径的占位祖先), 课程行嵌套其下
        assert {tree.topLevelItem(i).text(0)
                for i in range(tree.topLevelItemCount())} == \
            {"专业核心课程", "专业课", "其他"}
        matched = find_row(tree, "核仪器原理")
        assert matched is not None
        assert matched.parent() is not None
        assert matched.parent().text(0) == "专业核心课程"
        assert matched.text(1) == "核仪器原理"
        assert matched.text(2) == "待挂载"
        # 下栏: 匹配 + 识别 两行
        names = {page.course_list.topLevelItem(i).text(0)
                 for i in range(page.course_list.topLevelItemCount())}
        assert names == {"核仪器原理", "核医学仪器与方法"}
        assert find_row(page.course_list, "核医学仪器与方法").text(2) == \
            "课程·未建"
        assert page.mount_button.isEnabled()
        storage.close()

    def test_browse_failure_shows_hint(self, qtbot, tmp_path):
        """浏览失败: 提示保留, 挂载按钮禁用."""
        page, _ctl, storage = make_page(qtbot, tmp_path, browse_ok=False)
        page.url_edit.setText(SHARE_URL)
        page.browse_button.click()
        assert "不存在或已过期" in page.hint_label.text()
        assert not page.mount_button.isEnabled()
        storage.close()

    def test_empty_url_hint(self, qtbot, tmp_path):
        """空链接浏览: 提示先粘贴, 不调用动作."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        page.browse_button.click()
        assert not ctl.browse_calls
        assert "请先粘贴" in page.hint_label.text()
        storage.close()

    def test_mount_invokes_action_and_signals(self, qtbot, tmp_path):
        """挂载: 调 controller, 发信号, 两栏行状态同步变已挂载."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        page.url_edit.setText(SHARE_URL)
        page.browse_button.click()
        fired, messages = [], []
        page.resources_changed.connect(lambda: fired.append(True))
        page.status_message.connect(messages.append)
        page.mount_button.click()
        assert ctl.mount_calls == [(SHARE_URL, 3)]
        assert fired == [True]
        assert messages and "新挂载 1" in messages[0]
        assert find_row(page.dir_tree, "核仪器原理").text(2) == "已挂载"
        assert find_row(page.course_list,
                        "核仪器原理").text(2) == "已挂载"
        # 容器行与未建课行不受整库挂载影响
        assert find_row(page.dir_tree, "其他").text(2) == ""
        assert find_row(page.course_list,
                        "核医学仪器与方法").text(2) == "课程·未建"
        storage.close()

    def test_mount_without_browse_disabled(self, qtbot, tmp_path):
        """未浏览前挂载按钮不可用."""
        page, _ctl, storage = make_page(qtbot, tmp_path)
        assert not page.mount_button.isEnabled()
        storage.close()


class TestMountOne:
    """行右键单独挂载 (2026-11-24 todo#5)."""

    def _browse(self, page):
        """走一遍浏览填充表格."""
        page.url_edit.setText(SHARE_URL)
        page._browse()

    def test_rows_carry_path_role(self, qtbot, tmp_path):
        """匹配行与未匹配行都带目录路径(单挂载/手动挂载定位)."""
        page, _ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        try:
            matched = find_row(page.dir_tree, "核仪器原理")
            assert matched.data(0, _ROLE_PATH) == \
                "/专业核心课程/核仪器原理/"
            container = find_row(page.dir_tree, "其他")
            assert container.data(0, _ROLE_PATH) == "/其他/"
            # 未匹配行不带课程 role(手动挂载分支依据)
            assert container.data(0, _ROLE_COURSE) is None
        finally:
            storage.close()

    def test_mount_row_updates_state(self, qtbot, tmp_path):
        """单挂载该行: 只调单挂载动作, 两栏行状态同步, 发资源变更信号."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        emitted = []
        page.resources_changed.connect(lambda: emitted.append(True))
        target = find_row(page.course_list, "核仪器原理")
        page._mount_row(target)
        try:
            assert ctl.mount_one_calls == \
                [(SHARE_URL, "/专业核心课程/核仪器原理/", None)]
            assert not ctl.mount_calls            # 未动整库挂载
            assert find_row(page.dir_tree,
                            "核仪器原理").text(2) == "已挂载"
            assert find_row(page.course_list,
                            "核仪器原理").text(2) == "已挂载"
            assert emitted
        finally:
            storage.close()

    def test_context_menu_policy_enabled(self, qtbot, tmp_path):
        """两栏都启用自定义右键菜单."""
        page, _ctl, storage = make_page(qtbot, tmp_path)
        try:
            for widget in (page.dir_tree, page.course_list):
                assert widget.contextMenuPolicy() == \
                    Qt.ContextMenuPolicy.CustomContextMenu
        finally:
            storage.close()


class _FakeInputDialog:
    """替代 QInputDialog.getItem 的假件(返回固定选择)."""

    def __init__(self, picked, ok=True):
        self._picked = picked
        self._ok = ok
        self.titles = []

    def get_item(self, *args, **_kwargs):
        """记录对话框标题(第 2 个位置参数)并返回固定结果."""
        self.titles.append(args[1] if len(args) > 1 else "")
        return self._picked, self._ok

    # 与 Qt 同名的驼峰入口(测试经 monkeypatch 以 getItem 调用)
    getItem = get_item


class TestMountRowManual:
    """未匹配行右键手动挂载 (2026-11-27)."""

    def _browse(self, page):
        """走一遍浏览填充表格."""
        page.url_edit.setText(SHARE_URL)
        page._browse()

    def _unmatched_item(self, page):
        """取未匹配容器行 其他 (上栏, 有 path 无 course/recognized)."""
        item = find_row(page.dir_tree, "其他")
        assert item.data(0, _ROLE_COURSE) is None
        assert item.data(0, _ROLE_RECOGNIZED) is None
        return item

    def test_manual_mount_with_picker(self, qtbot, tmp_path, monkeypatch):
        """选课程后调单挂载动作(带 course_id), 行回填课程与状态."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        target_id = storage.add_course("目标课")
        self._browse(page)
        target = self._unmatched_item(page)
        fake = _FakeInputDialog("目标课")
        monkeypatch.setattr(
            "shuimu.plugins.cloud.cloud_page.QInputDialog", fake)
        emitted = []
        page.resources_changed.connect(lambda: emitted.append(True))
        page._mount_row_manual(target)
        try:
            assert ctl.mount_one_calls == \
                [(SHARE_URL, "/其他/", target_id)]
            assert fake.titles == ["挂载到课程"]
            assert target.text(1) == "目标课"
            assert target.text(2) == "已挂载"
            assert emitted
        finally:
            storage.close()

    def test_manual_mount_cancelled_noop(self, qtbot, tmp_path,
                                         monkeypatch):
        """取消选择器不触发动作."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        storage.add_course("目标课")
        self._browse(page)
        target = self._unmatched_item(page)
        monkeypatch.setattr(
            "shuimu.plugins.cloud.cloud_page.QInputDialog",
            _FakeInputDialog("目标课", ok=False))
        page._mount_row_manual(target)
        try:
            assert not ctl.mount_one_calls
            assert target.text(2) == ""    # 容器行状态列为空
        finally:
            storage.close()

    def test_manual_mount_no_courses_hint(self, qtbot, tmp_path):
        """无本地课程: 提示先建课, 不弹选择器."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        target = self._unmatched_item(page)
        page._mount_row_manual(target)
        try:
            assert not ctl.mount_one_calls
            assert "新建课程" in page.hint_label.text()
        finally:
            storage.close()


class _FakeDirDialog:
    """替代 QFileDialog.getExistingDirectory 的假件(返回固定目录)."""

    def __init__(self, picked):
        """picked 为选择器将返回的目录("" 模拟取消)."""
        self._picked = picked
        self.seeds = []

    def instance(self):
        """返回与 Qt 同名方法的轻量对象."""
        dialog = self

        class _Shim:
            """静态方法形态."""

            # pylint: disable=invalid-name
            class Option:
                """ShowDirsOnly 占位."""

                ShowDirsOnly = 0x00000001

            @staticmethod
            def getExistingDirectory(*args, **_kwargs):
                """记录种子目录(第 3 个位置参数)并返回固定结果."""
                dialog.seeds.append(args[2] if len(args) > 2 else "")
                return dialog._picked
        return _Shim()


class TestDownloadRow:
    """行右键下载目录 (2026-11-24 todo#6)."""

    def _browse(self, page):
        """走一遍浏览填充表格."""
        page.url_edit.setText(SHARE_URL)
        page._browse()

    def _matched_item(self, page):
        """取第一个匹配行(下栏, 带 course role)."""
        for item in iter_items(page.course_list):
            if item.data(0, _ROLE_COURSE) is not None:
                return item
        return None

    def test_download_row_with_picker(self, qtbot, tmp_path, monkeypatch):
        """选择落点后调下载动作, 行状态变已下载."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        target = self._matched_item(page)
        fake = _FakeDirDialog(str(tmp_path / "dl"))
        monkeypatch.setattr("shuimu.plugins.cloud.cloud_page.QFileDialog",
                            fake.instance())
        page._download_row(target)
        try:
            assert ctl.download_calls == \
                [(SHARE_URL, "/专业核心课程/核仪器原理/", str(tmp_path / "dl"))]
            assert target.text(2) == "已下载"
            # 种子为课程真实文件目录(默认落点)
            assert fake.seeds == ["/real/2"]
        finally:
            storage.close()

    def test_download_cancelled_noop(self, qtbot, tmp_path, monkeypatch):
        """取消选择器不触发下载."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        target = self._matched_item(page)
        monkeypatch.setattr("shuimu.plugins.cloud.cloud_page.QFileDialog",
                            _FakeDirDialog("").instance())
        page._download_row(target)
        try:
            assert not ctl.download_calls
            assert target.text(2) == "待挂载"
        finally:
            storage.close()


class TestRecognizedRows:
    """识别为课程(未建)的目录行 (2026-11-28)."""

    def _browse(self, page):
        page.url_edit.setText(SHARE_URL)
        page._browse()

    def _recognized_item(self, page):
        """取识别行(下栏, 带 recognized role)."""
        for item in iter_items(page.course_list):
            if item.data(0, _ROLE_RECOGNIZED):
                return item
        return None

    def test_recognized_row_displayed(self, qtbot, tmp_path):
        """识别行: 两栏都有, 状态 课程·未建, 上栏嵌套在路径下."""
        page, _ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        try:
            item = self._recognized_item(page)
            assert item is not None
            assert item.text(0) == "核医学仪器与方法"
            assert item.text(2) == "课程·未建"
            assert item.data(0, _ROLE_PATH) == \
                "/专业课/课组一/核医学仪器与方法/"
            assert item.data(0, _ROLE_COURSE) is None
            # 上栏: 嵌套在 专业课/课组一 之下
            tree_row = find_row(page.dir_tree, "核医学仪器与方法")
            assert tree_row is not None
            assert tree_row.parent().text(0) == "课组一"
            assert tree_row.parent().parent().text(0) == "专业课"
            assert tree_row.text(2) == "课程·未建"
        finally:
            storage.close()

    def test_new_course_mount_flow(self, qtbot, tmp_path):
        """新建课程并挂载: 建课动作 + 单挂载(新课程 id), 两栏行回填."""
        page, ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        target = self._recognized_item(page)
        emitted = []
        page.resources_changed.connect(lambda: emitted.append(True))
        page._mount_row_new_course(target)
        try:
            assert ctl.add_course_calls == ["核医学仪器与方法"]
            course_id = next(row["id"] for row in ctl.storage.list_courses()
                             if row["name"] == "核医学仪器与方法")
            assert ctl.mount_one_calls == [
                (SHARE_URL, "/专业课/课组一/核医学仪器与方法/",
                 course_id)]
            assert find_row(page.dir_tree,
                            "核医学仪器与方法").text(2) == "已挂载"
            assert target.text(1) == "核医学仪器与方法"
            assert target.text(2) == "已挂载"
            assert emitted
        finally:
            storage.close()


class TestSubdirScope:
    """?p= 子目录扫描根的界面表现 (2026-11-28)."""

    SUBDIR_URL = SHARE_URL + "?p=%2F%E4%B8%93%E4%B8%9A%E6%A0%B8%E5%BF%83%E8%AF%BE%E7%A8%8B%2F"

    def _detail(self):
        """扫描根为 /专业核心课程/ 的浏览明细(根未匹配落 unmatched)."""
        return {
            "share": "多课程资料库",
            "token": "0123456789abcdef0123",
            "path": "/专业核心课程/",
            "url": TestSubdirScope.SUBDIR_URL,
            "mounts": [{"path": "/专业核心课程/核仪器原理/",
                        "name": "核仪器原理",
                        "url": SHARE_URL + "?p=x", "course_id": 2,
                        "course_name": "核仪器原理"}],
            "recognized": [],
            "unmatched": ["/专业核心课程/"],
        }

    def _browse(self, page):
        """走一遍浏览填充表格."""
        page.url_edit.setText(self.SUBDIR_URL)
        page._browse()

    def test_scope_hint_shown_for_subdir(self, qtbot, tmp_path):
        """子目录扫描: 标题带 范围: 提示."""
        page, _ctl, storage = make_page(qtbot, tmp_path,
                                        browse_detail=self._detail())
        self._browse(page)
        try:
            assert "范围: /专业核心课程/" in page.share_label.text()
            assert "多课程资料库" in page.share_label.text()
        finally:
            storage.close()

    def test_scope_hint_absent_for_root(self, qtbot, tmp_path):
        """根扫描(默认 detail 无 path): 标题维持纯 «分享名»."""
        page, _ctl, storage = make_page(qtbot, tmp_path)
        self._browse(page)
        try:
            assert "范围" not in page.share_label.text()
            assert page.share_label.text() == "«多课程资料库»"
        finally:
            storage.close()

    def test_scan_root_as_top_vertex(self, qtbot, tmp_path):
        """扫描根为树顶层真实行(未匹配容器), 匹配行嵌套其下."""
        page, _ctl, storage = make_page(qtbot, tmp_path,
                                        browse_detail=self._detail())
        self._browse(page)
        try:
            tree = page.dir_tree
            assert tree.topLevelItemCount() == 1
            top = tree.topLevelItem(0)
            assert top.text(0) == "专业核心课程"
            assert top.data(0, _ROLE_PATH) == "/专业核心课程/"
            assert top.data(0, _ROLE_COURSE) is None
            matched = find_row(tree, "核仪器原理")
            assert matched.parent() is top
            assert matched.text(2) == "待挂载"
        finally:
            storage.close()
