"""共享对话框辅助: 各 GUI 模块通用的弹窗函数与对话框类."""

import os
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from shuimu.core.actions import ActionResult
from shuimu.core.fileops import find_conflicts
from shuimu.gui import theme


def warn(parent, title: str, text: str) -> None:
    """弹出警告对话框(独立成函数便于测试替换)."""
    QMessageBox.warning(parent, title, text)


def ask_conflict(name: str, remaining: int, parent) -> tuple:
    """单个同名冲突决策框. 返回 (决策, 是否应用于其余全部).

    decision: replace(旧的移入回收站)/skip/keep_both(自动加 _1)/cancel.
    """
    box = QMessageBox(parent)
    box.setWindowTitle("同名冲突")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(f"“{name}” 在目标文件夹已存在。")
    box.setInformativeText("选择如何处理此项。")
    check = None
    if remaining > 1:
        # QCheckBox 须持局部引用: shiboken6 下无父 QObject 由 Python
        # 包装器拥有, 临时对象在语句结束即被回收, 对话框内成悬空指针
        check = QCheckBox(f"应用于其余 {remaining - 1} 个冲突")
        box.setCheckBox(check)
    btn_replace = box.addButton("覆盖(旧的移入回收站)",
                                QMessageBox.ButtonRole.YesRole)
    btn_skip = box.addButton("跳过", QMessageBox.ButtonRole.NoRole)
    btn_keep = box.addButton("两者都保留(自动加 _1)",
                             QMessageBox.ButtonRole.AcceptRole)
    btn_cancel = box.addButton("取消整次粘贴",
                               QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(btn_keep)
    # 显式绑逃逸键: 无 RejectRole 按钮时 Qt 隐式逃逸键会取 NoRole 按钮
    # (实测曾落"跳过"); 显式绑定后 Esc 确定性地取消整次粘贴.
    box.setEscapeButton(btn_cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is btn_replace:
        choice = "replace"
    elif clicked is btn_skip:
        choice = "skip"
    elif clicked is btn_keep:
        choice = "keep_both"
    elif clicked is btn_cancel:
        choice = "cancel"
    else:
        choice = "cancel"   # 窗口管理器关闭(clickedButton 为 None)兜底按取消
    apply_all = bool(check is not None and check.isChecked())
    return choice, apply_all


def resolve_conflicts(conflicts: list, ask) -> dict:
    """逐个询问同名冲突的处理方式.

    ask(name, remaining) -> (choice, apply_all) 由调用方注入(便于测试
    替换). 返回 {src: "replace"|"skip"|"keep_both"}, 取消整个粘贴返回
    None; 勾选"应用于其余全部"后其余冲突沿用当前决策.
    """
    policies = {}
    apply_all = None
    for i, (src, _dst) in enumerate(conflicts):
        if apply_all is None:
            choice, apply = ask(os.path.basename(src), len(conflicts) - i)
            if choice == "cancel":
                return None
            policies[src] = choice
            if apply:
                apply_all = choice
        else:
            policies[src] = apply_all
    return policies


def perform_paste(ctl, clipboard: dict, target: str, ask,
                  register=None) -> ActionResult:
    """应用内剪贴板粘贴内核(左栏课程树与中栏文件页共用).

    同名冲突逐个询问(ask 注入) -> 覆盖项先入回收站(索引行同步移除) ->
    复制或移动到 target; register(dst) 在每个成功项后回调(左栏用它把
    产物登记进课程, 返回是否登记成功). 取消或全跳过返回 ok=False 的
    结果, 不动磁盘. 剪切分支只移出成功项并保留剩余可重试.
    """
    paths = clipboard["paths"]
    policies = {}
    conflicts = find_conflicts(paths, target)
    if conflicts:
        policies = resolve_conflicts(conflicts, ask)
        if policies is None:
            return ActionResult(False, "已取消粘贴")
    skip_srcs = {src for src, policy in policies.items() if policy == "skip"}
    replace_dsts = [dst for src, dst in conflicts
                    if policies.get(src) == "replace"]
    if replace_dsts:
        ctl.file_delete(replace_dsts)
    todo = [p for p in paths if p not in skip_srcs]
    if not todo:
        return ActionResult(False, "已跳过全部项目")
    action = ctl.file_copy if clipboard["mode"] == "copy" else ctl.file_move
    result = action(todo, target)
    if register is not None:
        registered = sum(
            1 for item in result.detail.get("items", [])
            if item["status"] == "ok" and register(item["dst"]))
        result = ActionResult(result.ok, f"{result.message}, 已登记 {registered} 项",
                              result.detail)
    if clipboard["mode"] == "cut":
        done = {item["src"] for item in result.detail.get("items", [])
                if item["status"] == "ok"}
        remaining = [p for p in clipboard["paths"] if p not in done]
        clipboard["mode"] = "cut" if remaining else None
        clipboard["paths"] = remaining
    return result


def ok_cancel_box(parent, on_accept) -> QDialogButtonBox:
    """Ok/Cancel 按钮组: Ok 挂 primary 样式, 触发 on_accept(校验后 accept),
    Cancel 关闭对话框."""
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok
        | QDialogButtonBox.StandardButton.Cancel, parent)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setProperty(
        "primary", True)
    buttons.accepted.connect(on_accept)
    buttons.rejected.connect(parent.reject)
    return buttons


def confirm_network_enable(parent, manifest) -> bool:
    """network 插件启用确认框(启用即授权该插件访问在线服务)."""
    answer = QMessageBox.question(
        parent, "网络权限确认",
        f"插件「{manifest.name}」声明了网络权限.\n"
        "启用后允许它访问对应的在线服务(如学校统一认证). 启用?")
    return answer == QMessageBox.StandardButton.Yes


def _status_color(status: str) -> QColor:
    """留痕状态 -> 前景色(ok 绿 / failed 红 / 其余次要色)."""
    tk = theme.tokens()
    if status == "ok":
        return QColor(tk.success)
    if status == "failed":
        return QColor(tk.danger)
    return QColor(tk.fg_dim)


def format_operation_line(op) -> str:
    """留痕行格式化: [MM-DD HH:MM:SS] status action path_snapshot detail."""
    ts = time.strftime("%m-%d %H:%M:%S", time.localtime(op["started_at"]))
    parts = [f"[{ts}]", op["status"], op["action"]]
    if op["path_snapshot"]:
        parts.append(op["path_snapshot"])
    if op["detail"]:
        parts.append(str(op["detail"]))
    return " ".join(parts)


class FolderPickerDialog(QDialog):
    """选择目标虚拟文件夹(含课程根), 用于索引条目/文件夹的"移动到".

    folders 为课程的文件夹行(含 id/parent_id/name), 按父子关系建树;
    exclude_ids 中的节点置灰不可选(移动文件夹时排除自身与子孙).
    """

    def __init__(self, folders: list, course_name: str, parent=None,
                 exclude_ids: set = None):
        super().__init__(parent)
        self.setWindowTitle("移动到文件夹")
        self.resize(320, 380)
        layout = QVBoxLayout(self)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderHidden(True)
        layout.addWidget(self.tree)
        root = QTreeWidgetItem(self.tree, [f"{course_name} (课程根)"])
        root.setData(0, Qt.ItemDataRole.UserRole, None)
        nodes = {None: root}
        pending = list(folders)
        while pending:            # 父先于子插入, 孤儿行最终忽略
            for row in list(pending):
                if row["parent_id"] in nodes:
                    item = QTreeWidgetItem(nodes[row["parent_id"]], [row["name"]])
                    item.setData(0, Qt.ItemDataRole.UserRole, row["id"])
                    if exclude_ids and row["id"] in exclude_ids:
                        item.setDisabled(True)
                    nodes[row["id"]] = item
                    pending.remove(row)
        self.tree.expandAll()
        self.tree.setCurrentItem(root)
        layout.addWidget(ok_cancel_box(self, self.accept))

    def selected_folder_id(self):
        """当前选中文件夹 id, 课程根返回 None."""
        item = self.tree.currentItem()
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsEnabled:
            return None
        return item.data(0, Qt.ItemDataRole.UserRole)


def _detail_text(op) -> str:
    """留痕详情列文本: 路径快照 + detail JSON 拼接."""
    parts = []
    if op["path_snapshot"]:
        parts.append(op["path_snapshot"])
    if op["detail"]:
        parts.append(str(op["detail"]))
    return "  ".join(parts)


class LogPreviewDialog(QDialog):
    """操作留痕预览: 四列着色表格(时间/动作/状态/路径与详情), 只读.

    设计为非模态常开(主窗口持引用), 留痕由各操作写入后点刷新查看.
    """

    def __init__(self, storage, parent=None):
        super().__init__(parent)
        self.setWindowTitle("操作留痕")
        self.storage = storage
        self.resize(720, 480)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(
            ["时间", "动作", "状态", "路径与详情"])
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        row = QHBoxLayout()
        row.addStretch(1)
        refresh_btn = QPushButton("刷新", self)
        refresh_btn.setProperty("tool", True)
        refresh_btn.clicked.connect(self.refresh)
        row.addWidget(refresh_btn)
        close_btn = QPushButton("关闭", self)
        close_btn.setProperty("tool", True)
        close_btn.clicked.connect(self.close)
        row.addWidget(close_btn)
        layout.addLayout(row)

    def refresh(self) -> None:
        """从 operations 表重建预览内容(新到旧)."""
        ops = self.storage.list_operations()
        self.table.setRowCount(len(ops))
        for row, op in enumerate(ops):
            ts = time.strftime("%m-%d %H:%M:%S",
                               time.localtime(op["started_at"]))
            self.table.setItem(row, 0, QTableWidgetItem(ts))
            self.table.setItem(row, 1, QTableWidgetItem(op["action"]))
            status = QTableWidgetItem(op["status"])
            status.setForeground(_status_color(op["status"]))
            status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 2, status)
            detail = QTableWidgetItem(_detail_text(op))
            detail.setToolTip(_detail_text(op))
            self.table.setItem(row, 3, detail)
