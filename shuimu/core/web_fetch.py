"""宿主侧网页正文抓取: AI 联网模式共用 (问题 URL 与课程链接资源), 零 Qt.

防护骨架与 core/favicon 同款: http(s) 白名单 + 超时 + 大小上限(超限即弃)
+ 异常统一捕获转 (text, error); 传输函数可注入, 测试离线. 只抓文本类
页面, 不执行脚本(JS 渲染页无可提取正文时返回明确错误). 编码按
Content-Type charset > utf-8 > gbk > utf-8(replace) 依序回退.

调用方为 AI 插件动作层(联网授权范围内); 本模块自身不含授权判断.
"""

import re
import urllib.error
import urllib.request

from shuimu.core.ai_context import html_to_text
from shuimu.core.ai import AI_USER_AGENT

MAX_FETCH_BYTES = 2 * 1024 * 1024     # 单页字节上限(对齐 ai_context.MAX_READ_BYTES)
FETCH_TIMEOUT_SECONDS = 15
MAX_QUESTION_URLS = 3                 # 每问问题文本最多抓取的 URL 条数
MAX_LINK_FETCHES = 5                  # 单次问答课程链接资源最多抓取条数

_TEXT_CONTENT_TYPES = frozenset(
    {"text/html", "text/plain", "application/xhtml+xml"})

# URL 识别: 白名单字符集 (URL 常见字符), 中文与全角标点天然终止匹配
# (全角括号/句号包裹的链接不被吞入), 尾部半角标点再经 rstrip 剥离.
_URL_RE = re.compile(
    r"https?://[A-Za-z0-9._~:/?#\[\]@!$&*+,;=%'()\-]+",
    re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?)]}'\""


def extract_urls(text: str, limit: int = MAX_QUESTION_URLS) -> list:
    """从文本提取 http(s) 链接: 保序去重, 截断到 limit 条."""
    found = []
    for match in _URL_RE.finditer(text or ""):
        url = match.group(0).rstrip(_TRAILING_PUNCT)
        if url and url not in found:
            found.append(url)
    return found[:limit]


def fetch_url_text(url: str, fetch=None,
                   max_bytes: int = MAX_FETCH_BYTES,
                   timeout: int = FETCH_TIMEOUT_SECONDS) -> tuple:
    """抓取一个 URL 并转为正文文本; 返回 (text, error) 恰一非空.

    fetch 为可注入传输函数 (url, timeout) -> (bytes, content_type),
    缺省用 urllib (隐式跟随重定向). 非文本页面/超限/网络异常都转为
    error 字符串, 不抛出. 字符层截断交给 build_context 预算层.
    """
    if not url.startswith(("http://", "https://")):
        return "", "仅支持 http(s) 链接"
    try:
        data, content_type = (fetch or _urllib_fetch)(url, timeout)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return "", f"抓取失败: {exc}"[:120]
    if len(data) > max_bytes:
        return "", "页面过大(超过 2MB)"
    main_type = (content_type or "").split(";", 1)[0].strip().lower()
    if main_type not in _TEXT_CONTENT_TYPES:
        return "", f"非文本页面({main_type or '未知类型'})"
    text = html_to_text(_decode_html(data, content_type))
    if not text:
        return "", "页面无可提取文本(可能是脚本渲染页)"
    return text, ""


def _urllib_fetch(url: str, timeout: int) -> tuple:
    """生产传输: urllib GET, 读 max+1 字节供上层判超限."""
    request = urllib.request.Request(
        url, headers={"User-Agent": AI_USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        content_type = resp.headers.get("Content-Type") or ""
        data = resp.read(MAX_FETCH_BYTES + 1)
    return data, content_type


def web_context_plan(question: str, web_search: bool) -> dict:
    """联网问答的上下文注入参数 (controller 与 plugin 通道共用).

    返回 {"link_fetch": 回调或 None, "extra_entries": 预抓条目}:
    - question 里的 http(s) 链接(至多 MAX_QUESTION_URLS 条)先抓为
      extra_entries ("问题链接" 来源, kind=web);
    - link_fetch 为带 MAX_LINK_FETCHES 条数上限的课程链接资源抓取
      回调(超限转 error 走 skipped 告知);
    - web_search=False 时两项都为空, 行为与不联网完全一致.
    """
    if not web_search:
        return {"link_fetch": None, "extra_entries": []}
    extra_entries = []
    for url in extract_urls(question):
        text, error = fetch_url_text(url)
        extra_entries.append(("问题链接", "web", url, text, error))
    state = {"count": 0}

    def _limited_link_fetch(url):
        """课程链接资源抓取(带条数上限, 超限走 skipped 告知)."""
        if state["count"] >= MAX_LINK_FETCHES:
            return "", "联网抓取条数已达上限"
        state["count"] += 1
        return fetch_url_text(url)

    return {"link_fetch": _limited_link_fetch,
            "extra_entries": extra_entries}


def build_web_context(build_context, storage, question, web_search,
                      tuning, course_ids=None, include_learn=False,
                      resource_ids=None):
    """联网问答的 build_context 编排 (controller 与 plugin 通道共用).

    build_context 为 ai_context.build_context 本体(显式传入避免
    循环依赖); tuning 为 config 的 ai 段 dict. 联网时注入抓取回调
    与问题链接条目, 不联网时行为与直接调用 build_context 一致.
    """
    web_plan = web_context_plan(question, web_search)
    return build_context(
        storage, course_ids=course_ids, resource_ids=resource_ids,
        include_learn=include_learn,
        budget=int(tuning.get("max_context_chars", 60000)),
        per_file_limit=int(tuning.get("per_file_chars", 20000)),
        max_pdf_pages=int(tuning.get("max_pdf_pages", 30)),
        link_fetch=web_plan["link_fetch"],
        extra_entries=web_plan["extra_entries"])


def _decode_html(data: bytes, content_type: str) -> str:
    """按 charset > utf-8 > gbk > utf-8(replace) 解码字节."""
    charset = ""
    match = re.search(r"charset=([\w\-]+)", content_type or "",
                      re.IGNORECASE)
    if match:
        charset = match.group(1)
    for encoding in [charset, "utf-8", "gbk"]:
        if not encoding:
            continue
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")
