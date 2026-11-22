"""插件菜单共用助手: 中栏文件页与左栏课程树共用的"插件"子菜单构建.

适配规则: 所选每一项的类型都在插件 applies_to 内才显示, 混选
不适用类型时整项隐藏 (沿用文件页既有语义, 自 file_page 平移).
"""

from PySide6.QtWidgets import QMenu


def applicable_plugins(catalog: list, kinds: set) -> list:
    """返回适用于 kinds 全部类型的插件 manifest 清单 (kinds 为空即空)."""
    if not kinds:
        return []
    return [m for m in catalog if kinds <= set(m.applies_to)]


def add_plugin_submenu(menu: QMenu, catalog: list, kinds: set,
                       on_trigger) -> QMenu:
    """向 menu 追加"插件"子菜单; 无适用插件时不追加, 返回子菜单或 None.

    on_trigger(plugin_id) 在点击插件项时由菜单回调, 目标路径由
    调用方在回调里现取(保持触发时现取的既有语义).
    """
    plugins = applicable_plugins(catalog, kinds)
    if not plugins:
        return None
    sub = menu.addMenu("插件")
    for manifest in plugins:
        act = sub.addAction(manifest.name)
        act.setToolTip(manifest.description)
        # 默认参绑定 id, 防循环变量闭包陷阱
        act.triggered.connect(
            lambda _checked=False, pid=manifest.id: on_trigger(pid))
    return sub
