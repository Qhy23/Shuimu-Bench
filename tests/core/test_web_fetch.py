"""web_fetch.py 单元测试: URL 提取与正文抓取(注入 fetch, 全离线)."""

import urllib.error

from shuimu.core.web_fetch import extract_urls, fetch_url_text


class TestExtractUrls:
    """问题文本里的 URL 提取."""

    def test_plain_urls(self):
        """多个 URL 保序提取."""
        text = "看 https://a.example/x 和 http://b.example/y 两个链接"
        assert extract_urls(text) == ["https://a.example/x",
                                       "http://b.example/y"]

    def test_fullwidth_punctuation_not_swallowed(self):
        """全角括号/句号包裹的链接不被吞入."""
        text = "见（https://a.example/x）这个页面。"
        assert extract_urls(text) == ["https://a.example/x"]

    def test_trailing_halfwidth_punct_stripped(self):
        """尾部半角标点剥离."""
        text = "参考 https://a.example/x. 以及 https://b.example/y), 谢谢"
        assert extract_urls(text) == ["https://a.example/x",
                                      "https://b.example/y"]

    def test_dedup_keeps_order(self):
        """重复 URL 去重保序."""
        text = "https://a.example/x https://b.example/y https://a.example/x"
        assert extract_urls(text) == ["https://a.example/x",
                                      "https://b.example/y"]

    def test_limit(self):
        """超出 limit 截断."""
        text = " ".join(f"https://a.example/{i}" for i in range(5))
        assert extract_urls(text, limit=3) == \
            [f"https://a.example/{i}" for i in range(3)]

    def test_non_http_ignored(self):
        """ftp 等非 http(s) 不识别."""
        assert not extract_urls("ftp://a.example/x")
        assert not extract_urls("www.example.com 无 scheme 不识别")

    def test_empty(self):
        """空文本空列表."""
        assert not extract_urls("")
        assert not extract_urls(None)

    def test_uppercase_scheme(self):
        """大写 HTTPS 识别."""
        assert extract_urls("HTTPS://a.example/x") == \
            ["HTTPS://a.example/x"]


class TestFetchUrlText:
    """正文抓取(注入 fetch)."""

    def _fetch_html(self, body, content_type="text/html; charset=utf-8"):
        """构造返回固定 HTML 的 fetch 替身."""
        def _fake(url, timeout):
            del url, timeout
            return body.encode("utf-8"), content_type
        return _fake

    def test_success(self):
        """HTML 转纯文本."""
        text, error = fetch_url_text(
            "https://a.example/x",
            fetch=self._fetch_html("<html><body><p>要点一</p>"
                                   "<p>要点二</p></body></html>"))
        assert error == ""
        assert "要点一" in text and "要点二" in text

    def test_non_http_rejected(self):
        """非 http(s) 拒绝, 零抓取."""
        def _fake(url, timeout):
            del url, timeout
            return b"{}", "text/html"
        text, error = fetch_url_text("ftp://a.example/x", fetch=_fake)
        assert text == ""
        assert "仅支持" in error

    def test_non_text_content_type(self):
        """非文本页面拒绝."""
        text, error = fetch_url_text(
            "https://a.example/x",
            fetch=self._fetch_html("raw", "image/png"))
        assert text == ""
        assert "非文本页面" in error

    def test_oversize_rejected(self):
        """超大小上限拒绝."""
        def _fake(url, timeout):
            del url, timeout
            return b"x" * (2 * 1024 * 1024 + 1), "text/html"
        text, error = fetch_url_text("https://a.example/x", fetch=_fake)
        assert text == ""
        assert "页面过大" in error

    def test_fetch_exception_to_error(self):
        """网络异常转 error 串不抛出."""
        def _fake(url, timeout):
            del url, timeout
            raise urllib.error.URLError("timeout boom")
        text, error = fetch_url_text("https://a.example/x", fetch=_fake)
        assert text == ""
        assert "抓取失败" in error

    def test_gbk_fallback(self):
        """无 charset 头的 gbk 字节按回退链解码."""
        body = "<html><body><p>中文正文</p></body></html>".encode("gbk")
        def _fake(url, timeout):
            del url, timeout
            return body, "text/html"
        text, error = fetch_url_text("https://a.example/x", fetch=_fake)
        assert error == ""
        assert "中文正文" in text

    def test_charset_header_respected(self):
        """Content-Type 的 charset 优先."""
        body = "<p>编码</p>".encode("gbk")
        def _fake(url, timeout):
            del url, timeout
            return body, "text/html; charset=gbk"
        text, error = fetch_url_text("https://a.example/x", fetch=_fake)
        assert error == ""
        assert "编码" in text

    def test_script_only_page(self):
        """脚本渲染页无可提取正文."""
        text, error = fetch_url_text(
            "https://a.example/x",
            fetch=self._fetch_html("<html><body><script>render()</script>"
                                   "</body></html>"))
        assert text == ""
        assert "无可提取文本" in error
