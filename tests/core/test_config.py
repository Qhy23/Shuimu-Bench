"""config.py 单元测试: 配置加载, 合并与回退."""

import os
from copy import deepcopy
from datetime import date

import pytest
import yaml

from shuimu.core.config import (
    DEFAULTS,
    DEFAULT_FONT_PX,
    clamp_font_px,
    font_size_value,
    load_config,
    normalize_field,
    organize_rules,
    semester_start_date,
    semester_week_count,
    trash_dir_value,
    update_user_config,
)


class TestLoadConfig:
    """加载与回退."""

    def test_defaults_when_no_file(self, tmp_path):
        """指定路径不存在时返回内置默认值."""
        cfg = load_config(str(tmp_path / "nope.yaml"))
        assert cfg == DEFAULTS

    def test_user_file_overrides_partial(self, tmp_path):
        """用户文件只覆盖显式给出的键, 其余保留默认."""
        f = tmp_path / "config.yaml"
        f.write_text('app:\n  title: "自定义标题"\n', encoding="utf-8")
        cfg = load_config(str(f))
        assert cfg["app"]["title"] == "自定义标题"
        assert cfg["app"]["window_size"] == DEFAULTS["app"]["window_size"]
        assert cfg["course"]["default_name"] == "未分组"

    def test_nested_merge_organize(self, tmp_path):
        """organize.categories 深合并, 可加新类别."""
        f = tmp_path / "config.yaml"
        f.write_text(
            "organize:\n  categories:\n    截图: [\".png\"]\n", encoding="utf-8")
        cfg = load_config(str(f))
        assert ".png" in cfg["organize"]["categories"]["截图"]
        assert "文档" in cfg["organize"]["categories"]  # 原有类别保留

    def test_broken_file_falls_back(self, tmp_path):
        """损坏的 yaml 不炸, 回退默认值."""
        f = tmp_path / "config.yaml"
        f.write_text("{{{not yaml", encoding="utf-8")
        assert load_config(str(f)) == DEFAULTS

    def test_non_dict_root_ignored(self, tmp_path):
        """根节点不是字典时忽略该文件."""
        f = tmp_path / "config.yaml"
        f.write_text("- just\n- a\n- list\n", encoding="utf-8")
        assert load_config(str(f)) == DEFAULTS

    def test_layered_user_overrides_project(self, tmp_path, monkeypatch):
        """用户级部分配置只覆盖显式键, 不遮蔽项目根的其余配置."""
        project = tmp_path / "project"
        project.mkdir()
        user = tmp_path / "user"
        user.mkdir()
        (project / "config.yaml").write_text(
            'app:\n  title: "项目标题"\nschedule:\n  semester_start: "2026-09-14"\n',
            encoding="utf-8")
        (user / "config.yaml").write_text(
            'app:\n  title: "用户标题"\n', encoding="utf-8")
        monkeypatch.setattr("shuimu.core.config.project_root", lambda: str(project))
        monkeypatch.setattr("shuimu.core.config.user_data_dir", lambda: str(user))
        cfg = load_config()
        assert cfg["app"]["title"] == "用户标题"          # 用户层覆盖
        assert cfg["schedule"]["semester_start"] == "2026-09-14"  # 项目层保留
        assert cfg["course"]["default_name"] == "未分组"    # 默认层兜底

    def test_layered_broken_user_skipped(self, tmp_path, monkeypatch):
        """用户级文件损坏时跳过, 项目层仍生效."""
        project = tmp_path / "project"
        project.mkdir()
        user = tmp_path / "user"
        user.mkdir()
        (project / "config.yaml").write_text(
            'schedule:\n  semester_start: "2026-09-14"\n', encoding="utf-8")
        (user / "config.yaml").write_text("{{{not yaml", encoding="utf-8")
        monkeypatch.setattr("shuimu.core.config.project_root", lambda: str(project))
        monkeypatch.setattr("shuimu.core.config.user_data_dir", lambda: str(user))
        cfg = load_config()
        assert cfg["schedule"]["semester_start"] == "2026-09-14"


class TestOrganizeRules:
    """整理规则提取."""

    def test_shape(self):
        """返回 categories 与 fallback 两个键."""
        rules = organize_rules(DEFAULTS)
        assert "文档" in rules["categories"]
        assert rules["fallback"] == "其他"


class TestSemesterStartDate:
    """学期起点解析."""

    def test_empty_and_missing(self):
        """空串与缺失返回 None."""
        assert semester_start_date(DEFAULTS) is None
        assert semester_start_date({}) is None
        assert semester_start_date({"schedule": None}) is None

    def test_valid_string(self):
        """合法 YYYY-MM-DD 字符串."""
        cfg = {"schedule": {"semester_start": "2026-09-14"}}
        assert semester_start_date(cfg) == date(2026, 9, 14)

    def test_invalid_format_falls_back(self):
        """非法格式静默回退 None."""
        cfg = {"schedule": {"semester_start": "2026/09/14"}}
        assert semester_start_date(cfg) is None

    def test_yaml_date_object(self):
        """YAML 未加引号日期解析成的 date 对象一并接受."""
        cfg = {"schedule": {"semester_start": date(2026, 9, 14)}}
        assert semester_start_date(cfg) == date(2026, 9, 14)


