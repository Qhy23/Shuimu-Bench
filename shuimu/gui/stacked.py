"""QStackedWidget 多态页骨架共用 (campus/cloud 等页签同款容器形态)."""

from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget


def build_stack(container: QWidget) -> QStackedWidget:
    """容器内建零边距纵向布局并返回其中的页栈."""
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    stack = QStackedWidget()
    layout.addWidget(stack)
    return stack
