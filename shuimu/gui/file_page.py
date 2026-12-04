"""中栏文件浏览页: 工作目录定位 + QFileSystemModel 直读磁盘 + 资源管理器基本操作.

浏览不等于登记: 选中后点"加入选中课程"经 add_requested 信号交主窗口入库;
双击文件经 open_requested 信号交主窗口用系统默认程序打开
(打开分发逻辑集中在 main_window 一处, 便于测试替换).

文件操作(复制/剪切/粘贴/删除/重命名/新建文件夹)经 controller 留痕;
删除为移入回收站(后端分发见 core/trash.py). 剪贴板为应用内部状态,
不碰系统剪贴板. 已知边界: 删除工作目录自身或其祖先时视图行为未定义,
本轮不处理.
"""

import os

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFileSystemModel,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from shuimu.core.config import workspace_root_value
from shuimu.core.controller import Controller, detect_kind
from shuimu.core.paths import default_workspace_root
from shuimu.gui import dialogs, file_icons, plugin_menu, theme
from shuimu.gui.dialogs import warn


def _button(text: str, slot) -> QPushButton:
    """创建按钮并连接点击回调."""
    btn: QPushButton = QPushButton(text)
    btn.clicked.connect(slot)
    return btn


class FileSystemModel(QFileSystemModel):
    """文件系统模型(本页私有实例): 文件按后缀取图标 + 剪切置灰.

    只覆盖 DecorationRole/ForegroundRole 的只读展示, 不写模型数据;
    被置灰路径集合由页面在剪贴板变化时推入(set_cut_paths), 置灰色
    取当前主题 token 的 fg_dim(主题切换后下次重绘自动跟色).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cut_paths: set = set()

    @staticmethod
    def _key(path: str) -> str:
        """路径比较键: 统一分隔符与大小写.

        Qt 返回 `/` 分隔路径, Windows 下 pathlib 拼出 `\\`, 同一文件
        必须命中同一键, 否则剪切置灰在 Windows 上失效.
        """
        return os.path.normcase(os.path.normpath(path))

    def set_cut_paths(self, paths: set) -> None:
        """更新置灰路径集合并通知视图重绘(选中/展开状态不受影响).

        仅对增删路径逐个发 dataChanged(合法索引), 不整模型广播.
        """
        normalized = {self._key(path) for path in paths}
        if normalized == self._cut_paths:
            return
        old, self._cut_paths = self._cut_paths, normalized
        for path in old | self._cut_paths:
            index = self.index(path)
            if index.isValid():
                self.dataChanged.emit(
                    index.siblingAtColumn(0),
                    index.siblingAtColumn(self.columnCount() - 1))

    def is_cut(self, path: str) -> bool:
        """路径当前是否处于剪切置灰态(测试与页面查询用)."""
        return self._key(path) in self._cut_paths

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if (role == Qt.ItemDataRole.DecorationRole and index.column() == 0
                and not self.isDir(index)):
            return file_icons.file_type_icon(
                self.filePath(index), size=16, failed=False)
        if (role == Qt.ItemDataRole.ForegroundRole
                and self.is_cut(self.filePath(index))):
            return QColor(theme.tokens().fg_dim)
        return super().data(index, role)


class FileBrowserPage(QWidget):
    """文件浏览页(中栏"文件"页签)."""

    add_requested = Signal(str)    # 请求把选中路径登记进当前课程
    open_requested = Signal(str)   # 请求用系统默认程序打开文件
    plugin_requested = Signal(str, list)  # 请求运行插件(插件 id, 选中路径列表)
    status_message = Signal(str)   # 状态栏提示(工作目录切换/校验失败等)

    def __init__(self, controller: Controller = None,
                 workspace_root: str = None, clipboard: dict = None,
                 parent=None):
        super().__init__(parent)
        self._ctl = controller
        if workspace_root is None and controller is not None:
            # 启动默认目录 = 课程文件管理区 (2026-12-04 新问题9); 管理
            # 区可能尚未建出(首启无课程), 建之; 不可建则保持现状, 用户
            # 可经路径栏自行切换. 显式传入 workspace_root 时不动.
            workspace_root = workspace_root_value(controller.config)
            try:
                os.makedirs(workspace_root, exist_ok=True)
            except OSError:
                pass
        self._workspace_root = workspace_root or default_workspace_root()
        # 应用内部剪贴板; 可由主窗口注入共享实例(与左栏课程树互通),
        # 语义为原地变异更新, 各页不得整体重绑
        self._clipboard = clipboard if clipboard is not None \
            else {"mode": None, "paths": []}
        self._plugin_catalog = []  # 可用插件 manifest(主窗口推送)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # 路径栏: 显示并调整工作目录
        row = QHBoxLayout()
        self.root_edit = QLineEdit(self._workspace_root)
        self.root_edit.setToolTip("中栏工作目录, 回车生效")
        self.root_edit.returnPressed.connect(self._apply_root_edit)
        row.addWidget(self.root_edit)
        row.addWidget(_button("上级", self._go_up))
        row.addWidget(_button("浏览...", self._pick_workspace_root))
        layout.addLayout(row)
        self._build_file_view()
        self._build_actions()   # 直接调用以落在 pylint 的 __init__ 追溯内
        layout.addWidget(self.file_view)
        # 底部工具行: 主操作 + 工具小按钮(操作可发现性, 不再只依赖右键)
        row2 = QHBoxLayout()
        add_btn = _button("加入选中课程", self._request_add)
        add_btn.setProperty("primary", True)
        row2.addWidget(add_btn)
        row2.addStretch(1)
        undo_btn = _button("撤销", self._undo)
        undo_btn.setProperty("tool", True)
        row2.addWidget(undo_btn)
        mkdir_btn = _button("新建文件夹", self._mkdir)
        mkdir_btn.setProperty("tool", True)
        row2.addWidget(mkdir_btn)
        layout.addLayout(row2)

    def _build_file_view(self) -> None:
        """构建文件列表视图: 模型/列布局/排序/列显隐/交互模式."""
        self.file_model = FileSystemModel(self)
        self.file_model.setRootPath("")  # 模型挂载整个文件系统, 视图定位到工作目录
        self.file_view = QTreeView(self)
        self.file_view.setModel(self.file_model)
        self.file_view.setRootIndex(self.file_model.index(self._workspace_root))
        self.file_view.setColumnWidth(0, 280)
        self.file_view.setColumnWidth(1, 80)   # Size
        self.file_view.setColumnWidth(3, 150)  # Modified
        header = self.file_view.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
        # 表头点击排序(初始按名称升序) + 表头右键列显隐; 默认隐藏"类型"列
        self.file_view.setSortingEnabled(True)
        self.file_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.file_view.setColumnHidden(2, True)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_header_menu)
        # 多选 + 整行选中; 关闭内联编辑, 重命名一律走对话框+controller 留痕
        self.file_view.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        self.file_view.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.file_view.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.file_view.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.file_view.customContextMenuRequested.connect(self._show_context_menu)
        self.file_view.doubleClicked.connect(self._on_double_clicked)

    @property
    def workspace_root(self) -> str:
        """当前工作目录."""
        return self._workspace_root

    def selected_path(self):
        """当前选中项路径, 无选中返回 None."""
        index = self.file_view.currentIndex()
        if not index.isValid():
            return None
        return self.file_model.filePath(index)

    def selected_paths(self) -> list:
        """全部选中项路径(多选), 无选中返回空列表."""
        return [self.file_model.filePath(index)
                for index in self.file_view.selectionModel().selectedRows(0)]

    def current_dir(self):
        """选中目录; 选中文件时取其所在目录. 无选中返回 None."""
        path = self.selected_path()
        if path is None:
            return None
        if os.path.isfile(path):
            return os.path.dirname(path)
        return path

    def set_workspace_root(self, path: str) -> bool:
        """调整工作目录. 成功返回 True 并同步路径栏与视图."""
        path = os.path.abspath(os.path.expanduser(path.strip()))
        if not os.path.isdir(path):
            self.status_message.emit(f"目录不存在: {path}")
            self.root_edit.setText(self._workspace_root)
            warn(self, "无效的工作目录",
                 f"目录不存在或不可访问:\n{path}\n\n已保持当前工作目录不变.")
            return False
        self._workspace_root = path
        self.root_edit.setText(path)
        self.file_view.setRootIndex(self.file_model.index(path))
        self.status_message.emit(f"工作目录: {path}")
        return True

    def _apply_root_edit(self) -> None:
        self.set_workspace_root(self.root_edit.text())

    def _pick_workspace_root(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "选择工作目录", self._workspace_root)
        if path:
            self.set_workspace_root(path)

    def _go_up(self) -> None:
        parent = os.path.dirname(self._workspace_root)
        if parent != self._workspace_root:
            self.set_workspace_root(parent)

    def _on_double_clicked(self, index) -> None:
        """双击目录进入该目录, 双击文件交主窗口用系统默认程序打开."""
        if self.file_model.isDir(index):
            self.set_workspace_root(self.file_model.filePath(index))
            return
        self.open_requested.emit(self.file_model.filePath(index))

    def _request_add(self) -> None:
        """请求把选中项登记进课程(课程判定与入库归主窗口)."""
        path = self.selected_path()
        if path is None:
            self.status_message.emit("请先在中栏选中文件或目录")
            return
        self.add_requested.emit(path)

    # ---- 文件操作 ----

    def _build_actions(self) -> None:
        """创建操作 QAction 挂到视图(快捷键仅焦点在树内时生效).

        WidgetWithChildrenShortcut: 不抢路径栏输入框的原生 Ctrl+C/V/A,
        也与主窗口 Ctrl+=/-/0 缩放键无重叠.
        """

        def make(text: str, slot, key: str = None) -> QAction:
            act = QAction(text, self)
            if key:
                act.setShortcut(QKeySequence(key))
            act.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            act.triggered.connect(slot)
            self.file_view.addAction(act)
            return act

        self.act_copy = make("复制", self._copy_selected, "Ctrl+C")
        self.act_cut = make("剪切", self._cut_selected, "Ctrl+X")
        self.act_paste = make("粘贴", self._paste, "Ctrl+V")
        self.act_delete = make("删除", self._delete_selected, "Delete")
        self.act_rename = make("重命名", self._rename_current, "F2")
        self.act_select_all = make("全选", self._select_all, "Ctrl+A")
        self.act_mkdir = make("新建文件夹", self._mkdir)
        self.act_undo = make("撤销", self._undo, "Ctrl+Z")

    def _show_context_menu(self, pos) -> None:
        index = self.file_view.indexAt(pos)
        self._ensure_clicked_selected(index)
        on_dir = index.isValid() and self.file_model.isDir(index)
        menu = self._build_context_menu(index.isValid(), on_dir)
        menu.exec(self.file_view.viewport().mapToGlobal(pos))

    def _ensure_clicked_selected(self, index) -> None:
        """右键的条目未在选中集内时, 把选择切到该条目.

        否则菜单动作会作用于旧的选中项而非用户所见项.
        """
        if index.isValid() and not self.file_view.selectionModel().isSelected(index):
            self.file_view.setCurrentIndex(index)
            self.file_view.selectionModel().select(
                index, QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows)

    def set_plugin_catalog(self, manifests: list) -> None:
        """主窗口推送可用插件 manifest 列表(状态 ok), 菜单据此过滤."""
        self._plugin_catalog = list(manifests)

    def _plugin_actions(self, kinds: set) -> list:
        """适用于当前所选全部类型的插件清单(委托共用助手, 保留方法名便于测试)."""
        return plugin_menu.applicable_plugins(self._plugin_catalog, kinds)

    def _build_context_menu(self, on_item: bool, on_dir: bool = False) -> QMenu:
        """构造右键菜单(与弹出分离, 便于测试).

        on_item 为在条目上右键; on_dir 表示该条目是目录(菜单加粘贴).
        空白处只给粘贴/新建/全选.
        """
        menu = QMenu(self)
        if on_item:
            menu.addAction("打开", self._open_current)
            menu.addAction("加入课程", self._request_add)
            plugin_menu.add_plugin_submenu(
                menu, self._plugin_catalog,
                {detect_kind(p) for p in self.selected_paths()},
                lambda pid: self.plugin_requested.emit(
                    pid, self.selected_paths()))
            menu.addSeparator()
            menu.addAction(self.act_copy)
            menu.addAction(self.act_cut)
            if on_dir:
                menu.addAction(self.act_paste)
            menu.addSeparator()
            menu.addAction(self.act_rename)
            menu.addAction(self.act_delete)
        else:
            menu.addAction(self.act_paste)
            menu.addAction(self.act_mkdir)
            menu.addSeparator()
            menu.addAction(self.act_undo)
            menu.addAction(self.act_select_all)
        self.act_paste.setEnabled(bool(self._clipboard["paths"]))
        return menu

    def _open_current(self) -> None:
        """对当前项执行与双击一致的行为."""
        index = self.file_view.currentIndex()
        if index.isValid():
            self._on_double_clicked(index)

    def _ctl_or_hint(self):
        """取 controller; 未注入时状态栏提示(浏览功能不受影响)."""
        if self._ctl is None:
            self.status_message.emit("控制器不可用, 无法执行文件操作")
            return None
        return self._ctl

    def _selected_or_hint(self) -> list:
        """取全部选中路径; 空选时状态栏提示."""
        paths = self.selected_paths()
        if not paths:
            self.status_message.emit("请先选中文件或目录")
        return paths

    def _show_header_menu(self, pos) -> None:
        """表头右键: 弹出列显隐菜单."""
        self._header_menu().exec(
            self.file_view.header().mapToGlobal(pos))

    def _header_menu(self) -> QMenu:
        """构建列显隐菜单(勾选切换; 独立成函数便于测试)."""
        menu = QMenu(self)
        for col in range(self.file_model.columnCount()):
            title = self.file_model.headerData(
                col, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
            act = QAction(str(title), menu)
            act.setCheckable(True)
            act.setChecked(not self.file_view.isColumnHidden(col))
            act.toggled.connect(
                lambda on, c=col: self.file_view.setColumnHidden(c, not on))
            menu.addAction(act)
        return menu

    def _sync_cut_highlight(self) -> None:
        """剪切置灰: 剪贴板为 cut 时置灰源路径集合, 其余情形清空.

        在本页剪/复制/粘贴后调用; 剪贴板为主窗口注入的共享实例时,
        其他持有方的变更不通知本页, 置灰以其下次自身操作为准.
        """
        paths = (set(self._clipboard["paths"])
                 if self._clipboard["mode"] == "cut" else set())
        self.file_model.set_cut_paths(paths)

    def _copy_selected(self) -> None:
        paths = self._selected_or_hint()
        if not paths:
            return
        self._clipboard["mode"] = "copy"
        self._clipboard["paths"] = paths
        self._sync_cut_highlight()
        self.status_message.emit(f"已复制 {len(paths)} 项")

    def _cut_selected(self) -> None:
        paths = self._selected_or_hint()
        if not paths:
            return
        self._clipboard["mode"] = "cut"
        self._clipboard["paths"] = paths
        self._sync_cut_highlight()
        self.status_message.emit(f"已剪切 {len(paths)} 项(粘贴后生效)")

    def _paste(self) -> None:
        """粘贴到目标目录(Explorer 语义).

        恰好选中一个目录时贴入该目录(树形视图展开子目录浏览时,
        工作目录并未跟着变, 须以选中为准), 否则贴进当前工作目录.
        冲突决策与执行在 dialogs.perform_paste(与左栏课程树共用内核);
        中栏粘贴只落盘, 登记仍走"加入选中课程".
        """
        if not self._clipboard["paths"]:
            self.status_message.emit("剪贴板为空")
            return
        ctl = self._ctl_or_hint()
        if ctl is None:
            return
        result = dialogs.perform_paste(ctl, self._clipboard,
                                       self._paste_target(),
                                       self._ask_conflict)
        self._sync_cut_highlight()
        self.status_message.emit(result.message)

    def _paste_target(self) -> str:
        """粘贴目标: 恰好选中一个目录时该目录, 否则当前工作目录."""
        paths = self.selected_paths()
        if len(paths) == 1 and os.path.isdir(paths[0]):
            return paths[0]
        return self._workspace_root

    def _resolve_conflicts(self, conflicts: list):
        """逐个询问同名冲突(委托共享实现, 注入本页可替换的 _ask_conflict)."""
        return dialogs.resolve_conflicts(conflicts, self._ask_conflict)

    def _ask_conflict(self, name: str, remaining: int) -> tuple:
        """单个同名冲突决策框(委托共享实现, 保留方法名便于测试替换)."""
        return dialogs.ask_conflict(name, remaining, self)

    def _undo(self) -> None:
        """Ctrl+Z: 撤销最近一次文件页操作."""
        ctl = self._ctl_or_hint()
        if ctl is None:
            return
        result = ctl.undo()
        self.status_message.emit(result.message)

    def _delete_selected(self) -> None:
        paths = self._selected_or_hint()
        if not paths:
            return
        ctl = self._ctl_or_hint()
        if ctl is None:
            return
        names = [os.path.basename(p) for p in paths]
        preview = "\n".join(names[:5]) + ("\n..." if len(names) > 5 else "")
        answer = QMessageBox.question(
            self, "删除",
            f"把选中的 {len(paths)} 个项目移入回收站?\n\n{preview}\n\n可从回收站找回.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        result = ctl.file_delete(paths)
        self.status_message.emit(result.message)

    def _rename_current(self) -> None:
        path = self.selected_path()
        if path is None:
            self.status_message.emit("请先选中要重命名的项目")
            return
        ctl = self._ctl_or_hint()
        if ctl is None:
            return
        name, ok = QInputDialog.getText(self, "重命名", "新名称:",
                                        text=os.path.basename(path))
        if not ok:
            return
        if not name.strip() or name.strip() == os.path.basename(path):
            self.status_message.emit("名称未变化")
            return
        result = ctl.file_rename(path, name)
        self.status_message.emit(result.message)

    def _mkdir(self) -> None:
        ctl = self._ctl_or_hint()
        if ctl is None:
            return
        name, ok = QInputDialog.getText(self, "新建文件夹", "名称:",
                                        text="新建文件夹")
        if not ok:
            return
        result = ctl.file_mkdir(self._workspace_root, name)
        self.status_message.emit(result.message)

    def _select_all(self) -> None:
        self.file_view.selectAll()
