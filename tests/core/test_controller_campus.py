"""controller 校园动作测试: 登录/状态/登出(假 transport, 零真实账号)."""

import json

import pytest

from shuimu.core.campus import (
    CHECK_URL,
    GRJBXX_URL,
    ROAM_FORM_URL,
    XSRF_URL,
)
from shuimu.core.campus_catalog import (
    load_catalog,
    recent_semesters,
)
from shuimu.core.campus_net import MemoryTransport, TransportError
from tests.core.test_campus import (
    CALLBACK_URL,
    LOGIN_PAGE,
    WEBVPN_LOGIN_URL,
    add_login_prelude,
    add_roam_info_tail,
    success_page,
)
from tests.core.controllers import make_isolated_controller
from tests.core.test_campus_catalog import (
    PAGE1_URL,
    PAGE2_URL,
    ROWS_PAGE1,
    ROWS_PAGE2,
    catalog_html,
    page_url,
)

USERNAME = "20231234567"

PASSWORD = "pw-secret"


@pytest.fixture()
def ctl_campus(tmp_path, monkeypatch):
    """校园路径与传输层全隔离的 controller: 返回 (controller, transport).

    campus 插件在隔离状态文件中预先启用(network 授权).
    """
    monkeypatch.setattr("shuimu.core.controller.template_links_path",
                        lambda: str(tmp_path / "no-such-links-template.yaml"))
    monkeypatch.setattr(
        "shuimu.core.controller.default_campus_fingerprint_path",
        lambda: str(tmp_path / "campus-fingerprint"))
    transport = MemoryTransport()
    controller, storage = make_isolated_controller(
        tmp_path, transport,
        catalog_path=str(tmp_path / "course-catalog.yaml"))
    controller.plugins.set_enabled("campus", True)
    yield controller, transport
    storage.close()


