"""campus_calendar.py 测试: 漫游链/数据端点(jsonp)/解析合并 + controller 动作.

全部离线 (MemoryTransport 假响应), 协议形态取自 2026-11-22 真实探针.
"""

import json
from copy import deepcopy
from datetime import date

import pytest

from shuimu.core.campus_calendar import (
    INFO_XSRF_URL,
    JXRL_URL,
    ROAM_URL,
    CalendarClient,
    ProtocolChangedError,
    SessionExpiredError,
    parse_jxrl,
    to_webvpn_zhjw,
)
from shuimu.core.campus_net import CookieJar, MemoryTransport
from shuimu.core.config import DEFAULTS
from shuimu.core.controller import Controller
from shuimu.core.schedule import save_schedule
from shuimu.core.storage import Storage

JXRL_LANDING = "http://zhjw.cic.tsinghua.edu.cn/jxmh/main"


def _row(day="2026-11-16", start="08:00", end="09:35", title="核电子学",
         location="法律图书馆B114", note="", category="上课"):
    """造一条教学日历 JSON 行."""
    return {"nq": day, "kssj": start, "jssj": end, "nr": title,
            "dd": location, "sm": note, "fl": category, "grrlID": 0}


def add_calendar_routes(transport, rows_by_range=None, roam_ok=True):
    """注册探针实测的完整路由: XSRF -> 漫游 -> 数据端点.

    rows_by_range: {(start, end): rows} 按 YYYYMMDD 区间给数据.
    """
    transport.add("GET", INFO_XSRF_URL, text="XSRF-TOKEN=tok123;")
    roam_text = json.dumps(
        {"object": {"roamingurl": JXRL_LANDING}}) if roam_ok else "{}"
    transport.add("GET", ROAM_URL.format(token="tok123"), text=roam_text)
    transport.add("GET", to_webvpn_zhjw(JXRL_LANDING),
                  text="<html>教学日历</html>")
    for (start, end), rows in (rows_by_range or {}).items():
        transport.add(
            "GET", JXRL_URL.format(start=start, end=end),
            text="m(" + json.dumps(rows, ensure_ascii=False) + ")")


class TestRoamAndFetch:
    """漫游链与数据端点."""

    def _client(self, transport):
        return CalendarClient(transport, CookieJar())

    def test_fetch_range_roundtrip(self):
        """漫游 -> jsonp 剥壳 -> 行列表."""
        transport = MemoryTransport()
        add_calendar_routes(transport, {
            ("20261116", "20261122"): [_row(), _row(day="2026-11-18")]})
        rows = self._client(transport).fetch_range(
            date(2026, 11, 16), date(2026, 11, 22))
        assert len(rows) == 2 and rows[0]["nr"] == "核电子学"

    def test_empty_week_returns_empty_list(self):
        """无课周: jsonp 空数组 -> [] (合法)."""
        transport = MemoryTransport()
        add_calendar_routes(transport, {("20261116", "20261122"): []})
        assert self._client(transport).fetch_range(
            date(2026, 11, 16), date(2026, 11, 22)) == []

    def test_expired_session_no_xsrf(self):
        """XSRF 端点空响应 -> SessionExpiredError."""
        transport = MemoryTransport()
        transport.add("GET", INFO_XSRF_URL, text="")
        with pytest.raises(SessionExpiredError):
            self._client(transport).roam()

    def test_roam_missing_url(self):
        """漫游响应缺 roamingurl -> ProtocolChangedError."""
        transport = MemoryTransport()
        add_calendar_routes(transport, roam_ok=False)
        with pytest.raises(ProtocolChangedError):
            self._client(transport).roam()

    def test_data_endpoint_not_json(self):
        """数据端点响应非 JSON -> ProtocolChangedError."""
        transport = MemoryTransport()
        add_calendar_routes(transport)
        transport.add("GET", JXRL_URL.format(start="20261116",
                                             end="20261122"),
                      text="<html>改版页</html>")
        with pytest.raises(ProtocolChangedError):
            self._client(transport).fetch_range(
                date(2026, 11, 16), date(2026, 11, 22))

    def test_webvpn_wrap(self):
        """zhjw 直连域名替换为加密主机段, webvpn 地址原样."""
        url = "http://zhjw.cic.tsinghua.edu.cn/jxmh/main?x=1"
        assert to_webvpn_zhjw(url).startswith("https://webvpn.tsinghua.edu.cn")
        assert to_webvpn_zhjw("https://webvpn.tsinghua.edu.cn/x") == \
            "https://webvpn.tsinghua.edu.cn/x"


class TestParseJxrl:
    """JSON 行 -> Event (语义对齐 HTML 导入)."""

    def test_field_mapping(self):
        """字段映射与说明括注, 与 HTML 导入同构."""
        result = parse_jxrl([
            _row(note="[1-2周]网络教室")])
        assert len(result.events) == 1
        event = result.events[0]
        assert event.title == "核电子学([1-2周]网络教室)"
        assert event.location == "法律图书馆B114"
        assert str(event.date) == "2026-11-16"
        assert event.start.hour == 8 and event.end.minute == 35

    def test_fullwidth_colon_normalized(self):
        """全角冒号时间归一."""
        result = parse_jxrl([_row(start="08：00", end="09：35")])
        assert result.events and result.events[0].start.hour == 8

    def test_adjacent_merged(self):
        """同日同名间隔 <=15 分钟联排合并, 计入 merged."""
        result = parse_jxrl([
            _row(), _row(start="09:50", end="11:25"),
            _row(day="2026-11-18")])
        assert len(result.events) == 2
        assert result.merged == 1
        assert result.events[0].end.hour == 11

    def test_bad_rows_skipped_with_warning(self):
        """缺时间/日期非法的行跳过并记 warning."""
        result = parse_jxrl([
            {"nq": "2026-11-16", "kssj": "x", "jssj": "09:00", "nr": "坏"},
            _row()])
        assert len(result.events) == 1
        assert len(result.warnings) == 1


