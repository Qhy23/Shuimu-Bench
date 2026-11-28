"""controller 构造共用 helper: campus/cloud 动作测试的隔离 fixture 用."""

from shuimu.core.controller import Controller
from shuimu.core.storage import Storage


def make_isolated_controller(tmp_path, transport, **extra) -> tuple:
    """全路径隔离的 Controller (campus/cloud fixture 共用).

    返回 (controller, storage); extra 透传构造参数 (如 catalog_path).
    """
    storage = Storage(str(tmp_path / "ctl.db"))
    controller = Controller(
        storage, schedule_path=str(tmp_path / "s.yaml"),
        links_path=str(tmp_path / "links.yaml"),
        plugins_state_path=str(tmp_path / "plugins.yaml"),
        external_plugins_dir=str(tmp_path / "ext-plugins"),
        campus_session_path=str(tmp_path / "campus-session.json"),
        campus_transport_factory=lambda: transport,
        **extra)
    return controller, storage
