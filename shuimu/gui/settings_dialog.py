"""设置对话框: GUI 修改 config 可编辑项.

字段类型/范围/标签复用 core.config.CONFIG_FIELDS, 控件形态与
plugin_runner 同款(int 用 QSpinBox, path 带浏览按钮). 对话框只负责
收集与基线的差异(changes), 校验/写用户层/留痕/内存刷新归
Controller.config_set; 可热改项(主题/字号/学期)由主窗口即时应用.
"""

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shuimu.core.config import CONFIG_FIELDS, get_field, normalize_field
from shuimu.core.paths import default_courses_workspace
from shuimu.gui import theme
from shuimu.gui.dialogs import ok_cancel_box, warn

_WEEKDAY_NAMES = ("一", "二", "三", "四", "五", "六", "日")


def semester_monday_hint(iso: str) -> str:
    """学期起点非周一时的提示文案; 是周一或未启用返回空串."""
    if not iso:
        return ""
    weekday = QDate.fromString(iso, "yyyy-MM-dd").dayOfWeek()  # 1=周一
    if weekday == 1:
        return ""
    return (f"所选日期是周{_WEEKDAY_NAMES[weekday - 1]}, "
            "学期起点约定为第 1 周的周一, 周次显示会整体错位.\n仍要保存?")


