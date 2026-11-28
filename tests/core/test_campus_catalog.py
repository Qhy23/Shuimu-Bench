"""campus_catalog.py 单元测试: 开课名录协议解析与缓存(假 transport, tmp 路径)."""

import json
from datetime import date

import pytest

from shuimu.core import campus_catalog
from shuimu.core.campus_catalog import (
    CatalogClient,
    CatalogError,
    ProtocolChangedError,
    SessionExpiredError,
    catalog_name_set,
    current_semester_code,
    load_catalog,
    merge_semester,
    parse_catalog_page,
    previous_semester,
    recent_semesters,
    save_catalog,
    valid_semester,
)
from shuimu.core.campus_calendar import JXMH_BASE
from shuimu.core.campus_net import CookieJar, MemoryTransport
from shuimu.core.learn import INFO_XSRF_URL

SEMESTER = "2026-2027-1"
PAGE1_URL = (JXMH_BASE + "/xkBks.vxkBksJxjhBs.do?m=kkxxSearch"
             f"&p_xnxq={SEMESTER}")


def page_url(semester):
    """某学期的开课目录首页地址."""
    return (JXMH_BASE + "/xkBks.vxkBksJxjhBs.do?m=kkxxSearch"
            f"&p_xnxq={semester}")
PAGE2_URL = PAGE1_URL + "&page=2"


def catalog_html(rows, page=1, pages=2, header=True):
    """构造一页开课信息 HTML (GBK 语义, 与服务端形态一致)."""
    parts = ["<html><table>"]
    if header:
        parts.append('<tr class="trr1"><td>开课院系</td><td>课程号</td>'
                     '<td>课序号</td><td>课程名</td><td>学分</td>'
                     '<td>主讲教师</td></tr>')
    for dept, code, seq, name, credit in rows:
        parts.append(
            f'<tr class="trr2"><td><div align="center">{dept}</div></td>'
            f"<td>{code}</td><td>{seq}</td><td>{name}</td>"
            f"<td>{credit}</td><td>教师</td></tr>")
    parts.append(f"</table><p>第 {page} 页 / 共 {pages} 页"
                 f"（共 {len(rows) * pages} 条记录）</p></html>")
    return "".join(parts)


ROWS_PAGE1 = [("建筑学院", "00000042", "90", "新城市科学", "2"),
              ("工程物理系", "20702103", "01", "核电子学", "3")]
ROWS_PAGE2 = [("数学系", "10420803", "02", "线性代数", "4")]


class TestParseCatalogPage:
    """单页 HTML 解析."""

    def test_rows_and_pager(self):
        """表头自适应: 行字段与分页信息正确."""
        rows, page, pages = parse_catalog_page(
            catalog_html(ROWS_PAGE1))
        assert page == 1 and pages == 2
        assert rows[0] == {"dept": "建筑学院", "code": "00000042",
                           "seq": "90", "name": "新城市科学", "credits": "2"}
        assert rows[1]["name"] == "核电子学"

    def test_header_missing_falls_back(self):
        """缺表头行: 回退固定列位."""
        text = catalog_html(ROWS_PAGE1, header=False)
        rows, _page, _pages = parse_catalog_page(text)
        assert rows[0]["name"] == "新城市科学"
        assert rows[0]["dept"] == "建筑学院"

    def test_empty_semester(self):
        """无数据行且无分页串但含查询表单: 空学期."""
        text = ('<html><table></table>'
                '<form action="xkBks.vxkBksJxjhBs.do">'
                '<input name="m" value="kkxxSearch"></form></html>')
        rows, page, pages = parse_catalog_page(text)
        assert not rows and page == 1 and pages == 1

    def test_interstitial_page_rejected(self):
        """会话失效中转页(无表单无数据): 拒绝而非假空学期 (真实回归)."""
        with pytest.raises(ProtocolChangedError, match="形态不可识别"):
            parse_catalog_page(
                'The URL has moved <a href="timeout.jsp">here</a>')
        with pytest.raises(ProtocolChangedError, match="形态不可识别"):
            parse_catalog_page("<html><body></body></html>")

    def test_rows_without_pager_rejected(self):
        """有数据行但无分页串: 形态不可识别."""
        text = catalog_html(ROWS_PAGE1).rsplit("<p>", 1)[0] + "</html>"
        with pytest.raises(ProtocolChangedError, match="分页串"):
            parse_catalog_page(text)


