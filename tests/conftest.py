"""pytest 配置: 无头环境运行 Qt."""

import os

import pytest

from shuimu.core import ai as ai_module
from shuimu.core import config as config_module

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def courses_workspace_isolated(tmp_path, monkeypatch):
    """课程文件管理区默认根目录隔离到 tmp (2026-11-23).

    add_course 会在管理区自动建课程目录, 未隔离时会写进真实项目
    data/courses/ 污染工作区与 CI. 显式配置 workspace.root 的测试
    不经此锚点, 不受影响.
    """
    monkeypatch.setattr("shuimu.core.config.default_courses_workspace",
                        lambda: str(tmp_path / "courses-ws"))


@pytest.fixture(autouse=True)
def user_config_layer_isolated(monkeypatch):
    """测试不读开发者真实用户层 config.yaml (2026-11-23).

    load_config 的最高优先级层是本机用户目录(~/.local/share/shuimu/
    config.yaml), 实机验收保存过的设置(如字号 20)会泄漏进测试断言;
    统一剥掉该层, 测试只面对 内置默认 + 项目根 的确定性基线.
    显式 monkeypatch load_config 的测试后设置, 覆盖此包装.
    """
    def _without_user_layer(*args, **kwargs):
        """同参调用但强制跳过用户层."""
        kwargs["include_user"] = False
        return config_module.load_config(*args, **kwargs)

    monkeypatch.setattr("shuimu.core.controller.load_config",
                        _without_user_layer)
    monkeypatch.setattr("shuimu.core.storage.load_config",
                        _without_user_layer)


@pytest.fixture(autouse=True)
def ai_thinking_memo_cleared():
    """每例清空 thinking 拒收主机记忆 (2026-12-02).

    ai.py 的进程级 _THINKING_REJECTED_HOSTS 会让后续请求不再携带
    thinking disabled, 拒收回落类用例若不清空会泄漏到同进程其他用例
    的请求体断言.
    """
    ai_module._THINKING_REJECTED_HOSTS.clear()