class TestCampusActions:
    """校园登录/状态/登出动作."""

    def _login_routes(self, transport):
        """凭据直登成功路由."""
        add_login_prelude(transport)
        transport.add("POST", CHECK_URL, text=success_page(CALLBACK_URL))
        transport.add("GET", CALLBACK_URL, text="webvpn ok")
        transport.add("GET", ROAM_FORM_URL, text=LOGIN_PAGE)
        transport.add("POST", CHECK_URL, text=success_page(
            "https://info.tsinghua.edu.cn/f/info/gxfw_fg/common/index"))
        add_roam_info_tail(transport)

    def test_login_success_logs_without_password(self, ctl_campus):
        """成功登录留痕; 留痕全文不含密码."""
        ctl, transport = ctl_campus
        self._login_routes(transport)
        result = ctl.campus_login("20231234567", "pw-secret")
        assert result.ok and "张三" in result.message
        row = ctl.storage.list_operations(1)[0]
        assert row["action"] == "campus_login"
        assert row["status"] == "ok"
        assert "pw-secret" not in f"{row['params']}{row['detail']}"
        assert json.loads(row["detail"])["name"] == "张三"

    def test_login_blocked_when_plugin_disabled(self, tmp_path, monkeypatch):
        """插件未启用: 拒绝且零请求零留痕."""
        monkeypatch.setattr("shuimu.core.controller.template_links_path",
                            lambda: str(tmp_path / "no-such-links-template.yaml"))
        monkeypatch.setattr(
            "shuimu.core.controller.default_campus_fingerprint_path",
            lambda: str(tmp_path / "campus-fingerprint"))
        transport = MemoryTransport()
        controller, storage = make_isolated_controller(tmp_path, transport)
        result = controller.campus_login("20231234567", "pw")
        assert not result.ok and "未启用" in result.message
        assert not transport.requests
        assert not storage.list_operations(200)
        storage.close()

    def test_login_bad_credentials_logs_failed(self, ctl_campus):
        """密码错误: 留痕 failed 带服务端文案."""
        ctl, transport = ctl_campus
        add_login_prelude(transport)
        transport.add("POST", CHECK_URL,
                      text='<span id="msg_note">用户名或密码错误</span>')
        result = ctl.campus_login("20231234567", "wrong")
        assert not result.ok
        row = ctl.storage.list_operations(1)[0]
        assert row["status"] == "failed"
        assert json.loads(row["detail"])["state"] == "bad_credentials"

    def test_status_cached_then_checked(self, ctl_campus):
        """无 check 零请求; check 联网校验刷新本人信息."""
        ctl, transport = ctl_campus
        self._login_routes(transport)
        ctl.campus_login("20231234567", "pw")
        transport.requests.clear()
        result = ctl.campus_status()
        assert result.ok and result.detail["state"] == "cached"
        assert not transport.requests
        result = ctl.campus_status(check=True)
        assert result.ok and result.detail["state"] == "valid"
        assert any("grjbxx" in r[1] for r in transport.requests)

    def test_status_expired(self, ctl_campus):
        """会话失效: 提示重新登录."""
        ctl, transport = ctl_campus
        self._login_routes(transport)
        ctl.campus_login("20231234567", "pw")
        transport.requests.clear()
        transport.add("GET", XSRF_URL, text="XSRF-TOKEN=tok;")
        transport.add("GET", GRJBXX_URL + "?_csrf=tok", status=302,
                      location=WEBVPN_LOGIN_URL)
        transport.add("GET", WEBVPN_LOGIN_URL, text="login")
        result = ctl.campus_status(check=True)
        assert not result.ok and result.detail["state"] == "expired"

    def test_status_network_error_keeps_session(self, ctl_campus):
        """网络异常: 会话保留, 只提示暂时无法校验."""
        ctl, transport = ctl_campus
        self._login_routes(transport)
        ctl.campus_login("20231234567", "pw")

        def broken_factory():
            class _Broken:
                def fetch(self, *_args, **_kwargs):
                    """恒网络故障."""
                    raise TransportError("dns fail")

            return _Broken()

        original = ctl._campus_transport_factory  # pylint: disable=protected-access
        ctl._campus_transport_factory = broken_factory  # pylint: disable=protected-access
        try:
            result = ctl.campus_status(check=True)
        finally:
            ctl._campus_transport_factory = original  # pylint: disable=protected-access
        assert not result.ok
        assert result.detail["state"] == "network_error"
        assert ctl._campus_store().load() is not None  # pylint: disable=protected-access

    def test_status_campus_error_keeps_session(self, ctl_campus):
        """协议层异常(XSRF 无令牌): 网络错误语义, 会话保留不冒泡."""
        ctl, transport = ctl_campus
        self._login_routes(transport)
        ctl.campus_login("20231234567", "pw")
        transport.requests.clear()
        transport.add("GET", XSRF_URL, status=200,
                      text="<html>no token here</html>")
        result = ctl.campus_status(check=True)
        assert not result.ok
        assert result.detail["state"] == "network_error"
        assert "校园服务异常" in result.message
        assert "XSRF" in result.message
        assert ctl._campus_store().load() is not None  # pylint: disable=protected-access

    def test_status_not_logged_in(self, ctl_campus):
        """无会话: 未登录."""
        ctl, _transport = ctl_campus
        result = ctl.campus_status()
        assert not result.ok and "未登录" in result.message

    def test_logout_roundtrip(self, ctl_campus):
        """登出清会话留痕; 再次登出提示本无会话."""
        ctl, transport = ctl_campus
        self._login_routes(transport)
        ctl.campus_login("20231234567", "pw")
        result = ctl.campus_logout()
        assert result.ok and "已登出" in result.message
        assert ctl._campus_store().load() is None  # pylint: disable=protected-access
        actions = [r["action"] for r in ctl.storage.list_operations(200)]
        assert "campus_logout" in actions
        again = ctl.campus_logout()
        assert again.ok and "本无会话" in again.message