class TestSemesterHelpers:
    """学期代码推断与校验."""

    def test_valid_semester(self):
        """形态校验."""
        assert valid_semester("2026-2027-1")
        assert valid_semester(" 2025-2026-3 ")
        assert not valid_semester("2026-1")
        assert not valid_semester("abc")

    def test_current_semester_code(self):
        """按月推断学期代码."""
        assert current_semester_code(date(2026, 11, 28)) == "2026-2027-1"
        assert current_semester_code(date(2026, 9, 1)) == "2026-2027-1"
        assert current_semester_code(date(2027, 1, 5)) == "2026-2027-2"
        assert current_semester_code(date(2027, 4, 1)) == "2026-2027-2"
        assert current_semester_code(date(2027, 7, 15)) == "2026-2027-3"

    def test_previous_semester(self):
        """学期回推: -1 跨学年到上一学年 -3."""
        assert previous_semester("2025-2026-2") == "2025-2026-1"
        assert previous_semester("2025-2026-3") == "2025-2026-2"
        assert previous_semester("2026-2027-1") == "2025-2026-3"
        with pytest.raises(CatalogError, match="形态"):
            previous_semester("bad")

    def test_recent_semesters_group(self):
        """缺省 4 个学期 = 最近一组可用的秋/春/夏 + 当前."""
        assert recent_semesters(date(2026, 11, 28)) == \
            ["2025-2026-1", "2025-2026-2", "2025-2026-3", "2026-2027-1"]
        assert recent_semesters(date(2027, 4, 1)) == \
            ["2025-2026-2", "2025-2026-3", "2026-2027-1", "2026-2027-2"]


class TestCatalogCache:
    """缓存合并/存取/名字集."""

    ROWS = [{"dept": "工物系", "code": "1", "seq": "01",
             "name": "核电子学", "credits": "3"},
            {"dept": "工物系", "code": "1", "seq": "02",
             "name": "核电子学", "credits": "3"},
            {"dept": "数学系", "code": "2", "seq": "01",
             "name": "线性代数", "credits": "4"}]

    def test_merge_dedupes_by_name(self):
        """同名课(多课序号)只留一行, fetched 记原始条数."""
        catalog = merge_semester({"semesters": {}}, SEMESTER, self.ROWS)
        names = [row["name"] for row in
                 catalog["semesters"][SEMESTER]["courses"]]
        assert names == ["核电子学", "线性代数"]
        assert catalog["semesters"][SEMESTER]["fetched"] == 3

    def test_merge_is_additive(self):
        """增加式维护: 重拉同名学期不删除既有课程条目 (2026-11-28)."""
        catalog = {"semesters": {}}
        merge_semester(catalog, SEMESTER, self.ROWS)
        merge_semester(catalog, SEMESTER, [
            {"dept": "物理系", "code": "3", "seq": "01",
             "name": "大学物理", "credits": "4"}])
        names = [row["name"] for row in
                 catalog["semesters"][SEMESTER]["courses"]]
        assert names == ["核电子学", "线性代数", "大学物理"]
        assert catalog["semesters"][SEMESTER]["fetched"] == 1

    def test_roundtrip_and_name_set(self, tmp_path):
        """存取往返; 名字集 NFKC 归一 (全角括号互认)."""
        path = str(tmp_path / "course-catalog.yaml")
        catalog = merge_semester({"semesters": {}}, SEMESTER, self.ROWS)
        catalog["refreshed_at"] = "2026-11-28T12:00:00"
        save_catalog(path, catalog)
        loaded = load_catalog(path)
        assert catalog_name_set(loaded) == {"核电子学", "线性代数"}
        # 全角括号目录名归一后命中
        assert "大学物理Ａ（１）" not in catalog_name_set(loaded)
        merge_semester(catalog, "2025-2026-3", [
            {"dept": "物理系", "code": "9", "seq": "01",
             "name": "大学物理Ａ（１）", "credits": "4"}])
        assert "大学物理A(1)" in catalog_name_set(catalog)

    def test_load_missing_returns_none(self, tmp_path):
        """文件缺失返回 None."""
        assert load_catalog(str(tmp_path / "none.yaml")) is None