class SettingsDialog(QDialog):
    """分页编辑配置; 保存时给出与打开时有效值的差异."""

    def __init__(self, config: dict, parent=None):
        super().__init__(parent)
        self._config = config
        self._baseline = {   # 键 -> 打开时的归一化值(diff 基准)
            key: normalize_field(key, get_field(config, key))
            for key in CONFIG_FIELDS}
        self._editors = {}   # 键 -> 取值回调(返回原始值, 归一化统一做)
        self._changes = {}
        self.setWindowTitle("设置")
        self.resize(560, 500)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        layout.addWidget(self.tabs)
        hint = QLabel("保存后立即生效(主题/字号/学期等热改项当场刷新); "
                      "配置写入用户数据目录 config.yaml, 优先级高于项目根, "
                      "不改动仓库内文件.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(ok_cancel_box(self, self._accept))
        self._build_general_page()
        self._build_semester_page()
        self._build_paths_page()
        self._build_organize_page()
        self._build_ai_page()

    # ---- 各页构建 ----

    def _build_general_page(self) -> None:
        """通用页: 主题与字号(初始取当前会话状态, 保存即持久)."""
        page = QWidget(self.tabs)
        form = QFormLayout(page)
        combo = QComboBox(page)
        for name, label in theme.theme_choices():
            combo.addItem(label, name)
        combo.setCurrentIndex(max(combo.findData(theme.current_name()), 0))
        self._editors["app.theme"] = combo.currentData
        form.addRow(_label("app.theme"), combo)

        spin = QSpinBox(page)
        _apply_int_range(spin, "app.font_size")
        spin.setValue(theme.current_font_px())
        spin.setToolTip("运行时 Ctrl+=/- 可临时调整; 在此保存后作为启动默认")
        self._editors["app.font_size"] = spin.value
        form.addRow(_label("app.font_size"), spin)

        combo_spin = QSpinBox(page)
        _apply_int_range(combo_spin, "app.combo_max_visible")
        combo_spin.setValue(int(
            self._config.get("app", {}).get("combo_max_visible", 5)))
        self._editors["app.combo_max_visible"] = combo_spin.value
        form.addRow(_label("app.combo_max_visible"), combo_spin)
        self.tabs.addTab(page, "通用")

    def _build_semester_page(self) -> None:
        """学期页: 周次启用开关 + 起点 + 总周数."""
        page = QWidget(self.tabs)
        form = QFormLayout(page)
        wrap = QWidget(page)
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        enabled = QCheckBox("启用周次显示", wrap)
        date_edit = QDateEdit(wrap)
        date_edit.setCalendarPopup(True)
        date_edit.setDisplayFormat("yyyy-MM-dd")
        date_edit.setDate(QDate.currentDate())
        initial = self._baseline["schedule.semester_start"]
        if initial:
            enabled.setChecked(True)
            date_edit.setDate(QDate.fromString(initial, "yyyy-MM-dd"))
        date_edit.setEnabled(enabled.isChecked())
        enabled.toggled.connect(date_edit.setEnabled)
        row.addWidget(enabled)
        row.addWidget(date_edit)
        form.addRow(_label("schedule.semester_start"), wrap)

        def _semester_start():
            return date_edit.date().toString("yyyy-MM-dd") \
                if enabled.isChecked() else ""
        self._editors["schedule.semester_start"] = _semester_start

        week_spin = QSpinBox(page)
        _apply_int_range(week_spin, "schedule.week_count")
        week_spin.setSpecialValueText("不限制(0)")
        week_spin.setValue(self._baseline["schedule.week_count"])
        week_spin.setToolTip("秋季 16 课+2 考+5 寒假共 23, 春季 16+2 共 18; "
                             "学期外周显示\"假期\"")
        self._editors["schedule.week_count"] = week_spin.value
        form.addRow(_label("schedule.week_count"), week_spin)
        self.tabs.addTab(page, "学期")

    def _build_paths_page(self) -> None:
        """文件与目录页: 管理区/回收站/学堂下载目录(空串用各自默认)."""
        page = QWidget(self.tabs)
        form = QFormLayout(page)
        ws_row = _path_row(
            page, self._baseline["workspace.root"],
            f"课程文件的统一存放区, 建课自动建同名子目录; 空 = 默认 "
            f"{default_courses_workspace()}")
        ws_row.setToolTip("新建课程的文件目录默认选项取自这里; "
                          "已有课程的目录不受改动影响")
        self._editors["workspace.root"] = ws_row.text
        form.addRow(_label("workspace.root"), ws_row)
        trash_row = _path_row(page, self._baseline["fileops.trash_dir"],
                              "空 = 系统回收站(Windows 回收站/XDG Trash)")
        self._editors["fileops.trash_dir"] = trash_row.text
        form.addRow(_label("fileops.trash_dir"), trash_row)
        learn_row = _path_row(page, self._baseline["learn.download_dir"],
                              "空 = 默认 data/learn/<课名>/; 课程设有"
                              "文件目录时优先落课程目录")
        self._editors["learn.download_dir"] = learn_row.text
        form.addRow(_label("learn.download_dir"), learn_row)
        self.tabs.addTab(page, "文件与目录")

    def _build_organize_page(self) -> None:
        """整理页: 未匹配归类 + 类别规则表(类别 -> 扩展名列表)."""
        page = QWidget(self.tabs)
        layout = QVBoxLayout(page)
        form = QFormLayout()
        fallback = QLineEdit(self._baseline["organize.fallback_category"], page)
        self._editors["organize.fallback_category"] = fallback.text
        form.addRow(_label("organize.fallback_category"), fallback)
        layout.addLayout(form)
        layout.addWidget(QLabel("整理类别规则(扩展名以空格或逗号分隔, "
                                "自动小写补点):", page))
        self.category_table = QTableWidget(page)
        self.category_table.setColumnCount(2)
        self.category_table.setHorizontalHeaderLabels(["类别", "扩展名"])
        self.category_table.horizontalHeader().setStretchLastSection(True)
        self.category_table.setColumnWidth(0, 140)
        self.category_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        for name, exts in self._baseline["organize.categories"].items():
            self._append_category_row(name, " ".join(exts))
        layout.addWidget(self.category_table)
        buttons = QWidget(page)
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)
        add_btn = QPushButton("添加类别", buttons)
        add_btn.clicked.connect(lambda: self._append_category_row("", ""))
        remove_btn = QPushButton("删除所选", buttons)
        remove_btn.clicked.connect(self._remove_selected_categories)
        row.addWidget(add_btn)
        row.addWidget(remove_btn)
        row.addStretch(1)
        layout.addWidget(buttons)
        self._editors["organize.categories"] = self._categories_value
        self.tabs.addTab(page, "整理")

    def _build_ai_page(self) -> None:
        """AI 页: 六个调优项(base_url/model/api_key 在 AI 页签配置)."""
        page = QWidget(self.tabs)
        form = QFormLayout(page)
        for key in ("ai.max_context_chars", "ai.per_file_chars",
                    "ai.max_pdf_pages", "ai.timeout_seconds",
                    "ai.keep_messages", "ai.context_tokens"):
            spin = QSpinBox(page)
            _apply_int_range(spin, key)
            spin.setValue(self._baseline[key])
            self._editors[key] = spin.value
            form.addRow(_label(key), spin)
        note = QLabel("服务地址与密钥在右栏 AI 页签配置, 不在此处.", page)
        note.setWordWrap(True)
        form.addRow(note)
        self.tabs.addTab(page, "AI")

    # ---- 整理类别表 ----

    def _append_category_row(self, name: str, exts: str) -> None:
        """追加一行类别规则."""
        row = self.category_table.rowCount()
        self.category_table.insertRow(row)
        self.category_table.setItem(row, 0, QTableWidgetItem(name))
        self.category_table.setItem(row, 1, QTableWidgetItem(exts))

    def _remove_selected_categories(self) -> None:
        """删除所选类别行(至少保留一行, 空行也允许删除)."""
        rows = sorted({index.row()
                       for index in self.category_table.selectedIndexes()},
                      reverse=True)
        for row in rows:
            self.category_table.removeRow(row)

    def _categories_value(self) -> dict:
        """类别表 -> {类别: 扩展名串}; 整行为空的行跳过.

        同名行在进入 dict 前就会塌缩, 重复检测须在此做(归一化层只见
        dict 已无法察觉); 抛 ValueError 由 _collect 统一成错误清单.
        """
        value = {}
        for row in range(self.category_table.rowCount()):
            name_item = self.category_table.item(row, 0)
            exts_item = self.category_table.item(row, 1)
            name = name_item.text().strip() if name_item else ""
            exts = exts_item.text().strip() if exts_item else ""
            if not name and not exts:
                continue  # 整行为空: 视为未使用的空白行
            if name in value:
                raise ValueError(f"类别重复: {name}")
            value[name] = exts
        return value

    # ---- 收集与保存 ----

    def _collect(self) -> tuple[dict, list]:
        """归一化收集全部字段, 返回 (差异, 错误清单)."""
        changes, errors = {}, []
        for key, collect in self._editors.items():
            try:
                value = normalize_field(key, collect())
            except ValueError as exc:
                errors.append(f"{_label(key)}: {exc}")
                continue
            if value != self._baseline[key]:
                changes[key] = value
        return changes, errors

    def changes(self) -> dict:
        """保存成功后的差异 {点号键: 归一化新值}; 未保存返回空 dict."""
        return dict(self._changes)

    def _accept(self) -> None:
        """校验通过(含周一约定确认)才关闭对话框."""
        changes, errors = self._collect()
        if errors:
            warn(self, "设置无效", "\n".join(errors))
            return
        hint = semester_monday_hint(changes.get("schedule.semester_start", ""))
        if hint and QMessageBox.question(
                self, "学期起点检查", hint
                ) != QMessageBox.StandardButton.Yes:
            return
        self._changes = changes
        self.accept()


