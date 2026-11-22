"""信息门户教学日历 (个人校历) 协议: 复用校园会话拉取课程表.

2026-11-22 真实探针校准 (test/workspace/campus_calendar_probe.py):
漫游链与学堂同款 (INFO XSRF -> onlineAppRedirect -> roamingurl webvpn 化
跟随), 数据端点为 jxmh_out.do 的 jsonp 响应, 每行一次上课, 字段:
nq 日期 / nr 内容 / dd 地点 / kssj jssj 起止(可能全角冒号) /
fl 分类 / sm 说明 — 与"个人校历"HTML 页同源, 解析语义对齐
schedule_import (联排合并, 说明入标题括注).

会话失效抛 SessionExpiredError, 页面/响应形态不可识别抛
ProtocolChangedError, 均不崩溃; 判定串与 URL 集中在常量区.
"""

import json
import re
from datetime import date, time
from html import unescape

from shuimu.core.campus import CampusError
from shuimu.core.campus_net import CookieJar, Transport
from shuimu.core.learn import INFO_BASE, INFO_XSRF_URL, WEBVPN_HOST
from shuimu.core.schedule_import import ImportResult, merge_adjacent
from shuimu.core.schedule import Event

# zhjw.cic.tsinghua.edu.cn (教学日历系统) 的 webvpn 加密主机段
JXMH_SEGMENT = ("77726476706e69737468656265737421"
                "eaff4b8b69336153301c9aa596522b20bc86e6e559a9b290")
WEBVPN_HTTP = f"https://{WEBVPN_HOST}/http/"
JXMH_DIRECT = "zhjw.cic.tsinghua.edu.cn"
JXMH_BASE = WEBVPN_HTTP + JXMH_SEGMENT
# 本科生教学日历应用 id (研究生为 BEABB32641DC4EC3510B048BAF42471A,
# 当前用户群体为本科生, 研究生变体暂不接)
JXRL_APP_ID = "287C0C6D90ABB364CD5FDF1495199962"
ROAM_URL = (INFO_BASE + "/b/yyfw/vyyfwxx/info/portal_fg/common"
            "/onlineAppRedirect?yyfwid=" + JXRL_APP_ID
            + "&_csrf={token}&machine=p")
JXRL_URL = (JXMH_BASE + "/jxmh_out.do?m=bks_jxrl_all"
            "&p_start_date={start}&p_end_date={end}&jsoncallback=m")

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_MAX_HOPS = 6


class CalendarError(CampusError):
    """教学日历协议错误基类."""


class SessionExpiredError(CalendarError):
    """校园会话失效(需重新 campus 登录)."""


class ProtocolChangedError(CalendarError):
    """服务端响应形态不可识别(改版风险)."""


def to_webvpn_zhjw(url: str) -> str:
    """zhjw 直连域名替换为 webvpn 加密主机段(learn 同款手动替换)."""
    for scheme in ("https", "http"):
        url = url.replace(f"{scheme}://{JXMH_DIRECT}", JXMH_BASE)
    return url


def parse_jxrl(rows: list) -> ImportResult:
    """教学日历 JSON 行 -> Event 列表(按日联排合并, 语义对齐 HTML 导入).

    时间列全角冒号归一; 日期/时间不可解析的行跳过并记 warning.
    """
    result = ImportResult()
    by_day: dict = {}
    for row in rows:
        try:
            day = date.fromisoformat(str(row.get("nq", "")))
            start = _parse_time(row.get("kssj"))
            end = _parse_time(row.get("jssj"))
            title = str(row.get("nr") or "").strip()
            if start is None or end is None or not title:
                raise ValueError("缺时间或内容")
            note = str(row.get("sm") or "").strip()
            location = str(row.get("dd") or "").strip()
        except ValueError:
            result.warnings.append(f"跳过无法解析行: {row}")
            continue
        by_day.setdefault(day, []).append(Event(
            day, start, end,
            title + (f"({note})" if note else ""), location))
    for day in sorted(by_day):
        events = merge_adjacent(by_day[day])
        result.events.extend(events)
        result.merged += len(by_day[day]) - len(events)
    result.events.sort(key=lambda e: (e.date, e.start))
    return result


def _parse_time(value) -> time:
    """'08:00'/'08：00' -> time; 不可解析返回 None."""
    match = re.match(r"^(\d{1,2})[:：](\d{2})$", str(value or "").strip())
    if match is None:
        return None
    return time(int(match.group(1)), int(match.group(2)))


class CalendarClient:
    """教学日历客户端: 依赖有效的 webvpn/INFO 会话 cookie."""

    def __init__(self, transport: Transport, jar: CookieJar):
        self._transport = transport
        self._jar = jar

    def _fetch(self, url: str):
        """单跳请求: 注入 Cookie 头, 回收 Set-Cookie."""
        headers = {}
        cookie = self._jar.header_for(url)
        if cookie:
            headers["Cookie"] = cookie
        response = self._transport.fetch(url, headers=headers)
        self._jar.store_from_response(url, response)
        return response

    def roam(self):
        """经 INFO 门户漫游建立教学日历应用会话(学堂同款链)."""
        response = self._fetch(INFO_XSRF_URL)
        found = re.search(r"XSRF-TOKEN=(.+?);", response.text + ";")
        if found is None:
            raise SessionExpiredError(
                "无法获取门户 XSRF 令牌(校园会话可能已失效)")
        response = self._fetch(ROAM_URL.format(token=found.group(1)))
        try:
            data = json.loads(response.text)
        except ValueError as exc:
            raise ProtocolChangedError("漫游端点响应不是 JSON") from exc
        roaming = str((data.get("object") or {}).get("roamingurl")
                      or "") if isinstance(data, dict) else ""
        if not roaming:
            raise ProtocolChangedError("漫游响应缺 roamingurl")
        return self._follow_jxmh(unescape(roaming))

    def _follow_jxmh(self, url: str, max_hops: int = _MAX_HOPS):
        """漫游重定向手动跟随: zhjw 域 webvpn 化, 相对路径拼 webvpn 域."""
        url = to_webvpn_zhjw(url)
        for _hop in range(max_hops):
            response = self._fetch(url)
            if "/login" in response.url:
                raise SessionExpiredError("校园会话已失效(落到登录页)")
            if response.status not in _REDIRECT_STATUSES:
                return response
            location = response.header("Location") or ""
            if not location:
                return response
            if location.startswith("/"):
                location = f"https://{WEBVPN_HOST}{location}"
            url = to_webvpn_zhjw(location)
        raise ProtocolChangedError(f"漫游重定向超过 {max_hops} 跳")

    def fetch_range(self, start: date, end: date) -> list:
        """拉取 [start, end] 闭区间的教学日历行(jsonp 剥壳 -> list).

        区间无课时服务端返回 m([]); 响应无 JSON 数组(jsonp 空壳被
        改版页替代等)抛 ProtocolChangedError.
        """
        url = JXRL_URL.format(start=start.strftime("%Y%m%d"),
                              end=end.strftime("%Y%m%d"))
        response = self._follow_jxmh(url)
        text = response.text
        body = text[text.find("["):text.rfind("]") + 1]
        if not body:
            raise ProtocolChangedError(
                "教学日历端点响应无 JSON 数组(服务端可能已改版)")
        try:
            rows = json.loads(body)
        except ValueError as exc:
            raise ProtocolChangedError("教学日历响应不是 JSON 数组") from exc
        if not isinstance(rows, list):
            raise ProtocolChangedError("教学日历响应不是数组")
        return rows