class TestCampusCatalogActions:
    """课程名录刷新/状态动作 (2026-11-28)."""

    def _login_session(self, ctl):
        """写入一个已登录形态的会话文件."""
        ctl._campus_store().save(
            {"username": USERNAME, "cookies": {}})

    def _catalog_routes(self, transport):
        """两页开课目录路由 (复用 campus_catalog 测试构造器)."""
        transport.add("GET", PAGE1_URL,
                      content=catalog_html(ROWS_PAGE1).encode("gbk"))
        transport.add("GET", PAGE2_URL,
                      content=catalog_html(ROWS_PAGE2, page=2).encode("gbk"))

    def test_refresh_writes_catalog_and_traces(self, ctl_campus):
        """刷新: 缓存落盘 + catalog_import 留痕 + 会话回写."""
        controller, transport = ctl_campus
        self._login_session(controller)
        self._catalog_routes(transport)
        pages = []
        result = controller.campus_catalog_refresh(
            semesters=["2026-2027-1"],
            on_page=lambda sem, page, total: pages.append((sem, page)))
        assert result.ok, result.message
        assert "2026-2027-1 3 门" in result.message
        assert pages == [("2026-2027-1", 1), ("2026-2027-1", 2)]
        catalog = load_catalog(controller._course_catalog_path())
        assert catalog["semesters"]["2026-2027-1"]["fetched"] == 3
        names = {row["name"] for row in
                 catalog["semesters"]["2026-2027-1"]["courses"]}
        assert names == {"新城市科学", "核电子学", "线性代数"}
        ops = [row for row in controller.storage.list_operations()
               if row["action"] == "catalog_import"]
        assert len(ops) == 1
        assert json.loads(ops[0]["params"])["semesters"] == ["2026-2027-1"]
        session = controller._campus_store().load()
        assert session.get("saved_at")

    def _empty_page_routes(self, transport, semester):
        """清档学期路由: 表头在, 数据 0 行, 分页 共 0 页."""
        transport.add(
            "GET", page_url(semester),
            content=catalog_html([]).encode("gbk"))

    def test_refresh_default_recent_group(self, ctl_campus):
        """缺省: 最近一组可用学期 (当前+往前共 4 个), 清档的跳过."""
        controller, transport = ctl_campus
        self._login_session(controller)
        codes = recent_semesters()   # 与动作同源, 测试期决定性
        for code in codes[:-1]:
            self._empty_page_routes(transport, code)
        self._catalog_routes(transport)          # 当前学期有数据
        result = controller.campus_catalog_refresh()
        assert result.ok, result.message
        catalog = load_catalog(controller._course_catalog_path())
        assert list(catalog["semesters"]) == [codes[-1]]
        assert result.detail["skipped_empty"] == codes[:-1]
        assert "无数据跳过" in result.message

    def test_refresh_explicit_empty_skipped(self, ctl_campus):
        """显式指定清档学期: 跳过不落缓存, 既有其他学期保留."""
        controller, transport = ctl_campus
        self._login_session(controller)
        self._catalog_routes(transport)
        assert controller.campus_catalog_refresh(
            semesters=["2026-2027-1"]).ok
        self._empty_page_routes(transport, "2025-2026-1")
        result = controller.campus_catalog_refresh(
            semesters=["2025-2026-1"])
        assert result.ok
        assert result.detail["skipped_empty"] == ["2025-2026-1"]
        catalog = load_catalog(controller._course_catalog_path())
        assert list(catalog["semesters"]) == ["2026-2027-1"]

    def test_refresh_invalid_semester(self, ctl_campus):
        """学期代码形态错: 失败且零请求."""
        controller, transport = ctl_campus
        self._login_session(controller)
        result = controller.campus_catalog_refresh(semesters=["x"])
        assert not result.ok and "形态" in result.message
        assert not transport.requests

    def test_refresh_not_logged_in(self, ctl_campus):
        """未登录: 失败提示."""
        controller, _transport = ctl_campus
        result = controller.campus_catalog_refresh(semesters=["2026-2027-1"])
        assert not result.ok and "未登录" in result.message

    def test_status_without_file(self, ctl_campus):
        """无缓存: 提示未生成, ok."""
        controller, _transport = ctl_campus
        result = controller.campus_catalog_status()
        assert result.ok and "未生成" in result.message

    def test_status_after_refresh(self, ctl_campus):
        """刷新后: 状态列出学期与门数, 浏览侧名录缓存已重载."""
        controller, transport = ctl_campus
        self._login_session(controller)
        self._catalog_routes(transport)
        controller.campus_catalog_refresh(semesters=["2026-2027-1"])
        result = controller.campus_catalog_status()
        assert "2026-2027-1" in result.message and "3 门" in result.message
        assert controller._catalog_names() == \
            {"新城市科学", "核电子学", "线性代数"}