def open_settings(window) -> None:
    """主窗口入口: 弹设置对话框, 差异经 controller 写用户层并热改.

    window 需提供 ctl/set_app_theme/set_app_font/schedule_tab/
    statusBar (主窗口鸭子类型; 独立成函数避免 main_window 超行数).
    """
    dialog = SettingsDialog(window.ctl.config, window)
    if not dialog.exec():
        return
    changes = dialog.changes()
    if not changes:
        window.statusBar().showMessage("设置无变化")
        return
    result = window.ctl.config_set(changes)
    if not result.ok:
        warn(window, "保存设置失败", result.message)
        return
    saved = result.detail.get("changes", {})
    if "app.theme" in saved:
        window.set_app_theme(saved["app.theme"])
    if "app.font_size" in saved:
        window.set_app_font(int(saved["app.font_size"]), quiet=True)
    if any(key.startswith("schedule.") for key in saved):
        window.schedule_tab.refresh()
    window.statusBar().showMessage(
        result.message + ", 已写入用户数据目录 config.yaml")


def _label(key: str) -> str:
    """注册表字段的表单标签."""
    return CONFIG_FIELDS[key]["label"]


def _apply_int_range(spin: QSpinBox, key: str) -> None:
    """按注册表给 QSpinBox 设置范围(int 型字段)."""
    spec = CONFIG_FIELDS[key]
    spin.setRange(spec.get("min", 0), spec.get("max", 10000000))


def _path_row(parent, initial: str, placeholder: str) -> QWidget:
    """路径字段: 输入框 + 浏览按钮; 返回容器, .text 取值回调挂在容器上.

    浏览只选目录(回收站/下载根目录均为目录语义).
    """
    wrap = QWidget(parent)
    row = QHBoxLayout(wrap)
    row.setContentsMargins(0, 0, 0, 0)
    edit = QLineEdit(initial, wrap)
    edit.setPlaceholderText(placeholder)
    browse = QPushButton("浏览...", wrap)

    def _pick():
        path = QFileDialog.getExistingDirectory(wrap, "选择目录", edit.text())
        if path:
            edit.setText(path)
    browse.clicked.connect(_pick)
    row.addWidget(edit)
    row.addWidget(browse)
    wrap.text = edit.text   # 取值回调(容器上暴露, 避免 python 属性告警)
    return wrap
