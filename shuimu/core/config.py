"""应用配置: config.yaml + 内置默认值.

加载顺序(低 -> 高): 内置默认值 <- 项目根 config.yaml <- 用户数据目录
config.yaml, 逐层合并, 高优先级只覆盖显式给出的键(部分文件不会遮蔽
低层的其余配置); 传入显式路径时只读该文件.
GUI/CLI 可改项经 CONFIG_FIELDS 注册表校验后写入用户层(见
update_user_config); 手工编辑 yaml 仍支持, 重启应用生效.
数据归 SQLite, 配置归文本文件.
"""

import copy
import os
from datetime import date

import yaml

from shuimu.core.paths import (
    default_courses_workspace,
    project_root,
    user_data_dir,
    user_themes_dir,
)
from shuimu.core.yamlio import atomic_write_yaml

# 界面字号基准与边界(px): 纯常量与夹取逻辑, GUI 主题自此取用
DEFAULT_FONT_PX = 13
MIN_FONT_PX = 9
MAX_FONT_PX = 20

DEFAULTS = {
    "app": {
        "title": "水木工作台 ShuimuBench",
        "window_size": [1200, 720],
        "splitter_sizes": [240, 520, 400],
        "font_size": DEFAULT_FONT_PX,  # 界面字号(px), 9-20; 运行时 Ctrl+=/- 可调
        "theme": "dark",               # 主题(dark/light/用户主题 id), 见 gui/theme.py
        "combo_max_visible": 5,        # 下拉弹列表最大可见项数(超出滚动)
    },
    "course": {
        "default_name": "未分组",
    },
    "workspace": {
        "root": "",  # 课程文件管理区根目录; 空 = data/courses(frozen 为用户数据目录)
    },
    "organize": {
        "fallback_category": "其他",
        "categories": {
            "文档": [".pdf", ".doc", ".docx", ".ppt", ".pptx",
                    ".txt", ".md", ".xls", ".xlsx", ".csv"],
            "图片": [".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg", ".webp"],
            "音视频": [".mp3", ".wav", ".mp4", ".mkv", ".mov", ".avi", ".flv"],
            "压缩包": [".zip", ".rar", ".7z", ".tar", ".gz"],
            "代码": [".py", ".c", ".cpp", ".h", ".java", ".js", ".ts",
                    ".html", ".css"],
        },
    },
    "schedule": {
        "semester_start": "",  # 学期第 1 周的周一(YYYY-MM-DD), 空为不启用周次显示
        "week_count": 0,       # 学期总周数(课程+考试), 0 为不限制
    },
    "fileops": {
        "trash_dir": "",  # 文件页删除的回收站目录; 空用系统回收站(见 core/trash.py)
    },
    "learn": {
        "download_dir": "",  # 学堂课件/附件下载根目录; 空用 data/learn(见 core/paths.py)
    },
    "ai": {
        # AI 工具调优项(只读); base_url/model/api_key 等用户级配置
        # 存 data/ai-config.json(0o600, 见 core/ai.py), 不放这里
        "max_context_chars": 60000,  # 上下文总字符预算
        "per_file_chars": 20000,     # 单文件提取字符上限
        "max_pdf_pages": 30,         # PDF 按页提取上限
        "timeout_seconds": 120,      # 请求超时秒数(含流式读)
        "keep_messages": 200,        # 对话历史保留条数(超出删最旧)
        "context_tokens": 0,         # 模型上下文窗口 tokens(GUI 用量显示); 0 不显示上限
    },
}


def load_config(path: str = None, include_user: bool = True) -> dict:
    """加载配置并逐层合并, 返回 dict.

    缺失的候选跳过, 损坏的候选跳过(已合并的更低层保留).
    include_user=False 时跳过用户层(得到"低层基线", 供写入侧判断
    某键是否已与默认/项目根同值而应移除用户覆盖).
    """
    cfg = copy.deepcopy(DEFAULTS)
    for candidate in reversed(list(_candidates(path, include_user))):
        if not os.path.isfile(candidate):
            continue
        try:
            with open(candidate, encoding="utf-8") as f:
                user = yaml.safe_load(f)
        except (OSError, yaml.YAMLError):
            continue  # 损坏文件跳过, 不影响其他层
        if isinstance(user, dict):
            _merge(cfg, user)
    return cfg


