"""设置对话框测试: 字段构建, 差异收集, 校验拦截."""

from copy import deepcopy

import pytest

from shuimu.core.config import DEFAULTS
from shuimu.core.storage import Storage
from shuimu.gui.main_window import MainWindow
from shuimu.gui.settings_dialog import (
    SettingsDialog,
    open_settings,
    semester_monday_hint,
)


def _config(**tweaks):
    """默认配置的副本, 可按 schedule.week_count=18 形式覆写点号键."""
    cfg = deepcopy(DEFAULTS)
    for key, value in tweaks.items():
        section, name = key.split(".")
        cfg[section][name] = value
    return cfg


@pytest.fixture()
def dialog(qtbot):
    """默认配置构建的设置对话框."""
    widget = SettingsDialog(_config())
    qtbot.addWidget(widget)
    return widget


class TestBuildAndCollect:
    """构建与差异收集."""

    def test_pages_built(self, dialog):
        """五个页签按序构建."""
        assert [dialog.tabs.tabText(i)
                for i in range(dialog.tabs.count())] == \
            ["通用", "学期", "文件与目录", "整理", "AI"]

    def test_initial_values_from_config(self, qtbot):
        """路径/学期等字段初值取自配置(而非会话状态)."""
        cfg = _config(**{"fileops.trash_dir": "/tmp/trash",
                         "schedule.week_count": 18,
                         "schedule.semester_start": "2026-09-14"})
        widget = SettingsDialog(cfg)
        qtbot.addWidget(widget)
        assert widget._editors["fileops.trash_dir"]() == "/tmp/trash"
        assert widget._editors["schedule.week_count"]() == 18
        assert widget._editors["schedule.semester_start"]() == "2026-09-14"

    def test_combo_max_visible_field(self, qtbot):
        """通用页含下拉列表可见项数字段, 初值取自配置."""
        cfg = _config(**{"app.combo_max_visible": 8})
        widget = SettingsDialog(cfg)
        qtbot.addWidget(widget)
        assert widget._editors["app.combo_max_visible"]() == 8

    def test_semester_disabled_when_unset(self, dialog):
        """学期起点未配置时不勾选, 收集值为空串."""
        assert dialog._editors["schedule.semester_start"]() == ""

    def test_collect_returns_only_diff(self, dialog):
        """只有改动过的键进入差异."""
        dialog._editors["fileops.trash_dir"] = lambda: "/new/trash"
        changes, errors = dialog._collect()
        assert not errors
        assert changes == {"fileops.trash_dir": "/new/trash"}

    def test_collect_normalizes_paths(self, dialog):
        """路径去首尾空白后与基线比较."""
        dialog._editors["fileops.trash_dir"] = lambda: "  "
        changes, _ = dialog._collect()
        assert changes == {}  # 空串与默认一致


class TestCategoriesEditor:
    """整理类别表编辑."""

    def test_rows_built_from_config(self, dialog):
        """类别行按配置顺序填充."""
        names = [dialog.category_table.item(row, 0).text()
                 for row in range(dialog.category_table.rowCount())]
        assert names == list(DEFAULTS["organize"]["categories"])

    def test_collect_categories_with_new_row(self, dialog):
        """新增行参与收集, 空行跳过, 扩展名归一化."""
        dialog._append_category_row("压缩包2", "ZIP, rar")
        dialog._append_category_row("", "")
        value = dialog._categories_value()
        assert value["压缩包2"] == "ZIP, rar"
        assert "" not in value

    def test_duplicate_name_rejected(self, dialog):
        """重复类别名在收集时报错, 不产生差异."""
        dialog._append_category_row("文档", ".xyz")
        changes, errors = dialog._collect()
        assert changes == {}
        assert any("类别重复" in e for e in errors)