class TestCatalogClient:
    """开课信息客户端 (MemoryTransport 全离线)."""

    def _client(self, transport):
        """被测客户端(独立 jar, MemoryTransport 全离线)."""
        return CatalogClient(transport, CookieJar())

    def _seed_happy(self, transport):
        """两页目录, 会话直接有效."""
        transport.add("GET", PAGE1_URL,
                      content=catalog_html(ROWS_PAGE1).encode("gbk"))
        transport.add("GET", PAGE2_URL,
                      content=catalog_html(ROWS_PAGE2, page=2).encode("gbk"))

    def test_fetch_semester_pages(self):
        """全页拉取 + on_page 回调."""
        transport = MemoryTransport()
        self._seed_happy(transport)
        seen = []
        rows, stats = self._client(transport).fetch_semester(
            SEMESTER, on_page=lambda page, pages: seen.append((page, pages)))
        assert [row["name"] for row in rows] == \
            ["新城市科学", "核电子学", "线性代数"]
        assert stats == {"pages": 2}
        assert seen == [(1, 2), (2, 2)]

    def test_invalid_semester(self):
        """学期代码非法: 拒绝且零请求."""
        transport = MemoryTransport()
        with pytest.raises(CatalogError, match="学期代码"):
            self._client(transport).fetch_semester("bad")
        assert not transport.requests

    def _seed_roam_routes(self, transport):
        """漫游链与两页目录路由 (首页失效页由调用方前置)."""
        transport.add("GET", INFO_XSRF_URL,
                      text="XSRF-TOKEN=TOK123; Path=/")
        roam = campus_catalog.ROAM_URL.format(token="TOK123")
        transport.add("GET", roam, text=json.dumps(
            {"object": {"roamingurl":
                        "http://zhjw.cic.tsinghua.edu.cn/j_acegi_login.do"
                        "?url=/xkBks.vxkBksJxjhBs.do&amp;m=kkxxSearch"
                        "&amp;pathContent=开课信息查询"}}))
        transport.add("GET", JXMH_BASE + "/j_acegi_login.do",
                      status=302, location=PAGE1_URL)
        transport.add("GET", PAGE1_URL,
                      content=catalog_html(ROWS_PAGE1).encode("gbk"))
        transport.add("GET", PAGE2_URL,
                      content=catalog_html(ROWS_PAGE2, page=2).encode("gbk"))

    def test_session_retry_with_roam(self):
        """首页登陆超时: 自动漫游重建后重取."""
        transport = MemoryTransport()
        transport.add("GET", PAGE1_URL,
                      content="用户登陆超时或访问内容不存在".encode("gbk"))
        self._seed_roam_routes(transport)
        rows, _stats = self._client(transport).fetch_semester(SEMESTER)
        assert len(rows) == 3

    def test_login_redirect_retry(self):
        """首页 302 指向登录页: 视为失效漫游重建 (2026-11-28 真实回归)."""
        transport = MemoryTransport()
        transport.add("GET", PAGE1_URL, status=302, location="/login")
        self._seed_roam_routes(transport)
        rows, _stats = self._client(transport).fetch_semester(SEMESTER)
        assert len(rows) == 3

    def test_timeout_jsp_redirect_retry(self):
        """首页 302 指向 timeout.jsp: 同样漫游重建 (2026-11-28 真实回归)."""
        transport = MemoryTransport()
        transport.add("GET", PAGE1_URL, status=302,
                      location=JXMH_BASE + "/timeout.jsp")
        self._seed_roam_routes(transport)
        rows, _stats = self._client(transport).fetch_semester(SEMESTER)
        assert len(rows) == 3

    def test_timeout_soft_move_retry(self):
        """首页 200 包 moved 指 timeout.jsp: 同样漫游重建."""
        transport = MemoryTransport()
        transport.add(
            "GET", PAGE1_URL,
            content=('The URL has moved <a href='
                     '"http://zhjw.cic.tsinghua.edu.cn/timeout.jsp">'
                     'here</a>').encode("gbk"))
        self._seed_roam_routes(transport)
        rows, _stats = self._client(transport).fetch_semester(SEMESTER)
        assert len(rows) == 3

    def test_mid_fetch_expiry_raises(self):
        """后续页会话失效 (不漫游): SessionExpiredError."""
        transport = MemoryTransport()
        transport.add("GET", PAGE1_URL,
                      content=catalog_html(ROWS_PAGE1).encode("gbk"))
        transport.add("GET", PAGE2_URL,
                      content="用户登陆超时".encode("gbk"))
        with pytest.raises(SessionExpiredError):
            self._client(transport).fetch_semester(SEMESTER)
