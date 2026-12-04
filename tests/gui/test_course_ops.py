"""左栏索引操作测试: 菜单形态, 新建/重命名/删除文件夹, 移动到, 登记落点."""

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QMessageBox

from shuimu.core import pluginman
from shuimu.core import config as config_module
from shuimu.core.storage import Storage
from shuimu.gui import course_files
from shuimu.gui.main_window import ROLE_COURSE_ID, MainWindow
from tests.plugin_util import make_plugin_dir


class _FakeInput:
    """替代 QInputDialog 的假件(返回固定 名称, ok).

    方法名须与 Qt 接口一致以便 monkeypatch 后被原样调用.
    """

    # pylint: disable=invalid-name
    def __init__(self, name):
        """记录希望 getText 返回的名称."""
        self._name = name

    def getText(self, *_args, **_kwargs):
        """返回 (构造时指定的名称, True)."""
        return self._name, True


class _FakeBox:
    """替代 QMessageBox 模块引用: 类形态同时服务静态 question 与实例构造.

    click_mode 控制非空文件夹弹框的点击: "remove"=第一个按钮,
    None=取消; question_answer 控制确认框返回值.
    """

    # pylint: disable=invalid-name
    StandardButton = QMessageBox.StandardButton
    Icon = QMessageBox.Icon
    ButtonRole = QMessageBox.ButtonRole
    question_answer = QMessageBox.StandardButton.Yes
    click_mode = None
    instances = []

    def __init__(self, *_a, **_k):
        """记录弹框按钮与正文(实例留档供测试断言)."""
        self._buttons = []
        self.text = ""
        type(self).instances.append(self)

    @staticmethod
    def question(*_a, **_k):
        """静态确认框: 返回类属性指定的按钮."""
        return _FakeBox.question_answer

    def setWindowTitle(self, _t):
        """忽略标题."""
    def setIcon(self, _i):
        """忽略图标."""
    def setText(self, text):
        """记录正文."""
        self.text = text
    def setInformativeText(self, _t):
        """忽略说明文字."""

    def addButton(self, text, _role):
        """登记并返回按钮占位."""
        button = (text,)
        self._buttons.append(button)
        return button

    def button(self, _sb):
        """无标准按钮."""
        return None

    def setDefaultButton(self, _b):
        """忽略默认按钮."""

    def exec(self):
        """立即返回(点击由 click_mode 决定)."""
        return 0

    def clickedButton(self):
        """按 click_mode 返回被点击按钮, 取消时 None."""
        if _FakeBox.click_mode == "remove" and self._buttons:
            return self._buttons[0]
        return None


class _FakePicker:
    """替代 FolderPickerDialog: exec 返回 True, 选中指定文件夹."""

    def __init__(self, selected):
        """记录选中的文件夹 id."""
        self._selected = selected

    def exec(self):
        """直接视为确认."""
        return True

    def selected_folder_id(self):
        """返回构造时指定的文件夹 id."""
        return self._selected


def _texts(menu):
    """菜单动作文字列表."""
    return [act.text() for act in menu.actions()]


def _setup(qtbot, tmp_path):
    """课件/第1周 两级文件夹 + 文件与链接各一条入库, 返回全套引用."""
    storage = Storage(str(tmp_path / "ops.db"))
    window = MainWindow(storage, schedule_path=str(tmp_path / "s.yaml"),
                        links_path=str(tmp_path / "l.yaml"))
    qtbot.addWidget(window)
    cid = storage.ensure_default_course()
    f1 = storage.add_folder(cid, None, "课件")
    f2 = storage.add_folder(cid, f1, "第1周")
    f = tmp_path / "a.txt"
    f.write_text("x")
    rid = storage.add_resource(cid, "file", str(f), folder_id=f2)
    storage.add_resource(cid, "link", "https://example.com/", folder_id=f1)
    window.reload_courses()
    course = window.course_tree.topLevelItem(0)
    return window, storage, cid, f1, f2, rid, course