def organize_rules(cfg: dict) -> dict:
    """从完整配置提取整理规则(categories + fallback)."""
    org = cfg["organize"]
    return {"categories": org["categories"], "fallback": org["fallback_category"]}


def semester_start_date(cfg: dict):
    """提取并解析学期起点(建议填第 1 周的周一).

    空串/缺失返回 None(不启用周次过滤); 格式非法同样返回 None,
    静默回退不中断启动, 与 load_config 对损坏文件的容错一致.
    YAML 未加引号的日期会被解析成 date 对象, 一并接受.
    """
    raw = (cfg.get("schedule") or {}).get("semester_start", "")
    if isinstance(raw, date):
        return raw
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


def clamp_font_px(value) -> int:
    """字号夹取到 [MIN_FONT_PX, MAX_FONT_PX]; 非法值回退默认."""
    try:
        px = int(value)
    except (TypeError, ValueError):
        return DEFAULT_FONT_PX
    return max(MIN_FONT_PX, min(MAX_FONT_PX, px))


def font_size_value(cfg: dict) -> int:
    """提取界面字号并夹取到 [9, 20]; 缺省 13, 非法回退默认."""
    raw = (cfg.get("app") or {}).get("font_size", DEFAULT_FONT_PX)
    return clamp_font_px(raw)


def semester_week_count(cfg: dict) -> int:
    """提取学期总周数(课程+考试周).

    未配置/非法/非正数返回 0(不限制翻周范围).
    """
    raw = (cfg.get("schedule") or {}).get("week_count", 0)
    try:
        count = int(raw)
    except (TypeError, ValueError):
        return 0
    return count if count > 0 else 0


def trash_dir_value(cfg: dict) -> str:
    """提取回收站目录配置(原始串, 展开/解析由 core/trash.py 负责).

    空串/缺失/非字符串返回 ""(用系统回收站).
    """
    raw = (cfg.get("fileops") or {}).get("trash_dir", "")
    return raw if isinstance(raw, str) else ""


def workspace_root_value(cfg: dict) -> str:
    """课程文件管理区有效根目录: 配置值(去空白)或默认位置(paths 层分叉)."""
    raw = (cfg.get("workspace") or {}).get("root", "")
    root = raw.strip() if isinstance(raw, str) else ""
    return root or default_courses_workspace()


def theme_name_value(cfg: dict) -> str:
    """提取主题 id; 缺省/非字符串返回 "dark".

    主题解析(内置/用户主题文件是否存在)由 gui/theme.py 负责, 此处
    只做原始值提取, 保证 core 不依赖 gui.
    """
    raw = (cfg.get("app") or {}).get("theme", "dark")
    return raw if isinstance(raw, str) and raw.strip() else "dark"


# ---- GUI/CLI 可编辑字段注册表 --------------------------------------------
# 键为点号分层路径, type 决定校验/归一化(GUI 控件形态亦由此派生).
# 窗口标题/尺寸/splitter 等启动布局项与 course.default_name 不入表,
# 仍只能手工编辑 yaml.

