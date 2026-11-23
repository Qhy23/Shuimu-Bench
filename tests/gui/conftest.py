"""GUI 测试共用 fixture."""

import pytest

# 隔离目标: (monkeypatch 锚点, tmp 下的文件/目录名)
_ISOLATED_PATHS = (
    ("shuimu.core.pluginman.default_plugins_state_path", "plugins.yaml"),
    ("shuimu.core.pluginman.external_plugins_dir", "ext-plugins"),
    ("shuimu.core.controller.default_campus_session_path",
     "campus-session.json"),
    ("shuimu.core.controller.default_campus_fingerprint_path",
     "campus-fingerprint"),
    ("shuimu.core.controller.default_ai_config_path", "ai-config.json"),
    ("shuimu.core.controller.default_user_config_path",
     "user-config.yaml"),
)


@pytest.fixture(autouse=True)
def plugins_isolated(tmp_path, monkeypatch):
    """插件状态/外部目录/校园会话/用户层配置路径隔离到 tmp.

    GUI 测试普遍构造 MainWindow -> 触发插件发现与校园页签读会话,
    autouse 保证不碰真实用户目录与项目 data/ 下文件
    (内置插件目录仍用真实仓库插件).
    """
    for anchor, name in _ISOLATED_PATHS:
        monkeypatch.setattr(
            anchor, lambda n=name: str(tmp_path / n))
