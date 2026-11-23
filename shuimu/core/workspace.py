"""课程文件管理区: 目录命名与课程目录布局 (2026-11-23 todo#3).

管理区根目录(config workspace.root, 空用 paths.default_courses_workspace)
下每个课程一个直接子目录, 目录名由课程名清洗而来; 课程建立时自动建出,
作为该课程"真实文件目录"的默认选项. 用户可改选任意现有目录, 记录在
courses.real_dir, 下载该课程文件时作为默认落盘地址(见 learn_actions).
纯逻辑不依赖 Qt, GUI/CLI 共用.
"""

import os
import re

# Windows 不可用字符 + 路径分隔符 + 控制符(交付双平台, 统一按严的来)
_ILLEGAL = '\\/:*?"<>|'
_FALLBACK_NAME = "课程"
_INVALID_SUFFIX = ". "


def sanitize_course_dir_name(name: str) -> str:
    """课程名 -> 可作目录名的串.

    去非法字符与控制符, 空白折叠为单个空格, 去首尾空白与点(Windows
    目录名不允许结尾点/空格, 也不允许点开头隐藏目录); 结果为空回退
    通用名. 名字仅供展示对齐, 不承诺可逆还原课程名.
    """
    text = "".join(
        ch if ch.isprintable() and ch not in _ILLEGAL else " "
        for ch in str(name or ""))
    text = re.sub(r"\s+", " ", text).strip().strip(_INVALID_SUFFIX)
    return text or _FALLBACK_NAME


def course_workspace_dir(root: str, course_name: str) -> str:
    """课程在管理区内的目录路径(不建盘)."""
    return os.path.join(root, sanitize_course_dir_name(course_name))


def ensure_course_workspace_dir(root: str, course_name: str) -> str:
    """建出课程在管理区内的目录(含缺失的上级), 返回路径.

    OSError 由调用方决定降级方式(controller 捕获后以空 real_dir 继续).
    """
    path = course_workspace_dir(root, course_name)
    os.makedirs(path, exist_ok=True)
    return path