class TestMenus:
    """菜单形态随节点类型变化."""

    def test_menu_on_course_folder_file_link(self, qtbot, tmp_path):
        """四类节点菜单条目各按设计."""
        window, _s, _c, _f1, _f2, _rid, course = _setup(qtbot, tmp_path)
        assert _texts(window._build_course_menu(course)) \
            == ["新建课程", "新建目录", "添加链接", "",
                "设置文件目录...", "在中栏显示目录", "在系统文件管理器打开",
                "询问 AI...", "", "刷新", "", "删除课程"]
        assert _texts(window._build_course_menu(None)) \
            == ["新建课程", "", "刷新"]
        folder_node = course.child(0)
        assert _texts(window._build_course_menu(folder_node)) \
            == ["新建子目录", "添加链接", "", "重命名", "移动到...", "删除"]
        file_node = folder_node.child(0).child(0)
        assert _texts(window._build_course_menu(file_node)) \
            == ["打开", "在中栏定位", "", "移动到...", "移除索引"]
        link_node = folder_node.child(1)
        assert _texts(window._build_course_menu(link_node)) \
            == ["打开", "", "移动到...", "移除索引"]
        _s.close()

    def test_resource_menu_plugin_submenu(self, qtbot, tmp_path,
                                           monkeypatch):
        """资源条目右键含"插件"子菜单, 按条目类型过滤, 触发带 path."""
        ext = Path(pluginman.external_plugins_dir())
        make_plugin_dir(ext, "filetool", manifest={"applies_to": ["file"]})
        make_plugin_dir(ext, "linktool", manifest={"applies_to": ["link"]})
        window, storage, _cid, _f1, _f2, _rid, course = _setup(qtbot, tmp_path)
        received = []
        monkeypatch.setattr(window, "_on_plugin_requested",
                            lambda pid, paths: received.append((pid, paths)))
        folder_node = course.child(0)
        file_node = folder_node.child(0).child(0)
        link_node = folder_node.child(1)

        file_menu = window._build_course_menu(file_node)
        sub = next(a.menu() for a in file_menu.actions() if a.text() == "插件")
        assert [a.text() for a in sub.actions()] == ["filetool"]
        sub.actions()[0].trigger()
        assert received == [("filetool", [file_node.toolTip(0)])]

        link_menu = window._build_course_menu(link_node)
        sub_link = next(a.menu() for a in link_menu.actions()
                        if a.text() == "插件")
        assert [a.text() for a in sub_link.actions()] == ["linktool"]

        folder_menu = window._build_course_menu(folder_node)
        assert "插件" not in _texts(folder_menu)   # 文件夹无插件目标
        storage.close()

    def test_shortcuts_registered(self, qtbot, tmp_path):
        """仅 F2/Del 两个快捷键(索引操作, 无文件操作键)."""
        window, _s, *_ = _setup(qtbot, tmp_path)
        acts = {act.shortcut().toString()
                for act in window.course_tree.actions()
                if not act.shortcut().isEmpty()}
        assert acts == {"F2", "Del"}
        _s.close()