class TestAcceptFlow:
    """保存接受流程."""

    def test_accept_collects_changes(self, dialog):
        """有效改动接受关闭, changes 可取."""
        dialog._editors["schedule.week_count"] = lambda: 18
        dialog._accept()
        assert dialog.result() == SettingsDialog.DialogCode.Accepted
        assert dialog.changes() == {"schedule.week_count": 18}

    def test_accept_blocked_on_invalid(self, dialog, monkeypatch):
        """校验失败弹警告且不关闭."""
        warned = []
        monkeypatch.setattr("shuimu.gui.settings_dialog.warn",
                            lambda *args: warned.append(args))
        dialog._editors["organize.fallback_category"] = lambda: "  "
        dialog._accept()
        assert warned and not dialog.changes()

    def test_monday_hint(self):
        """周一无提示, 非周一提示错位风险."""
        assert semester_monday_hint("") == ""
        assert semester_monday_hint("2026-09-14") == ""  # 周一
        assert "周三" in semester_monday_hint("2026-09-16")
        assert "错位" in semester_monday_hint("2026-09-16")

    def test_non_monday_needs_confirm(self, dialog, monkeypatch):
        """非周一保存需确认, 拒绝则不关闭."""
        monkeypatch.setattr(
            "shuimu.gui.settings_dialog.QMessageBox.question",
            lambda *args, **kwargs: 0)  # No
        dialog._editors["schedule.semester_start"] = lambda: "2026-09-16"
        dialog._accept()
        assert dialog.changes() == {}


class TestMainWindowWiring:
    """主窗口齿轮菜单 -> 设置对话框 -> 热改项应用接线."""

    def test_open_settings_saves_and_applies(self, qtbot, tmp_path,
                                             monkeypatch):
        """保存后写用户层并应用热改项(主题/学期刷新)."""
        class _StubDialog:
            """替身: 无表单, 固定返回一组改动."""

            def __init__(self, _config, _parent=None):
                self._changes = {"app.theme": "light",
                                 "schedule.week_count": 18}

            def exec(self):
                """模拟用户点了保存."""
                return True

            def changes(self):
                """固定差异集."""
                return dict(self._changes)

        monkeypatch.setattr("shuimu.gui.settings_dialog.SettingsDialog",
                            _StubDialog)
        storage = Storage(str(tmp_path / "w.db"))
        window = MainWindow(storage, schedule_path=str(tmp_path / "s.yaml"),
                            links_path=str(tmp_path / "l.yaml"))
        qtbot.addWidget(window)
        refreshed = []
        monkeypatch.setattr(window.schedule_tab,
                            "refresh", lambda: refreshed.append(True))
        themes = []
        monkeypatch.setattr(window, "set_app_theme", themes.append)
        open_settings(window)
        try:
            assert themes == ["light"]
            assert refreshed == [True]
            assert window.ctl.config["schedule"]["week_count"] == 18
            assert "已写入用户数据目录" in window.statusBar().currentMessage()
        finally:
            storage.close()

    def test_open_settings_cancelled_noop(self, qtbot, tmp_path, monkeypatch):
        """取消对话框不触盘不改配置."""
        class _StubDialog:
            """替身: 模拟取消."""

            def __init__(self, _config, _parent=None):
                """与真实对话框同签名."""

            def exec(self):
                """模拟用户取消."""
                return False

            def changes(self):
                """取消后不应被取值."""
                return {}

        monkeypatch.setattr("shuimu.gui.settings_dialog.SettingsDialog",
                            _StubDialog)
        storage = Storage(str(tmp_path / "w2.db"))
        window = MainWindow(storage, schedule_path=str(tmp_path / "s.yaml"),
                            links_path=str(tmp_path / "l.yaml"))
        qtbot.addWidget(window)
        before = window.ctl.config["schedule"]["week_count"]
        open_settings(window)
        try:
            assert window.ctl.config["schedule"]["week_count"] == before
        finally:
            storage.close()


class TestWorkspaceRootField:
    """课程文件管理区字段(文件与目录页)."""

    def test_field_collects_diff(self, qtbot):
        """初值为空, 改动进入差异收集."""
        widget = SettingsDialog(_config())
        qtbot.addWidget(widget)
        assert widget._editors["workspace.root"]() == ""
        widget._editors["workspace.root"] = lambda: "/new/ws"
        changes, errors = widget._collect()
        assert not errors
        assert changes == {"workspace.root": "/new/ws"}