CONFIG_FIELDS = {
    "app.theme": {"type": "theme", "label": "界面主题"},
    "app.font_size": {"type": "int", "label": "界面字号(px)",
                      "min": MIN_FONT_PX, "max": MAX_FONT_PX},
    "app.combo_max_visible": {"type": "int",
                              "label": "下拉列表最大可见项数",
                              "min": 3, "max": 20},
    "schedule.semester_start": {"type": "date",
                                "label": "学期第 1 周的周一"},
    "schedule.week_count": {"type": "int", "label": "学期总周数",
                            "min": 0, "max": 40},
    "organize.fallback_category": {"type": "str",
                                   "label": "未匹配扩展名的归类"},
    "organize.categories": {"type": "categories",
                            "label": "整理类别规则"},
    "fileops.trash_dir": {"type": "path", "label": "文件页回收站目录"},
    "workspace.root": {"type": "path", "label": "课程文件管理区"},
    "learn.download_dir": {"type": "path", "label": "学堂下载根目录"},
    "ai.max_context_chars": {"type": "int", "label": "上下文总字符预算",
                             "min": 1000, "max": 2000000},
    "ai.per_file_chars": {"type": "int", "label": "单文件提取字符上限",
                          "min": 1000, "max": 1000000},
    "ai.max_pdf_pages": {"type": "int", "label": "PDF 按页提取上限",
                         "min": 1, "max": 500},
    "ai.timeout_seconds": {"type": "int", "label": "请求超时秒数",
                           "min": 5, "max": 600},
    "ai.keep_messages": {"type": "int", "label": "对话历史保留条数",
                         "min": 10, "max": 10000},
    "ai.context_tokens": {"type": "int",
                          "label": "模型上下文窗口 tokens(0 不显示)",
                          "min": 0, "max": 10000000},
}

_USER_CONFIG_HEADER = """\
# 水木工作台用户层配置(设置对话框与 config-set 命令写入, 亦可手工编辑).
# 优先级: 本文件 > 项目根 config.yaml > 内置默认值; 仅覆盖显式列出的键,
# 与低层同值的键会在下次保存时自动移除, 保持本文件干净.
"""


def default_user_config_path() -> str:
    """用户层 config.yaml 路径(设置写入目标)."""
    return os.path.join(user_data_dir(), "config.yaml")


def get_field(cfg: dict, key: str):
    """按点号键取配置值; 任一层缺失返回 None."""
    node = cfg
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def set_field(cfg: dict, key: str, value) -> None:
    """按点号键写入配置 dict(缺层逐级补建, 原地变异)."""
    parts = key.split(".")
    node = cfg
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def normalize_field(key: str, value):
    """按注册表类型校验并归一化字段值; 非法抛 ValueError(中文消息).

    各类型归一化结果: int -> int(范围校验); str/path -> 去首尾空白
    (path 允许空串); date -> ""(未启用) 或 YYYY-MM-DD 字符串; theme ->
    已知主题 id; categories -> {类别: [小写带点扩展名]}.
    """
    spec = CONFIG_FIELDS.get(key)
    if spec is None:
        raise ValueError(f"不可配置项: {key}")
    ftype = spec["type"]
    if ftype == "int":
        return _normalize_int(spec, value)
    if ftype in ("str", "path"):
        return _normalize_text(ftype, value)
    if ftype == "date":
        return _normalize_date(value)
    if ftype == "theme":
        return _normalize_theme(value)
    return _normalize_categories(value)


def _normalize_int(spec: dict, value) -> int:
    """整数解析与范围校验."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError("须为整数") from None
    low, high = spec.get("min"), spec.get("max")
    if low is not None and number < low or high is not None \
            and number > high:
        raise ValueError(f"须在 {low}-{high} 之间")
    return number


def _normalize_text(ftype: str, value) -> str:
    """文本去首尾空白; str 型不允许为空."""
    if not isinstance(value, str):
        raise ValueError("须为文本")
    text = value.strip()
    if ftype == "str" and not text:
        raise ValueError("不能为空")
    return text


def _normalize_date(value) -> str:
    """日期统一为 ISO 字符串; 空值视为未启用."""
    if value in ("", None):
        return ""
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise ValueError("须为 YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise ValueError("须为 YYYY-MM-DD") from None


def _normalize_theme(value) -> str:
    """主题 id 存在性校验(内置 + 用户主题文件)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("不能为空")
    name = value.strip()
    if name not in _known_theme_ids():
        raise ValueError(f"未知主题: {name}")
    return name


