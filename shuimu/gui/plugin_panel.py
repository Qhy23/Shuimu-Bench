"""左栏插件面板: 全部插件记录 + 启用/禁用按钮 (自 main_window 分出).

面板只做展示与状态切换入口, 动作经信号交主窗口执行(门禁确认/
页签显隐/目录刷新都在宿主); app 型插件的"运行"入口见 reload 的
run_requested 回调接线.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


def _button(text: str, slot) -> QPushButton:
    """创建按钮并连接点击回调."""
    btn: QPushButton = QPushButton(text)
    btn.clicked.connect(slot)
    return btn


class PluginPanel(QWidget):
    """左栏"插件"页: 插件清单树 + 每行启用/禁用按钮."""

    toggle_requested = Signal(str, bool)   # 请求切换启用状态 (插件 id, 启用)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("pluginTree")
        self.tree.setHeaderLabels(["插件", ""])
        self.tree.setRootIsDecorated(False)
        layout.addWidget(self.tree)

    def reload(self, records: list) -> None:
        """按插件记录重建树: 每行名称 + 启用/禁用按钮.

        broken/disabled 灰显; manifest 缺失的损坏记录跳过.
        """
        self.tree.clear()
        for record in records:
            if record.manifest is None:
                continue
            manifest = record.manifest
            item = QTreeWidgetItem([manifest.name, ""])
            item.setToolTip(
                0, f"{manifest.id} v{manifest.version}\n"
                   f"权限: {'/'.join(manifest.permissions)}\n"
                   f"{manifest.description}")
            self.tree.addTopLevelItem(item)
            if record.status == "broken":
                item.setForeground(0, QBrush(Qt.GlobalColor.gray))
                item.setText(1, "损坏")
                continue
            enabled = record.status == "ok"
            if not enabled:
                item.setForeground(0, QBrush(Qt.GlobalColor.gray))
            button = _button("禁用" if enabled else "启用",
                             lambda _checked=False, pid=manifest.id,
                             en=not enabled:
                             self.toggle_requested.emit(pid, en))
            self.tree.setItemWidget(item, 1, button)