class TestFolderOps:
    """文件夹新建/重命名/删除."""

    def test_folder_create_under_selection(self, qtbot, tmp_path, monkeypatch):
        """选中文件夹内新建子目录, 父链展开可见."""
        window, storage, cid, f1, _f2, _rid, _course = _setup(qtbot, tmp_path)
        window.course_tree.setCurrentItem(
            window.course_tree.topLevelItem(0).child(0))
        monkeypatch.setattr("shuimu.gui.main_window.QInputDialog",
                            _FakeInput("作业"))
        window._folder_create()
        sub = next(row for row in storage.list_folders(cid)
                   if row["name"] == "作业")
        assert sub["parent_id"] == f1
        course = window.course_tree.topLevelItem(0)   # 重建后重取节点
        folder_node = course.child(0)
        assert folder_node.text(0) == "课件"
        assert folder_node.isExpanded()               # 父链已展开
        storage.close()

    def test_rename_folder_only(self, qtbot, tmp_path, monkeypatch):
        """F2 重命名文件夹; 索引条目上 F2 给提示."""
        window, storage, _cid, _f1, _f2, _rid, _course = _setup(qtbot, tmp_path)
        window.course_tree.setCurrentItem(
            window.course_tree.topLevelItem(0).child(0))
        monkeypatch.setattr("shuimu.gui.main_window.QInputDialog",
                            _FakeInput("讲义"))
        window._rename_current()
        names = {row["name"] for row in storage.list_folders(
            storage.ensure_default_course())}
        assert "讲义" in names and "课件" not in names
        # 索引条目上重命名给提示
        course = window.course_tree.topLevelItem(0)
        window.course_tree.setCurrentItem(course.child(0).child(0).child(0))
        window._rename_current()
        assert "文件夹" in window.statusBar().currentMessage()
        storage.close()

    def test_delete_empty_folder(self, qtbot, tmp_path, monkeypatch):
        """空文件夹删除走确认."""
        window, storage, cid, *_ = _setup(qtbot, tmp_path)
        f3 = storage.add_folder(cid, None, "临时")
        window.reload_courses()
        course = window.course_tree.topLevelItem(0)
        empty = next(course.child(i) for i in range(course.childCount())
                     if course.child(i).text(0) == "临时")
        window.course_tree.setCurrentItem(empty)
        monkeypatch.setattr("shuimu.gui.main_window.QMessageBox", _FakeBox)
        window._delete_current()
        assert storage.get_folder(f3) is None
        storage.close()

    def test_delete_dialog_counts_descendants(self, qtbot, tmp_path,
                                              monkeypatch):
        """删除弹框统计全部子孙(索引条目与子文件夹), 非直接子项."""
        window, storage, _cid, _f1, _f2, _rid, _course = _setup(qtbot, tmp_path)
        monkeypatch.setattr("shuimu.gui.main_window.QMessageBox", _FakeBox)
        _FakeBox.instances.clear()
        window.course_tree.setCurrentItem(
            window.course_tree.topLevelItem(0).child(0))     # 课件
        _FakeBox.click_mode = None                           # 取消, 只看弹框
        window._delete_current()
        text = _FakeBox.instances[-1].text
        # 课件 下: 链接(直属于课件) + 第1周/a.txt = 2 条索引, 1 个子文件夹
        assert "2 个索引条目" in text and "1 个子文件夹" in text
        _FakeBox.click_mode = None
        storage.close()

    def test_delete_nonempty_cascade_and_cancel(self, qtbot, tmp_path,
                                                monkeypatch):
        """非空弹框: 一键全部移除并删除(仅索引); 取消则原样保留."""
        window, storage, _cid, f1, _f2, rid, _course = _setup(qtbot, tmp_path)
        monkeypatch.setattr("shuimu.gui.main_window.QMessageBox", _FakeBox)
        window.course_tree.setCurrentItem(
            window.course_tree.topLevelItem(0).child(0))
        _FakeBox.click_mode = None                     # 取消分支
        window._delete_current()
        assert storage.get_folder(f1) is not None
        assert storage.get_resource(rid) is not None
        _FakeBox.click_mode = "remove"                 # 全部移除并删除
        window._delete_current()
        assert storage.get_folder(f1) is None
        assert storage.get_resource(rid) is None
        assert (tmp_path / "a.txt").exists()           # 磁盘不动
        _FakeBox.click_mode = None
        storage.close()


