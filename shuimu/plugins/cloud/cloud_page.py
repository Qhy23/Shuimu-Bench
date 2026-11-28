"""中栏"云盘"页签: 插件启用引导 / 分享链接浏览与挂载.

清华云盘分享链接免登录(公开分享): 粘贴链接 -> 浏览目录树并按课程名
自动匹配 -> 一键把匹配目录登记为课程链接资源. 数据全部经
controller.cloud_* 动作; 浏览只读不留痕, 挂载登记并留痕.

主视图上下两栏 (2026-11-28): 上栏 = 整盘目录结构树 (仅目录, 到课程
层为止, 层级由路径重建); 下栏 = 匹配到的课程 (本地匹配 待挂载 +
名录识别 课程·未建). 两栏行经 path 登记联动, 挂载/下载状态同步刷新.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMenu,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shuimu.core.config import workspace_root_value
from shuimu.core.controller import Controller
from shuimu.gui.stacked import build_stack
from shuimu.gui import theme
from shuimu.gui.dialogs import confirm_network_enable, warn

PAGE_DISABLED, PAGE_MAIN = 0, 1

_ROLE_PATH = Qt.ItemDataRole.UserRole
_ROLE_COURSE = Qt.ItemDataRole.UserRole + 1
_ROLE_RECOGNIZED = Qt.ItemDataRole.UserRole + 2


def _last_segment(path: str) -> str:
    """路径末段目录名: /专业核心课程/核仪器原理/ -> 核仪器原理."""
    return path.rstrip("/").rsplit("/", 1)[-1]


def _parent_path(path: str):
    """父路径: /a/b/ -> /a/; /a/ -> None (顶层)."""
    segments = [seg for seg in path.split("/") if seg]
    if len(segments) <= 1:
        return None
    return "/" + "/".join(segments[:-1]) + "/"


def _share_label_text(detail: dict) -> str:
    """标题文案: «分享名», 子目录扫描(?p=)时附范围提示."""
    title = detail.get("share") or "云盘资料库"
    scope = detail.get("path")
    if scope and scope != "/":
        return f"«{title}» 范围: {scope}"
    return f"«{title}»"


class CloudPage(QWidget):
    """中栏云盘页: 两态(未启用/主视图) + 浏览/挂载."""

    status_message = Signal(str)
    resources_changed = Signal()

    def __init__(self, ctl: Controller, parent=None):
        super().__init__(parent)
        self._ctl = ctl
        self._browse_url = ""          # 最近浏览成功的规范链接
        self._row_items = {}           # path -> [两栏中的行], 状态联动用
        self.stack = build_stack(self)
        self._build_disabled_page()
        self._build_main_page()
        self.refresh_state()

    # ---- 两页构建 ----

    def _build_disabled_page(self) -> None:
        """页 0: 未启用(说明 + 启用按钮)."""
        page = QWidget()
        column = QVBoxLayout(page)
        hint = QLabel("清华云盘插件可把云盘分享资料库中与子课程同名的"
                      "目录挂载为课程链接资源.\n"
                      "分享链接免登录(公开分享); 该插件需要访问网络,"
                      " 默认禁用.")
        hint.setWordWrap(True)
        column.addWidget(hint)
        self.enable_button = QPushButton("启用云盘插件")
        self.enable_button.clicked.connect(self._enable_plugin)
        column.addWidget(self.enable_button)
        column.addStretch(1)
        self.stack.addWidget(page)

    def _build_main_page(self) -> None:
        """页 1: 链接输入 + 目录/课程匹配表."""
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            "粘贴云盘分享链接(支持 ?p= 子目录), 如 "
            "https://cloud.tsinghua.edu.cn/d/<分享id>/")
        top.addWidget(self.url_edit, 1)
        self.browse_button = QPushButton("浏览")
        self.browse_button.clicked.connect(self._browse)
        top.addWidget(self.browse_button)
        self.mount_button = QPushButton("挂载到课程")
        self.mount_button.setToolTip(
            "把匹配到课程的目录登记为课程链接资源(重复挂载自动跳过)")
        self.mount_button.setEnabled(False)
        self.mount_button.clicked.connect(self._mount)
        top.addWidget(self.mount_button)
        column.addLayout(top)

        self.share_label = QLabel("")
        self.share_label.setStyleSheet(f"color: {theme.tokens().fg_dim};")
        column.addWidget(self.share_label)
        self.hint_label = QLabel("浏览后, 与课程同名的目录会自动匹配;"
                                 " 未匹配目录右键可手动挂载到指定课程."
                                 " 刷新课程名录(校园页签)后, 未建课程的"
                                 " 目录会识别出来, 可右键一键建课并挂载.")
        self.hint_label.setWordWrap(True)
        column.addWidget(self.hint_label)

        # 上下两栏 (2026-11-28): 上=整盘结构树, 下=匹配到的课程
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.dir_tree = QTreeWidget()
        self.dir_tree.setHeaderLabels(["目录", "匹配课程", "状态"])
        self.dir_tree.setColumnWidth(0, 260)
        self.dir_tree.header().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents)
        splitter.addWidget(self.dir_tree)
        self.course_list = QTreeWidget()
        self.course_list.setHeaderLabels(["目录", "匹配课程", "状态"])
        self.course_list.setColumnWidth(0, 260)
        self.course_list.header().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents)
        splitter.addWidget(self.course_list)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([420, 160])
        column.addWidget(splitter, 1)
        # 行右键单独挂载/下载/建课 (两栏同一套菜单逻辑)
        for widget in (self.dir_tree, self.course_list):
            widget.setContextMenuPolicy(
                Qt.ContextMenuPolicy.CustomContextMenu)
            widget.customContextMenuRequested.connect(
                lambda pos, view=widget: self._row_context_menu(view, pos))
        self.stack.addWidget(page)

    # ---- 状态机 ----

    def refresh_state(self) -> None:
        """按插件状态切页(零联网)."""
        record = self._ctl.plugins.get("cloud")
        if record is None or record.status != "ok":
            self.stack.setCurrentIndex(PAGE_DISABLED)
            return
        self.stack.setCurrentIndex(PAGE_MAIN)

    # ---- 动作 ----

    def refresh_theme(self) -> None:
        """主题切换后刷新内联次要文字颜色."""
        self.share_label.setStyleSheet(f"color: {theme.tokens().fg_dim};")

    def _enable_plugin(self) -> None:
        """启用云盘插件(经网络权限确认框)."""
        result = self._ctl.set_plugin_enabled(
            "cloud", True,
            confirm=lambda manifest: confirm_network_enable(self, manifest))
        if not result.ok:
            warn(self, "未能启用云盘插件", result.message)
        self.refresh_state()

    def _browse(self) -> None:
        """浏览分享库并填充匹配表."""
        url = self.url_edit.text().strip()
        if not url:
            self.hint_label.setText("请先粘贴分享链接.")
            return
        self._set_busy(True, "正在浏览分享库...")

        def _progress(count):
            """遍历进度提示(同步调用期间刷 UI)."""
            self.share_label.setText(f"正在浏览... 已扫描 {count} 个目录")
            QApplication.processEvents()
        result = self._ctl.cloud_browse(url, on_progress=_progress)
        self._set_busy(False)
        self.status_message.emit(result.message)
        if not result.ok:
            self.hint_label.setText(result.message)
            self.share_label.setText("")
            self._browse_url = ""
            self.mount_button.setEnabled(False)
            return
        self._browse_url = url
        self.hint_label.setText(result.message)
        self._fill_plans(result.detail)

    def _mount(self) -> None:
        """把匹配目录登记为课程链接资源."""
        if not self._browse_url:
            return
        self._set_busy(True, "正在挂载...")
        result = self._ctl.cloud_mount(self._browse_url)
        self._set_busy(False)
        self.status_message.emit(result.message)
        if not result.ok:
            self.hint_label.setText(result.message)
            return
        self.hint_label.setText(result.message)
        # 整库挂载处理全部匹配目录 -> 全部匹配行 (两栏) 置已挂载
        for rows in self._row_items.values():
            for item in rows:
                if item.data(0, _ROLE_COURSE) is not None:
                    item.setText(2, "已挂载")
        self.resources_changed.emit()

    def _set_row_state(self, item, state: str, course: str = "") -> None:
        """更新该行状态并同步两栏中的孪生行 (按 path 登记)."""
        path = item.data(0, _ROLE_PATH)
        for row in self._row_items.get(path, []):
            row.setText(2, state)
            if course:
                row.setText(1, course)

    def _row_context_menu(self, widget, pos) -> None:
        """行右键: 匹配行可单挂载/下载, 其余可手动/新建课程挂载."""
        item = widget.itemAt(pos)
        if item is None or item.data(0, _ROLE_PATH) is None:
            return
        menu = QMenu(self)
        if item.data(0, _ROLE_COURSE) is not None:
            action = menu.addAction("挂载此目录")
            action.setToolTip("只把该目录登记为其匹配课程的链接资源")
            action.triggered.connect(lambda: self._mount_row(item))
            download = menu.addAction("下载此目录...")
            download.setToolTip(
                "按目录结构下载到本地(默认该课程的真实文件目录)")
            download.triggered.connect(lambda: self._download_row(item))
        else:
            if item.data(0, _ROLE_RECOGNIZED):
                new_course = menu.addAction("新建课程并挂载")
                new_course.setToolTip(
                    "以该目录名新建本地课程, 并把目录登记为其链接资源")
                new_course.triggered.connect(
                    lambda: self._mount_row_new_course(item))
            manual = menu.addAction("挂载到课程...")
            manual.setToolTip("把该目录登记为指定课程的链接资源")
            manual.triggered.connect(lambda: self._mount_row_manual(item))
        menu.exec(widget.viewport().mapToGlobal(pos))

    def _mount_row_new_course(self, item) -> None:
        """识别为课程的目录: 以目录名建课并挂载 (2026-11-28).

        建课失败且课程已存在时改为挂到既有课程; 其余失败提示.
        """
        if not self._browse_url:
            return
        name = item.text(0)
        result = self._ctl.add_course(name)
        course_id = result.detail.get("course_id") if result.ok else None
        if course_id is None:
            existing = next(
                (row["id"] for row in self._ctl.storage.list_courses()
                 if row["name"] == name), None)
            if existing is None:
                self.status_message.emit(result.message)
                self.hint_label.setText(result.message)
                warn(self, "新建课程失败", result.message)
                return
            course_id = existing
        self._set_busy(True, "正在挂载...")
        mount = self._ctl.cloud_mount_one(
            self._browse_url, item.data(0, _ROLE_PATH),
            course_id=course_id)
        self._set_busy(False)
        self.status_message.emit(mount.message)
        self.hint_label.setText(mount.message)
        if mount.ok:
            self._set_row_state(item, "已挂载", name)
            self.resources_changed.emit()
        else:
            warn(self, "挂载失败", mount.message)

    def _mount_row_manual(self, item) -> None:
        """手动挂载未匹配目录: 选课程后登记 (2026-11-27)."""
        if not self._browse_url:
            return
        courses = list(self._ctl.storage.list_courses())
        if not courses:
            self.hint_label.setText("没有本地课程, 请先在左栏新建课程.")
            return
        names = [row["name"] for row in courses]
        name, ok = QInputDialog.getItem(
            self, "挂载到课程", "该目录登记到:", names, 0, False)
        if not ok:
            return
        course_id = next(row["id"] for row in courses
                         if row["name"] == name)
        self._set_busy(True, "正在挂载...")
        result = self._ctl.cloud_mount_one(
            self._browse_url, item.data(0, _ROLE_PATH), course_id=course_id)
        self._set_busy(False)
        self.status_message.emit(result.message)
        self.hint_label.setText(result.message)
        if result.ok:
            self._set_row_state(item, "已挂载", name)
            self.resources_changed.emit()

    def _mount_row(self, item) -> None:
        """单条挂载: 只登记该行目录, 更新行状态(2026-11-24 todo#5)."""
        if not self._browse_url:
            return
        self._set_busy(True, "正在挂载...")
        result = self._ctl.cloud_mount_one(
            self._browse_url, item.data(0, _ROLE_PATH))
        self._set_busy(False)
        self.status_message.emit(result.message)
        self.hint_label.setText(result.message)
        if result.ok:
            self._set_row_state(item, "已挂载")
            self.resources_changed.emit()

    def _download_row(self, item) -> None:
        """按结构下载该目录 (2026-11-24 todo#6): 选择落点后整树 zip 落盘."""
        if not self._browse_url:
            return
        course_id = item.data(0, _ROLE_COURSE)
        seed = ""
        if course_id is not None:
            seed = self._ctl.course_real_dir(course_id)
        picked = QFileDialog.getExistingDirectory(
            self, "选择下载位置", seed or workspace_root_value(
                self._ctl.config),
            options=QFileDialog.Option.ShowDirsOnly)
        if not picked:
            return
        self._set_busy(True, "正在下载目录...")

        def _progress(index, total, name):
            """逐文件进度提示(同步调用期间刷 UI)."""
            self.share_label.setText(f"正在下载 {index}/{total}: {name}")
            QApplication.processEvents()
        result = self._ctl.cloud_download(
            self._browse_url, item.data(0, _ROLE_PATH), out_dir=picked,
            on_progress=_progress)
        self._set_busy(False)
        self.status_message.emit(result.message)
        if result.ok:
            self._set_row_state(item, "已下载")
        if not result.ok:
            warn(self, "下载失败", result.message)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        """同步网络调用期间禁用按钮并提示(与学堂页同款取舍)."""
        self.browse_button.setEnabled(not busy)
        self.mount_button.setEnabled(
            not busy and bool(self._browse_url))
        if busy:
            self.share_label.setText(text)
            QApplication.processEvents()

    def _fill_plans(self, detail: dict) -> None:
        """浏览结果填充两栏: 上=整盘结构树, 下=匹配到的课程.

        三态: 匹配(待挂载) / 课程·未建(名录识别, 依赖 campus 页签刷新
        的课程名录缓存, 无名录时退化为两态) / 未匹配(容器与普通目录).
        层级由目录路径重建 (路径 -> 父链全部在遍历结果中).
        """
        self.share_label.setText(_share_label_text(detail))
        mounts = list(detail.get("mounts") or [])
        recognized = list(detail.get("recognized") or [])
        unmatched = list(detail.get("unmatched") or [])
        entries = {}   # path -> (名称, 课程, 状态, course_id)
        for m in mounts:
            entries[m["path"]] = (m["name"], m["course_name"], "待挂载",
                                  m.get("course_id"))
        for r in recognized:
            entries[r["path"]] = (r["name"], "", "课程·未建", None)
        for path in unmatched:
            entries.setdefault(path, (_last_segment(path), "", "", None))
        self.dir_tree.clear()
        self.course_list.clear()
        self._row_items = {}

        def decorate(item, path):
            """行角色与登记 (两栏共用)."""
            name, course, state, course_id = entries[path]
            item.setText(0, name)
            item.setText(1, course)
            item.setText(2, state)
            item.setData(0, _ROLE_PATH, path)
            if state == "待挂载":
                item.setData(0, _ROLE_COURSE, course_id)
            else:
                item.setForeground(1, Qt.GlobalColor.gray)
                if state == "课程·未建":
                    item.setData(0, _ROLE_RECOGNIZED, True)
            self._row_items.setdefault(path, []).append(item)
            return item

        nodes = {}

        def item_for(path):
            """取/建该路径的树行 (父链递归建; 缺席祖先补占位容器行)."""
            if path in nodes:
                return nodes[path]
            item = QTreeWidgetItem()
            nodes[path] = item
            if path in entries:
                decorate(item, path)
            else:
                item.setText(0, _last_segment(path))
                item.setData(0, _ROLE_PATH, path)
                self._row_items.setdefault(path, []).append(item)
            parent_path = _parent_path(path)
            if parent_path is None:
                self.dir_tree.addTopLevelItem(item)
            else:
                item_for(parent_path).addChild(item)
            return nodes[path]

        # 按路径序建树 (兄弟按名有序); 课程级目录同时进下栏
        courses = []
        for path in sorted(entries):
            item_for(path)
            if entries[path][2] in ("待挂载", "课程·未建"):
                courses.append((entries[path][0], path))
        for _name, path in sorted(courses):
            decorate(QTreeWidgetItem(
                self.course_list.invisibleRootItem()), path)
        self.dir_tree.expandAll()
        self.mount_button.setEnabled(bool(mounts))
