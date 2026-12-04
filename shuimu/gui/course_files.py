"""课程真实文件目录的 GUI 流程 (2026-11-23 todo#3).

建课时的目录选择/取消清理, 课程目录的修改与在文件管理器中打开;
独立成模块避免 main_window 超行数. 全部函数鸭子类型接收主窗口
(用其 ctl/statusBar/reload_courses/course_exists 等).
"""

import os

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QInputDialog

from shuimu.core.config import workspace_root_value
from shuimu.core.url_open import wslview_open


def add_course_flow(window) -> None:
    """新建课程: 输入名称 -> 选文件目录(默认管理区同名目录) -> 建课.

    重名在弹目录选择器之前拦下; 选择器取消则不建课并清理预建空目录.
    """
    name, ok = QInputDialog.getText(window, "新建课程", "课程名称:")
    if not ok or not name.strip():
        return
    name = name.strip()
    if window.ctl.course_exists(name):
        window.statusBar().showMessage(f"课程已存在: {name}")
        return
    auto_dir = window.ctl.prepare_course_dir(name)
    picked = QFileDialog.getExistingDirectory(
        window, f"选择「{name}」的文件目录",
        auto_dir or workspace_root_value(window.ctl.config),
        options=QFileDialog.Option.ShowDirsOnly)
    if not picked:
        discard_empty_dir(auto_dir)
        window.statusBar().showMessage("已取消新建课程")
        return
    result = window.ctl.add_course(name, real_dir=picked)
    window.statusBar().showMessage(result.message)
    if result.ok:
        window.reload_courses()


def discard_empty_dir(path: str) -> None:
    """建课取消时清掉预建的空目录(非空/失败不动)."""
    if not path:
        return
    try:
        os.rmdir(path)
    except OSError:
        pass  # 非空或已不存在: 保留现状


def set_course_dir_flow(window, course_id: int) -> None:
    """修改课程真实文件目录(下载默认地址)."""
    current = window.ctl.course_real_dir(course_id)
    picked = QFileDialog.getExistingDirectory(
        window, "选择该课程的文件目录",
        current or workspace_root_value(window.ctl.config),
        options=QFileDialog.Option.ShowDirsOnly)
    if not picked:
        return
    result = window.ctl.set_course_real_dir(course_id, picked)
    window.statusBar().showMessage(result.message)
    if result.ok:
        window.reload_courses()


def open_course_dir(window, course_id: int) -> None:
    """用系统文件管理器打开课程真实文件目录(WSL 经 wslview)."""
    path = window.ctl.course_real_dir(course_id)
    if not path:
        window.statusBar().showMessage("该课程未设置文件目录")
        return
    if wslview_open(path) is None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def browse_course_dir(window, course_id: int) -> None:
    """在中栏文件页显示课程真实文件目录 (2026-12-04 新问题8).

    切到中栏"文件"页签并把工作目录定位到该课程目录; 未设置目录时
    状态栏提示, 目录已从磁盘消失时由 set_workspace_root 保持现状
    并提示(与"在中栏定位"同一条路径).
    """
    path = window.ctl.course_real_dir(course_id)
    if not path:
        window.statusBar().showMessage("该课程未设置文件目录")
        return
    window.center_tabs.setCurrentWidget(window.file_page)
    window.set_workspace_root(path)


def ask_ai_about_course(window, course_id: int) -> None:
    """左栏课程右键"询问 AI": 切右栏 AI 页并预选该课程 (2026-11-29).

    AI 插件未启用/未配置或课程不在附带资料列表时状态栏提示, 不切页.
    """
    record = window.ctl.plugins.get("ai")
    if record is None or record.status != "ok":
        window.statusBar().showMessage("AI 插件未启用(需网络授权)")
        return
    window.tabs.setCurrentWidget(window.ai_tab)
    if not window.ai_tab.ask_about_course(course_id):
        window.statusBar().showMessage("AI 未配置, 或该课程不在附带资料列表")