class TestSemesterWeekCount:
    """学期总周数解析."""

    def test_default_zero(self):
        """未配置返回 0(不限制)."""
        assert semester_week_count(DEFAULTS) == 0
        assert semester_week_count({}) == 0

    def test_valid(self):
        """整数与数字字符串都接受."""
        assert semester_week_count({"schedule": {"week_count": 18}}) == 18
        assert semester_week_count({"schedule": {"week_count": "18"}}) == 18

    def test_invalid_falls_back_zero(self):
        """非法/非正数返回 0."""
        assert semester_week_count({"schedule": {"week_count": "abc"}}) == 0
        assert semester_week_count({"schedule": {"week_count": -3}}) == 0
        assert semester_week_count({"schedule": None}) == 0


class TestClampFontPx:
    """字号夹取."""

    def test_clamp_font_px(self):
        """边界夹取与非法回退."""
        assert clamp_font_px(8) == 9
        assert clamp_font_px(21) == 20
        assert clamp_font_px(13) == 13
        assert clamp_font_px("abc") == 13
        assert clamp_font_px(None) == 13

    def test_default_font_matches_defaults(self):
        """DEFAULT_FONT_PX 与 DEFAULTS 内置字号一致."""
        assert DEFAULT_FONT_PX == DEFAULTS["app"]["font_size"]


class TestFontSizeValue:
    """界面字号提取."""

    def test_default(self):
        """缺省 13."""
        assert font_size_value(DEFAULTS) == 13
        assert font_size_value({}) == 13

    def test_clamped(self):
        """越界夹取到 [9, 20]."""
        assert font_size_value({"app": {"font_size": 4}}) == 9
        assert font_size_value({"app": {"font_size": 99}}) == 20

    def test_invalid_falls_back(self):
        """非法回退默认."""
        assert font_size_value({"app": {"font_size": "big"}}) == 13
        assert font_size_value({"app": None}) == 13


class TestTrashDirValue:
    """回收站目录配置提取."""

    def test_default_empty(self):
        """默认/缺失/空串返回 ""."""
        assert trash_dir_value(DEFAULTS) == ""
        assert trash_dir_value({}) == ""
        assert trash_dir_value({"fileops": None}) == ""

    def test_configured(self):
        """配置值原样返回(展开由 trash 层负责)."""
        assert trash_dir_value({"fileops": {"trash_dir": "data/trash"}}) == "data/trash"

    def test_non_string_falls_back(self):
        """非字符串回退 ""."""
        assert trash_dir_value({"fileops": {"trash_dir": 42}}) == ""


class TestNormalizeField:
    """可编辑字段注册表的归一化与校验."""

    def test_int_range(self):
        """int 类型转整数并做范围校验."""
        assert normalize_field("app.font_size", "15") == 15
        assert normalize_field("schedule.week_count", 0) == 0
        with pytest.raises(ValueError):
            normalize_field("app.font_size", 99)
        with pytest.raises(ValueError):
            normalize_field("schedule.week_count", "abc")

    def test_date_variants(self):
        """date 接受空串/date 对象/ISO 字符串, 非法格式拒绝."""
        assert normalize_field("schedule.semester_start", "") == ""
        assert normalize_field("schedule.semester_start", None) == ""
        assert normalize_field(
            "schedule.semester_start", date(2026, 9, 14)) == "2026-09-14"
        assert normalize_field(
            "schedule.semester_start", " 2026-09-14 ") == "2026-09-14"
        with pytest.raises(ValueError):
            normalize_field("schedule.semester_start", "2026/09/14")

    def test_theme_validation(self, tmp_path, monkeypatch):
        """theme 接受内置与用户主题 id, 未知 id 拒绝."""
        monkeypatch.setattr("shuimu.core.config.user_themes_dir",
                            lambda: str(tmp_path))
        (tmp_path / "forest.yaml").write_text("x: 1", encoding="utf-8")
        assert normalize_field("app.theme", "dark") == "dark"
        assert normalize_field("app.theme", " forest ") == "forest"
        with pytest.raises(ValueError):
            normalize_field("app.theme", "nope")

    def test_str_and_path(self):
        """str 去空白且不可为空; path 去首尾空白允许空串."""
        assert normalize_field("organize.fallback_category", " 其他 ") == "其他"
        with pytest.raises(ValueError):
            normalize_field("organize.fallback_category", "  ")
        assert normalize_field("fileops.trash_dir", " data/trash ") == "data/trash"
        assert normalize_field("fileops.trash_dir", "") == ""

    def test_categories_normalization(self):
        """categories 补点小写去重, 支持逗号/空格分隔的字符串."""
        value = normalize_field(
            "organize.categories",
            {"文档": ".PDF, .Doc .pdf", "数据": [".CSV", "csv", " .TXT"]})
        assert value == {"文档": [".pdf", ".doc"], "数据": [".csv", ".txt"]}
        with pytest.raises(ValueError):
            normalize_field("organize.categories", {})
        with pytest.raises(ValueError):
            normalize_field("organize.categories", {"": [".pdf"]})
        with pytest.raises(ValueError):
            normalize_field("organize.categories", {"文档": []})
        with pytest.raises(ValueError):
            normalize_field("organize.categories",
                            {"文档": [".pdf"], "文档 ": [".doc"]})

    def test_unknown_key_rejected(self):
        """注册表外的键拒绝."""
        with pytest.raises(ValueError):
            normalize_field("app.title", "x")


