"""信息门户 "开课信息" (教务处) 协议与课程名录缓存 (2026-11-28).

为云盘目录的课程名识别提供全校开课名录: 缓存按学期分段存
data/course-catalog.yaml (gitignored), 云盘浏览时取全部学期课程名
并集做 "是课程" 识别 (见 cloud_sync.collect_candidates), 不依赖本地
已建课程. 核心零网络不破: 名录只经 campus 插件的刷新动作生成
(显式授权联网), 读取纯本地.

协议 (2026-11-28 真实探针校准, test/workspace/campus_catalog_probe.py):
- 漫游链与教学日历同款 (INFO XSRF -> onlineAppRedirect -> roamingurl
  webvpn 化跟随), 应用为门户 "开课信息" (教务处); **roamingurl 的
  query 含未编码中文** (pathContent=开课信息查询), 须百分号编码后再
  请求 (日历链未踩到这一步).
- 数据端点架在 zhjw (复用教学日历的 webvpn 加密主机段, 不需要
  zhjwxk 自己的段): GET /xkBks.vxkBksJxjhBs.do?m=kkxxSearch
  &p_xnxq=<学期>[&page=N], GET 翻页免 token; 页面 GBK.
- 表格: 表头行 tr.trr1 (列名自适应), 数据行 tr.trr2, 19 列
  (取 开课院系/课程号/课序号/课程名/学分); 分页串
  "第 N 页 / 共 M 页（共 X 条记录）", 20 条/页.
- 实测量级: 2026-2027-1 共 305 页 6095 条; 会话未建立时页面显示
  "用户登陆超时或访问内容不存在".

会话失效抛 SessionExpiredError, 页面形态不可识别抛 ProtocolChangedError,
均不崩溃; 判定串与 URL 集中在常量区.
"""

import json
import os
import re
from datetime import date
from html import unescape
from urllib.parse import quote

import yaml

from shuimu.core.campus import CampusError
from shuimu.core.campus_calendar import JXMH_BASE, to_webvpn_zhjw
from shuimu.core.campus_net import CookieJar, Transport
from shuimu.core.learn import INFO_BASE, INFO_XSRF_URL, WEBVPN_HOST
from shuimu.core.cloud_sync import nfkc_name
from shuimu.core.yamlio import atomic_write_yaml

# 门户 "开课信息" 应用 id (教务处, 开课信息查询; 2026-11-28 门户
# getAppList 实测发现, 同法可枚举其他应用)
CATALOG_APP_ID = "518DEB82D7A44D03EE33D7BE6D8B0AF9"
ROAM_URL = (INFO_BASE + "/b/yyfw/vyyfwxx/info/portal_fg/common"
            "/onlineAppRedirect?yyfwid=" + CATALOG_APP_ID
            + "&_csrf={token}&machine=p")
SEARCH_URL = (JXMH_BASE + "/xkBks.vxkBksJxjhBs.do?m=kkxxSearch"
              "&p_xnxq={semester}")

# 页数安全上限 (实测 305 页/6095 条, 留余量)
MAX_PAGES = 400

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_MAX_HOPS = 8
# 会话未建立/失效的页面判定串 (zhjw 系, GBK)
_TIMEOUT_MARK = "用户登陆超时"

_PAGER_RE = re.compile(
    r"第\s*(\d+)\s*页\s*/\s*共\s*(\d+)\s*页（共\s*([\d,]+)\s*条记录）")
_MOVED_RE = re.compile(r'has moved <a href="([^"]+)"')
# 表头列名 -> 行字段 (列序自适应, 缺课名列回退固定列位)
_HEADER_MAP = {"开课院系": "dept", "课程号": "code", "课序号": "seq",
               "课程名": "name", "学分": "credits"}
_FALLBACK_INDEX = {"dept": 0, "code": 1, "seq": 2, "name": 3, "credits": 4}
_SEMESTER_RE = re.compile(r"^\d{4}-\d{4}-[123]$")

CATALOG_HEADER = (
    "# 课程名录缓存 (全校开课名录)\n"
    "# 来源: 信息门户 开课信息 应用, 经 campus-catalog-refresh 拉取生成\n"
    "# 用途: 云盘分享库目录的课程名识别 (未建本地课程的目录标注为课程)\n"
    "# 请勿手编; 重新刷新即整体更新对应学期段\n")


class CatalogError(CampusError):
    """开课目录协议错误基类."""


class SessionExpiredError(CatalogError):
    """校园会话失效(需重新 campus 登录)."""


class ProtocolChangedError(CatalogError):
    """服务端响应形态不可识别(改版风险)."""


def _ascii_safe(url: str) -> str:
    """URL 中非 ASCII 字符百分号编码 (roamingurl query 含中文)."""
    return quote(url, safe="%-./:=&?_#+~,;$*'()![]|")


def _cell_text(fragment: str) -> str:
    """单元格内文: 剥标签/实体/空白."""
    return unescape(re.sub(r"<[^>]+>", "", fragment or "")).strip()