@pytest.fixture()
def calendar_env(tmp_path, monkeypatch):
    """controller + 校园会话 + 学期配置 + 假传输层 + campus 插件启用.

    返回 (ctl, transport, session_path, schedule_path).
    """
    monkeypatch.setattr("shuimu.core.controller.template_links_path",
                        lambda: str(tmp_path / "no-such-links.yaml"))
    cfg = deepcopy(DEFAULTS)
    cfg["schedule"] = {"semester_start": "2026-09-14", "week_count": 16}
    storage = Storage(str(tmp_path / "cal.db"))
    session_path = str(tmp_path / "campus-session.json")
    with open(session_path, "w", encoding="utf-8") as fh:
        json.dump({"cookies": {}, "username": "u",
                   "saved_at": 1.0}, fh)
    transport = MemoryTransport()
    ctl = Controller(
        storage, config=cfg,
        schedule_path=str(tmp_path / "s.yaml"),
        links_path=str(tmp_path / "links.yaml"),
        plugins_state_path=str(tmp_path / "plugins.yaml"),
        campus_session_path=session_path,
        campus_transport_factory=lambda: transport)
    ctl.set_plugin_enabled("campus", True, confirm=lambda _m: True)
    yield ctl, transport, session_path, str(tmp_path / "s.yaml")
    storage.close()


class TestCampusCalendarImport:
    """controller 动作: 门禁/配置/会话/替换与留痕."""

    def test_gate_plugin_disabled(self, calendar_env):
        """campus 插件未启用(登出后禁用) -> 失败且零联网."""
        ctl, _transport, _sp, _sched = calendar_env
        ctl.set_plugin_enabled("campus", False)
        result = ctl.campus_calendar_import()
        assert not result.ok and "未启用" in result.message

    def test_gate_not_logged_in(self, calendar_env):
        """无会话 -> 未登录."""
        ctl, _transport, _sp, _sched = calendar_env
        ctl.campus_logout()
        result = ctl.campus_calendar_import()
        assert not result.ok and "未登录" in result.message

    def test_gate_semester_missing(self, tmp_path, monkeypatch):
        """学期未配置 -> 提示补 config."""
        monkeypatch.setattr("shuimu.core.controller.template_links_path",
                            lambda: str(tmp_path / "x.yaml"))
        monkeypatch.setattr("shuimu.core.controller.load_config",
                            lambda: DEFAULTS)
        storage = Storage(str(tmp_path / "g.db"))
        session_path = str(tmp_path / "campus-session.json")
        with open(session_path, "w", encoding="utf-8") as fh:
            json.dump({"cookies": {}, "username": "u"}, fh)
        ctl = Controller(storage, schedule_path=str(tmp_path / "s.yaml"),
                         links_path=str(tmp_path / "l.yaml"),
                         plugins_state_path=str(tmp_path / "p.yaml"),
                         campus_session_path=session_path)
        ctl.set_plugin_enabled("campus", True, confirm=lambda _m: True)
        try:
            result = ctl.campus_calendar_import()
            assert not result.ok and "semester_start" in result.message
        finally:
            storage.close()

    def test_import_replaces_courses(self, calendar_env):
        """全链路: 分块拉取 -> 联排合并 -> 替换 courses 段 -> 留痕."""
        ctl, transport, _sp, schedule_path = calendar_env
        # 16 周 = 2026-09-14 ~ 2027-01-03, 按 21 天分 6 块; 首块给两条联排
        first_end = "20261004"
        add_calendar_routes(transport, {
            ("20260914", first_end): [
                _row(day="2026-09-14"),
                _row(day="2026-09-14", start="09:50", end="11:25")]})
        for start, end in [("20261005", "20261025"), ("20261026", "20261115"),
                           ("20261116", "20261206"), ("20261207", "20261227"),
                           ("20261228", "20270103")]:
            transport.add(
                "GET", JXRL_URL.format(start=start, end=end), text="m([])")
        ctl.storage.add_course("旧课程")
        snapshot = ctl.schedule_snapshot()
        snapshot.courses.clear()
        save_schedule(schedule_path, snapshot)
        result = ctl.campus_calendar_import()
        assert result.ok, result.message
        assert result.detail["courses"] == 1      # 联排合并为一条
        assert result.detail["merged"] == 1
        assert result.detail["replaced"] == 0
        snapshot = ctl.schedule_snapshot()
        assert len(snapshot.courses) == 1
        assert snapshot.courses[0].title == "核电子学"
        op = ctl.storage.list_operations(1)[0]
        assert op["action"] == "campus_calendar_import"
        assert op["status"] == "ok"

    def test_protocol_failure_not_crash(self, calendar_env):
        """协议异常 -> 友好失败, 不崩, courses 段不动."""
        ctl, transport, _sp, _sched = calendar_env
        transport.add("GET", INFO_XSRF_URL, text="")   # 会话失效形态
        result = ctl.campus_calendar_import()
        assert not result.ok and "XSRF" in result.message
        assert not ctl.schedule_snapshot().courses