class TestUpdateUserConfig:
    """用户层配置写入."""

    def test_creates_file_with_header(self, tmp_path):
        """无既有文件时创建并写入头部说明."""
        path = str(tmp_path / "user.yaml")
        base = deepcopy(DEFAULTS)
        applied = update_user_config(
            {"schedule.week_count": 18}, base, path)
        assert applied == {"schedule.week_count": "set"}
        with open(path, encoding="utf-8") as f:
            text = f.read()
        assert "用户层配置" in text
        body = "\n".join(line for line in text.splitlines()
                         if not line.startswith("#"))
        assert yaml.safe_load(body)["schedule"]["week_count"] == 18

    def test_merges_into_existing(self, tmp_path):
        """既有用户层文件按键合并, 不丢其他键."""
        path = tmp_path / "user.yaml"
        path.write_text(
            'app:\n  theme: light\n  font_size: 14\n', encoding="utf-8")
        update_user_config(
            {"fileops.trash_dir": "/tmp/trash"}, deepcopy(DEFAULTS), str(path))
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert doc["app"] == {"theme": "light", "font_size": 14}
        assert doc["fileops"]["trash_dir"] == "/tmp/trash"

    def test_removes_override_when_equals_base(self, tmp_path):
        """与低层同值时移除覆盖并清理空层."""
        path = tmp_path / "user.yaml"
        path.write_text(
            "schedule:\n  week_count: 18\n  semester_start: \"\"\n",
            encoding="utf-8")
        base = deepcopy(DEFAULTS)
        base["schedule"]["week_count"] = 23
        applied = update_user_config(
            {"schedule.week_count": 23, "schedule.semester_start": ""},
            base, str(path))
        assert applied == {"schedule.week_count": "removed",
                           "schedule.semester_start": "removed"}
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert doc == {}  # schedule 层清空后一并清理

    def test_no_change_skips_write(self, tmp_path):
        """值与基线相同且无既有覆盖时不写盘."""
        path = str(tmp_path / "user.yaml")
        applied = update_user_config(
            {"schedule.week_count": DEFAULTS["schedule"]["week_count"]},
            deepcopy(DEFAULTS), path)
        assert not applied
        assert not os.path.exists(path)

    def test_corrupt_file_refused(self, tmp_path):
        """用户层文件损坏时拒绝写入(不覆盖不修复)."""
        path = tmp_path / "user.yaml"
        path.write_text("{{{broken", encoding="utf-8")
        with pytest.raises(ValueError):
            update_user_config(
                {"schedule.week_count": 18}, deepcopy(DEFAULTS), str(path))
        assert "{{{broken" in path.read_text(encoding="utf-8")

    def test_unknown_key_rejected(self, tmp_path):
        """注册表外的键拒绝且不写盘."""
        with pytest.raises(ValueError):
            update_user_config(
                {"app.title": "x"}, deepcopy(DEFAULTS),
                str(tmp_path / "user.yaml"))

    def test_semester_date_object_matches_base(self, tmp_path):
        """基线里 YAML 日期对象与 ISO 字符串归一化后可判等(移除覆盖)."""
        path = tmp_path / "user.yaml"
        path.write_text(
            'schedule:\n  semester_start: "2026-09-15"\n', encoding="utf-8")
        base = deepcopy(DEFAULTS)
        base["schedule"]["semester_start"] = date(2026, 9, 15)
        applied = update_user_config(
            {"schedule.semester_start": "2026-09-15"}, base, str(path))
        assert applied == {"schedule.semester_start": "removed"}
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert doc == {}


class TestLayeredLoading:
    """逐层加载的 include_user 开关."""

    def test_include_user_false_skips_user_layer(
            self, tmp_path, monkeypatch):
        """include_user=False 跳过用户层, 用于写入侧的低层基线."""
        user_dir = tmp_path / "user"
        proj_dir = tmp_path / "proj"
        user_dir.mkdir()
        proj_dir.mkdir()
        (user_dir / "config.yaml").write_text(
            'app:\n  font_size: 18\n', encoding="utf-8")
        (proj_dir / "config.yaml").write_text(
            'app:\n  font_size: 15\nschedule:\n  week_count: 23\n',
            encoding="utf-8")
        monkeypatch.setattr("shuimu.core.config.user_data_dir",
                            lambda: str(user_dir))
        monkeypatch.setattr("shuimu.core.config.project_root",
                            lambda: str(proj_dir))
        assert load_config()["app"]["font_size"] == 18
        base = load_config(include_user=False)
        assert base["app"]["font_size"] == 15
        assert base["schedule"]["week_count"] == 23