class TestMoveAndRegister:
    """移动到与登记落点."""

    def test_move_resource_via_picker(self, qtbot, tmp_path, monkeypatch):
        """索引条目经选择框移动到目标文件夹."""
        window, storage, _cid, f1, _f2, rid, course = _setup(qtbot, tmp_path)
        file_node = course.child(0).child(0).child(0)
        window.course_tree.setCurrentItem(file_node)
        monkeypatch.setattr("shuimu.gui.main_window.dialogs.FolderPickerDialog",
                            lambda *a, **k: _FakePicker(f1))
        window._move_current()
        assert storage.get_resource(rid)["folder_id"] == f1
        storage.close()

    def test_move_folder_excludes_descendants(self, qtbot, tmp_path,
                                              monkeypatch):
        """移动文件夹时选择框排除自身与子孙(排除集传入)."""
        window, storage, _cid, f1, f2, _rid, course = _setup(qtbot, tmp_path)
        seen = {}

        def fake_picker(_folders, _name, _parent=None, exclude_ids=None):
            seen["exclude"] = exclude_ids
            return _FakePicker(None)

        monkeypatch.setattr(
            "shuimu.gui.main_window.dialogs.FolderPickerDialog", fake_picker)
        window.course_tree.setCurrentItem(course.child(0).child(0))  # 第1周
        window._move_current()
        assert seen["exclude"] == {f2}                # 只排除自身与子孙
        assert storage.get_folder(f2)["parent_id"] is None
        assert storage.get_folder(f1) is not None
        storage.close()

    def test_register_lands_in_selected_folder(self, qtbot, tmp_path):
        """中栏登记落点跟随左栏选中的文件夹."""
        window, storage, _cid, f1, _f2, _rid, course = _setup(qtbot, tmp_path)
        window.course_tree.setCurrentItem(course.child(0))
        new_file = tmp_path / "b.txt"
        new_file.write_text("y")
        window._on_add_requested(str(new_file))
        row = storage.find_resource(storage.ensure_default_course(),
                                    str(new_file))
        assert row is not None and row["folder_id"] == f1
        # 选中的不是文件夹(课程节点)时落课程根
        window.course_tree.setCurrentItem(
            window.course_tree.topLevelItem(0))
        third = tmp_path / "c.txt"
        third.write_text("z")
        window._on_add_requested(str(third))
        row = storage.find_resource(storage.ensure_default_course(), str(third))
        assert row is not None and row["folder_id"] is None
        storage.close()

    def test_remove_index(self, qtbot, tmp_path, monkeypatch):
        """移除索引走确认, 只动索引行."""
        window, storage, _cid, _f1, _f2, rid, course = _setup(qtbot, tmp_path)
        file_node = course.child(0).child(0).child(0)
        window.course_tree.setCurrentItem(file_node)
        monkeypatch.setattr("shuimu.gui.main_window.QMessageBox", _FakeBox())
        window._remove_selected()
        assert storage.get_resource(rid) is None
        assert (tmp_path / "a.txt").exists()
        storage.close()


class _FakeDirDialog:
    """替代 QFileDialog.getExistingDirectory 的假件(返回固定目录).

    记录调用时的种子目录, 供断言"默认选项为管理区自动目录";
    附带 Option.ShowDirsOnly 占位以匹配真实接口.
    """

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