def parse_catalog_page(text: str) -> tuple:
    """一页开课信息 HTML -> (行列表, 当前页号, 总页数).

    行为 dict(dept/code/seq/name/credits); 表头 tr.trr1 列自适应,
    缺课名列回退固定列位, 两者都不可用抛 ProtocolChangedError.
    无数据行且无分页串时, 须含查询表单标记 (kkxxSearch) 才视为空
    学期 ([], 1, 1) — 否则多为会话失效中转页, 抛 ProtocolChangedError
    (2026-11-28 实测 timeout.jsp 软跳转曾被误读为空学期).
    """
    rows_html = re.findall(r'<tr[^>]*class="trr2"[^>]*>(.*?)</tr>',
                           text, re.DOTALL)
    pager = _PAGER_RE.search(text)
    if not rows_html and pager is None:
        if "kkxxSearch" not in text:
            raise ProtocolChangedError(
                "开课目录页形态不可识别(无数据亦无查询表单)")
        return [], 1, 1
    if pager is None:
        raise ProtocolChangedError("开课目录页缺分页串")
    index = dict(_FALLBACK_INDEX)
    header = re.search(r'<tr[^>]*class="trr1"[^>]*>(.*?)</tr>',
                       text, re.DOTALL)
    if header:
        cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", header.group(1),
                           re.DOTALL)
        mapped = {}
        for pos, cell in enumerate(cells):
            key = _HEADER_MAP.get(_cell_text(cell))
            if key is not None and key not in mapped:
                mapped[key] = pos
        if mapped:
            index = mapped
    if "name" not in index:
        raise ProtocolChangedError("开课目录表头缺课程名列")
    rows = []
    for row_html in rows_html:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.DOTALL)
        row = {key: _cell_text(cells[pos]) if pos < len(cells) else ""
               for key, pos in index.items()}
        if not row.get("name"):
            continue
        rows.append(row)
    return rows, int(pager.group(1)), int(pager.group(2))


def valid_semester(semester: str) -> bool:
    """学期代码形态: YYYY-YYYY-[123]."""
    return bool(_SEMESTER_RE.match((semester or "").strip()))


def current_semester_code(today: date = None) -> str:
    """注册中心学期代码 (按当天推断).

    秋季 9-12 月 -> {年}-{年+1}-1; 冬季 1-2 月与春季 3-6 月 -> 上学年-2;
    夏季 7-8 月 -> 上学年-3.
    """
    day = today or date.today()
    if day.month >= 9:
        return f"{day.year}-{day.year + 1}-1"
    if day.month >= 7:
        return f"{day.year - 1}-{day.year}-3"
    return f"{day.year - 1}-{day.year}-2"


def previous_semester(semester: str) -> str:
    """上一学期代码: -2 -> -1, -3 -> -2, -1 -> 上一学年 -3."""
    match = _SEMESTER_RE.match((semester or "").strip())
    if match is None:
        raise CatalogError(f"学期代码形态应为 YYYY-YYYY-[123]: {semester}")
    start, _end, term = match.group(0).split("-")
    year = int(start)
    if term == "1":
        return f"{year - 1}-{year}-3"
    return f"{year}-{year + 1}-{int(term) - 1}"


def recent_semesters(today: date = None, count: int = 4) -> list:
    """最近 count 个学期代码 (含当前, 时间升序).

    缺省 4 个 = 当前学期 + 往前 3 个, 恰好覆盖 "最近一组可用的
    秋/春/夏" (服务端只保留约一年, 更早的学期拉到空结果由动作层
    跳过, 2026-11-28 实测往年秋季已清档).
    """
    code = current_semester_code(today)
    codes = [code]
    for _index in range(count - 1):
        code = previous_semester(code)
        codes.append(code)
    return list(reversed(codes))


def load_catalog(path: str):
    """读缓存; 缺失/损坏返回 None (宽容, 识别功能退化为本地课程)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except (OSError, ValueError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def save_catalog(path: str, catalog: dict) -> None:
    """原子写缓存 (OSError 上抛调用方)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    atomic_write_yaml(path, catalog, header=CATALOG_HEADER)


def merge_semester(catalog: dict, semester: str, rows: list) -> dict:
    """把一个学期的课程行按课程名去重后并入缓存 (增量式, 原地).

    同名课 (多个课序号) 保留首行; **增加式维护** (2026-11-28 用户
    指定): 重复刷新时已在缓存中的课程名保留原条目, 不因新学期
    不再开课而删除; fetched 记本次拉取的原始条数.
    """
    courses = catalog.setdefault("semesters", {}).setdefault(semester, {})
    seen = set()
    unique = []
    for row in list(courses.get("courses") or []) + list(rows):
        key = nfkc_name(row.get("name"))
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append({field: row.get(field, "")
                       for field in ("code", "seq", "name", "dept",
                                     "credits")})
    courses["courses"] = unique
    courses["fetched"] = len(rows)
    return catalog