def _normalize_categories(value) -> dict:
    """类别表归一化: 扩展名串或列表 -> 小写带点去重列表."""
    if not isinstance(value, dict) or not value:
        raise ValueError("至少保留一个类别")
    normalized = {}
    for name, exts in value.items():
        name = str(name).strip()
        if not name:
            raise ValueError("类别名不能为空")
        if name in normalized:
            raise ValueError(f"类别重复: {name}")
        if isinstance(exts, str):
            exts = exts.replace(",", " ").replace("，", " ").split()
        cleaned = []
        for ext in exts or []:
            ext = str(ext).strip().lower()
            if not ext:
                continue
            if not ext.startswith("."):
                ext = "." + ext
            if ext not in cleaned:
                cleaned.append(ext)
        if not cleaned:
            raise ValueError(f"类别 {name} 须至少一个扩展名")
        normalized[name] = cleaned
    return normalized


def _known_theme_ids() -> set:
    """合法主题 id: 内置两种 + 用户数据目录 themes/*.yaml 文件名 stem."""
    ids = {"dark", "light"}
    themes_dir = user_themes_dir()
    try:
        for name in os.listdir(themes_dir):
            if name.endswith(".yaml"):
                ids.add(name[:-5])
    except OSError:
        pass  # 目录不存在/不可读: 只剩内置主题
    return ids


def update_user_config(changes: dict, base_cfg: dict, path: str) -> dict:
    """把改动合并进用户层 config.yaml 并原子写回.

    changes 为 {点号键: 已归一化新值}; base_cfg 为不含用户层的合并
    结果(load_config(include_user=False)), 与其同值的键从用户层移除
    覆盖而非写入. 返回 {键: "set"|"removed"}; 无实际文件变化时不写盘
    返回 {}. 用户层文件损坏时抛 ValueError(不覆盖不修复, 由用户处置).
    """
    doc = _read_user_doc(path)
    applied = {}
    dirty = False
    for key, value in changes.items():
        if key not in CONFIG_FIELDS:
            raise ValueError(f"不可配置项: {key}")
        action = _apply_change(doc, key, value, base_cfg)
        if action:
            applied[key] = action
            dirty = True
    if dirty:
        atomic_write_yaml(path, doc, _USER_CONFIG_HEADER)
    return applied


def _apply_change(doc: dict, key: str, value, base_cfg: dict):
    """单键落盘决策: 同低层值移除覆盖, 异于文档现值写入.

    返回 "set"/"removed" 表示文档有变, None 表示无需动.
    """
    parts = key.split(".")
    if value == normalize_field(key, get_field(base_cfg, key)):
        return "removed" if _nested_remove(doc, parts) else None
    if _nested_get(doc, parts) == value:
        return None
    _nested_set(doc, parts, value)
    return "set"


def _read_user_doc(path: str) -> dict:
    """读用户层配置文档; 缺失返回 {}, 损坏抛 ValueError."""
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            doc = yaml.safe_load(f)
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"用户配置文件无法读取, 请检查: {path}") from exc
    if doc is None:
        return {}
    if not isinstance(doc, dict):
        raise ValueError(f"用户配置文件格式异常(顶层不是映射): {path}")
    return doc


def _nested_get(doc: dict, parts: list):
    """按层路径取值; 任一层缺失返回 None."""
    node = doc
    for part in parts:
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _nested_set(doc: dict, parts: list, value) -> None:
    """按层路径写入(缺层逐级补建)."""
    node = doc
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def _nested_remove(doc: dict, parts: list) -> bool:
    """按层路径删除键并清理空父层; 键不存在返回 False."""
    node = doc
    ancestors = []
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            return False
        ancestors.append((node, part))
        node = node[part]
    if parts[-1] not in node:
        return False
    del node[parts[-1]]
    for parent, part in reversed(ancestors):
        if parent[part]:
            break
        del parent[part]  # 层已空, 一并清理
    return True


def _candidates(path, include_user: bool = True):
    """配置文件候选位置, 按优先级排列."""
    if path is not None:
        yield path
        return
    if include_user:
        yield os.path.join(user_data_dir(), "config.yaml")
    yield os.path.join(project_root(), "config.yaml")


def _merge(base: dict, override: dict) -> None:
    """递归合并 override 进 base."""
    for key, value in override.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            _merge(base[key], value)
        else:
            base[key] = value