class TestCourseRealDirFlow:
    """建课目录选择流程与课程目录右键操作(流程体在 gui/course_files)."""

    def _window(self, qtbot, tmp_path):
        """构造主窗口(隔离路径由 conftest 负责)."""
        storage = Storage(str(tmp_path / "rd.db"))
        window = MainWindow(storage, schedule_path=str(tmp_path / "s.yaml"),
                            links_path=str(tmp_path / "l.yaml"))
        qtbot.addWidget(window)
        return window, storage

    def test_add_course_picks_real_dir(self, qtbot, tmp_path, monkeypatch):
        """建课: 名称 -> 目录选择器(种子为管理区同名目录) -> 落库."""
        window, storage = self._window(qtbot, tmp_path)
        monkeypatch.setattr("shuimu.gui.course_files.QInputDialog",
                            _FakeInput("数据结构"))
        picked = tmp_path / "chosen"
        picked.mkdir()
        fake = _FakeDirDialog(str(picked))
        monkeypatch.setattr("shuimu.gui.course_files.QFileDialog",
                            fake.instance())
        window._add_course()
        try:
            courses = {row["name"]: row for row in storage.list_courses()}
            assert "数据结构" in courses
            assert courses["数据结构"]["real_dir"] == str(picked)
            expected_seed = str(Path(config_module.default_courses_workspace())
                                / "数据结构")
            assert fake.seeds == [expected_seed]  # 默认选项 = 管理区自动目录
            assert Path(expected_seed).is_dir()   # 自动目录已建出
        finally:
            storage.close()

    def test_add_course_cancel_cleans_empty_dir(self, qtbot, tmp_path,
                                                monkeypatch):
        """选择器取消: 不建课, 预建空目录被清理."""
        window, storage = self._window(qtbot, tmp_path)
        monkeypatch.setattr("shuimu.gui.course_files.QInputDialog",
                            _FakeInput("取消课"))
        monkeypatch.setattr("shuimu.gui.course_files.QFileDialog",
                            _FakeDirDialog("").instance())
        window._add_course()
        try:
            names = [row["name"] for row in storage.list_courses()]
            assert "取消课" not in names  # 只剩默认课程
            assert not (Path(config_module.default_courses_workspace()) / "取消课").exists()
            assert "已取消" in window.statusBar().currentMessage()
        finally:
            storage.close()

    def test_add_course_duplicate_early_return(self, qtbot, tmp_path,
                                               monkeypatch):
        """重名在弹选择器之前就被拦下."""
        window, storage = self._window(qtbot, tmp_path)
        assert storage.add_course("重复课") > 0
        monkeypatch.setattr("shuimu.gui.course_files.QInputDialog",
                            _FakeInput("重复课"))
        fake = _FakeDirDialog(str(tmp_path))
        monkeypatch.setattr("shuimu.gui.course_files.QFileDialog",
                            fake.instance())
        window._add_course()
        try:
            assert not fake.seeds  # 未到目录选择一步
            assert "已存在" in window.statusBar().currentMessage()
        finally:
            storage.close()

    def test_course_menu_has_dir_actions(self, qtbot, tmp_path):
        """课程右键菜单含 设置/中栏显示/系统打开 文件目录."""
        window, storage = self._window(qtbot, tmp_path)
        try:
            top = window.course_tree.topLevelItem(0)  # 默认课程
            actions = [action.text()
                       for action in window._build_course_menu(top).actions()]
            assert "设置文件目录..." in actions
            assert "在中栏显示目录" in actions
            assert "在系统文件管理器打开" in actions
        finally:
            storage.close()

    def test_browse_course_dir_switches_center(self, qtbot, tmp_path):
        """在中栏显示目录: 切文件页并把工作目录定位到课程目录."""
        window, storage = self._window(qtbot, tmp_path)
        target = tmp_path / "浏览课目录"
        target.mkdir()
        cid = storage.add_course("浏览课", str(target))
        window.reload_courses()
        course_files.browse_course_dir(window, cid)
        try:
            assert window.center_tabs.currentWidget() is window.file_page
            assert window.workspace_root == str(target)
            assert "工作目录" in window.statusBar().currentMessage()
        finally:
            storage.close()

    def test_browse_course_dir_without_dir_hints(self, qtbot, tmp_path):
        """课程未设目录: 状态栏提示, 不切页不换目录."""
        window, storage = self._window(qtbot, tmp_path)
        cid = storage.add_course("无目录课", "")
        window.reload_courses()
        before_root = window.workspace_root
        before_tab = window.center_tabs.currentWidget()
        course_files.browse_course_dir(window, cid)
        try:
            assert window.center_tabs.currentWidget() is before_tab
            assert window.workspace_root == before_root
            assert "未设置文件目录" in window.statusBar().currentMessage()
        finally:
            storage.close()

    def test_browse_course_dir_missing_dir_keeps_root(self, qtbot, tmp_path,
                                                      monkeypatch):
        """目录已从磁盘消失: 保持当前工作目录并提示, 不崩."""
        window, storage = self._window(qtbot, tmp_path)
        cid = storage.add_course("失效目录课", str(tmp_path / "gone"))
        window.reload_courses()
        before_root = window.workspace_root
        warned = []
        monkeypatch.setattr("shuimu.gui.file_page.warn",
                            lambda *args, **kwargs: warned.append(args))
        course_files.browse_course_dir(window, cid)
        try:
            assert warned                    # 经文件页既有 warn 提示
            assert window.workspace_root == before_root
            assert "目录不存在" in window.statusBar().currentMessage()
        finally:
            storage.close()

    def test_set_course_dir(self, qtbot, tmp_path, monkeypatch):
        """设置文件目录: 选择器种子为当前目录, 落库并刷新提示."""
        window, storage = self._window(qtbot, tmp_path)
        cid = storage.add_course("改目录课", str(tmp_path / "old"))
        window.reload_courses()
        new_dir = tmp_path / "new"
        new_dir.mkdir()
        fake = _FakeDirDialog(str(new_dir))
        monkeypatch.setattr("shuimu.gui.course_files.QFileDialog",
                            fake.instance())
        course_files.set_course_dir_flow(window, cid)
        try:
            assert fake.seeds == [str(tmp_path / "old")]
            assert storage.get_course(cid)["real_dir"] == str(new_dir)
            assert "已设" in window.statusBar().currentMessage()
        finally:
            storage.close()

    def test_course_tooltip_shows_real_dir(self, qtbot, tmp_path):
        """课程节点悬浮提示含文件目录(未设置则不出现该行)."""
        window, storage = self._window(qtbot, tmp_path)
        storage.add_course("提示课", str(tmp_path / "dir"))
        window.reload_courses()
        try:
            tips = [window.course_tree.topLevelItem(index).toolTip(0)
                    for index in range(window.course_tree.topLevelItemCount())]
            assert any("文件目录" in tip and "提示课" in tip for tip in tips)
            # 回填后不变量: 每门课(含默认课程)都有文件目录
            assert all("文件目录" in tip for tip in tips)
        finally:
            storage.close()