def catalog_name_set(catalog: dict) -> set:
    """全部学期课程名并集 (NFKC 归一, 匹配用)."""
    names = set()
    for section in (catalog.get("semesters") or {}).values():
        for row in section.get("courses") or []:
            name = nfkc_name(row.get("name"))
            if name:
                names.add(name)
    return names


def load_catalog_names(path: str) -> set:
    """读缓存取名集; 缺失/损坏返回空集 (识别功能退化为本地课程)."""
    catalog = load_catalog(path)
    return catalog_name_set(catalog) if catalog else set()


class CatalogClient:
    """开课信息客户端: 依赖有效的 webvpn/INFO 会话 cookie."""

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

    @staticmethod
    def _decode(response) -> str:
        """zhjw 页面为 GBK."""
        return response.content.decode("gbk", errors="replace")

    def roam(self):
        """经 INFO 门户漫游建立开课信息应用会话 (日历同款链)."""
        response = self._fetch(INFO_XSRF_URL)
        found = re.search(r"XSRF-TOKEN=(.+?);", response.text + ";")
        if found is None:
            raise SessionExpiredError(
                "无法获取门户 XSRF 令牌(校园会话可能已失效)")
        response = self._fetch(
            _ascii_safe(ROAM_URL.format(token=found.group(1))))
        try:
            data = json.loads(response.text)
        except ValueError as exc:
            raise ProtocolChangedError("漫游端点响应不是 JSON") from exc
        roaming = str((data.get("object") or {}).get("roamingurl")
                      or "") if isinstance(data, dict) else ""
        if not roaming:
            raise ProtocolChangedError("漫游响应缺 roamingurl")
        return self._follow(unescape(roaming))

    def _follow(self, url: str):
        """漫游重定向手动跟随: 30x Location 与 200 软跳转皆处理."""
        url = _ascii_safe(to_webvpn_zhjw(url))
        for _hop in range(_MAX_HOPS):
            response = self._fetch(url)
            if "/login" in response.url:
                raise SessionExpiredError("校园会话已失效(落到登录页)")
            text = self._decode(response)
            location = response.header("Location") or ""
            if response.status in _REDIRECT_STATUSES and location:
                if location.startswith("/"):
                    location = f"https://{WEBVPN_HOST}{location}"
                url = _ascii_safe(to_webvpn_zhjw(location))
                continue
            moved = _MOVED_RE.search(text)
            if moved:
                url = _ascii_safe(to_webvpn_zhjw(moved.group(1)))
                continue
            return response
        raise ProtocolChangedError(f"漫游重定向超过 {_MAX_HOPS} 跳")

    def _looks_expired(self, response) -> bool:
        """会话失效形态 (单跳不自动跟, 30x 与软跳转都要看).

        实测三种: 302 -> /login (webvpn 级), 302 -> timeout.jsp 或
        200 包 "The URL has moved" 指 timeout.jsp (zhjw 应用级), 以及
        200 页内 "用户登陆超时" 文案.
        """
        if "/login" in response.url:
            return True
        targets = [response.header("Location") or ""]
        moved = _MOVED_RE.search(self._decode(response))
        if moved:
            targets.append(moved.group(1))
        return any("login" in target or "timeout.jsp" in target
                   for target in targets)

    def _get_page(self, semester: str, page: int, allow_roam: bool) -> tuple:
        """取一页; allow_roam 时会话失效先漫游重建再试一次."""
        url = SEARCH_URL.format(semester=semester)
        if page > 1:
            url += f"&page={page}"
        for attempt in (0, 1):
            if attempt == 1:
                if not allow_roam:
                    raise SessionExpiredError("校园会话已失效(开课目录页)")
                self.roam()
            response = self._fetch(url)
            if self._looks_expired(response):
                continue
            text = self._decode(response)
            if _TIMEOUT_MARK in text:
                continue
            return parse_catalog_page(text)
        raise SessionExpiredError("开课目录会话失效(漫游重建后仍不可访问)")

    def fetch_semester(self, semester: str, on_page=None) -> tuple:
        """拉取一个学期全部分页.

        返回 (课程行列表, 统计 dict); on_page(当前页, 总页数) 每页
        回调 (GUI 进度用). 页数超 MAX_PAGES 抛 ProtocolChangedError.
        """
        if not valid_semester(semester):
            raise CatalogError(f"学期代码形态应为 YYYY-YYYY-[123]: "
                               f"{semester}")
        rows, _page, pages = self._get_page(semester, 1, allow_roam=True)
        if pages > MAX_PAGES:
            raise ProtocolChangedError(
                f"开课目录页数异常({pages} 页), 拒绝继续拉取")
        if on_page is not None:
            on_page(1, pages)
        for page in range(2, pages + 1):
            more, _cur, _total = self._get_page(
                semester, page, allow_roam=False)
            rows.extend(more)
            if on_page is not None:
                on_page(page, pages)
        return rows, {"pages": pages}