class TestAddCourseImportsContents:
    """指定目录建课: 内容按结构出现在左栏 (2026-11-24 todo#4)."""

    def test_picked_contents_appear_in_tree(self, qtbot, tmp_path,
                                            monkeypatch):
        """选中的目录内容成为课程节点下的虚拟文件夹层级."""
        storage = Storage(str(tmp_path / "imp.db"))
        window = MainWindow(storage, schedule_path=str(tmp_path / "s.yaml"),
                            links_path=str(tmp_path / "l.yaml"))
        qtbot.addWidget(window)
        monkeypatch.setattr("shuimu.gui.course_files.QInputDialog",
                            _FakeInput("结构课"))
        src = tmp_path / "chosen-src"
        (src / "子目录").mkdir(parents=True)
        (src / "文件.txt").write_text("x", encoding="utf-8")
        monkeypatch.setattr("shuimu.gui.course_files.QFileDialog",
                            _FakeDirDialog(str(src)).instance())
        window._add_course()
        try:
            course = None
            for index in range(window.course_tree.topLevelItemCount()):
                item = window.course_tree.topLevelItem(index)
                if item.data(0, ROLE_COURSE_ID) is not None and \
                        item.text(0) == "结构课":
                    course = item
                    break
            assert course is not None
            # 课程即目录根: 不嵌同名文件夹, 子目录/文件直接挂课程
            assert [course.child(i).text(0)
                    for i in range(course.childCount())] == \
                ["子目录", "文件.txt"]
        finally:
            storage.close()


class TestAskAiMenu:
    """左栏课程右键"询问 AI"跳转预选 (2026-11-29 新问题6)."""

    def test_switches_tab_and_preselects(self, qtbot, tmp_path, monkeypatch):
        """插件可用: 切右栏 AI 页并调预选入口."""
        window, storage, cid, *_rest, _course = _setup(qtbot, tmp_path)
        monkeypatch.setattr(window.ctl.plugins, "get",
                            lambda _pid: SimpleNamespace(status="ok"))
        calls = []
        window.ai_tab.ask_about_course = \
            lambda course_id: calls.append(course_id) or True
        course_files.ask_ai_about_course(window, cid)
        try:
            assert window.tabs.currentWidget() is window.ai_tab
            assert calls == [cid]
        finally:
            storage.close()

    def test_plugin_disabled_shows_hint(self, qtbot, tmp_path, monkeypatch):
        """插件不可用: 状态栏提示, 不切页."""
        window, storage, cid, *_rest, _course = _setup(qtbot, tmp_path)
        monkeypatch.setattr(window.ctl.plugins, "get",
                            lambda _pid: SimpleNamespace(status="disabled"))
        course_files.ask_ai_about_course(window, cid)
        try:
            assert "未启用" in window.statusBar().currentMessage()
            assert window.tabs.currentWidget() is not window.ai_tab
        finally:
            storage.close()
