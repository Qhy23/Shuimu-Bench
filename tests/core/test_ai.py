"""ai.py 单元测试: SSE 解析, 客户端(非流式/流式/错误分类), 配置存储."""

import json
import os
import stat

import pytest

from shuimu.core import ai as ai_module
from shuimu.core.ai import (
    AiClient,
    AiConfig,
    AiConfigStore,
    AiError,
    AiNetworkError,
    MemoryAiTransport,
    iter_sse_data,
    parse_stream_delta,
)

CONFIG = AiConfig(base_url="https://api.example.com/v1",
                  api_key="sk-test", model="test-model")
MESSAGES = [{"role": "user", "content": "你好"}]


def _client(transport):
    return AiClient(CONFIG, transport)


def _chat_payload(content="你好!", finish="stop", model="test-model"):
    """构造一条非流式 chat/completions 响应体."""
    return {"choices": [{"message": {"role": "assistant", "content": content},
                         "finish_reason": finish}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2,
                      "total_tokens": 5},
            "model": model}


def _delta_json(payload, finish=None):
    """构造一条流式增量的裸 JSON 载荷(不带 data: 前缀)."""
    return json.dumps({"choices": [{"delta": payload,
                                    "finish_reason": finish}]},
                      ensure_ascii=False)


def _delta_line(payload, finish=None):
    """构造一条流式增量 SSE 行(带 data: 前缀)."""
    return "data: " + _delta_json(payload, finish)


class TestIterSseData:
    """SSE 行过滤."""

    def test_data_with_and_without_space(self):
        """冒号后有无空格都能取到载荷."""
        lines = ["data: a", "data:b", "data: c\n"]
        assert list(iter_sse_data(lines)) == ["a", "b", "c"]

    def test_crlf_stripped(self):
        """CRLF 行尾剥掉后不影响载荷."""
        assert list(iter_sse_data(["data: x\r\n"])) == ["x"]

    def test_comment_and_other_fields_skipped(self):
        """keep-alive 注释行与 event/id/retry 行跳过."""
        lines = [": keep-alive", "event: message", "id: 1", "retry: 100",
                 "data: ok"]
        assert list(iter_sse_data(lines)) == ["ok"]

    def test_done_terminates(self):
        """[DONE] 终止迭代且自身不产出."""
        lines = ["data: first", "data: [DONE]", "data: after"]
        assert list(iter_sse_data(lines)) == ["first"]

    def test_plain_line_skipped(self):
        """非 data: 行跳过."""
        assert not list(iter_sse_data(["hello", ""]))


class TestParseStreamDelta:
    """单载荷解析."""

    def test_content_delta(self):
        """正常增量文本取出."""
        assert parse_stream_delta(_delta_json({"content": "水木"})) == "水木"

    def test_role_first_chunk_empty(self):
        """role 首块无 content 字段返回空串."""
        assert parse_stream_delta(_delta_json({"role": "assistant"})) == ""

    def test_bad_json_raises_protocol(self):
        """非合法 JSON 抛 protocol 错."""
        with pytest.raises(AiError) as exc:
            parse_stream_delta("{bad")
        assert exc.value.kind == "protocol"

    def test_non_object_raises_protocol(self):
        """非 JSON 对象抛 protocol 错."""
        with pytest.raises(AiError) as exc:
            parse_stream_delta("[1, 2]")
        assert exc.value.kind == "protocol"


class TestAiClientNonStream:
    """非流式对话."""

    def test_success(self):
        """正常回复取 content/usage/finish/model."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload("答案"))
        reply = _client(transport).chat(MESSAGES)
        assert reply.content == "答案"
        assert reply.finish_reason == "stop"
        assert reply.usage["total_tokens"] == 5
        assert reply.model == "test-model"

    def test_auth_header(self):
        """有 key 时带 Bearer 头, 请求体含 model 与 messages."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        _client(transport).chat(MESSAGES)
        url, headers, body, _stream = transport.requests[0]
        assert url == "https://api.example.com/v1/chat/completions"
        assert headers["Authorization"] == "Bearer sk-test"
        assert body["model"] == "test-model"
        assert body["messages"] == MESSAGES
        assert body["stream"] is False

    def test_no_auth_header_without_key(self):
        """key 为空时不发 Authorization(Ollama 免鉴权)."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        client = AiClient(AiConfig("https://api.example.com/v1", "",
                                   "m"), transport)
        client.chat(MESSAGES)
        assert "Authorization" not in transport.requests[0][1]

    def test_trailing_slash_base_url(self):
        """base_url 尾斜杠不影响端点拼接."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        client = AiClient(AiConfig("https://api.example.com/v1/", "k",
                                   "m"), transport)
        client.chat(MESSAGES)
        assert transport.requests[0][0] == (
            "https://api.example.com/v1/chat/completions")

    def test_auth_error_with_message(self):
        """401 归 auth, 消息取 error.message."""
        transport = MemoryAiTransport()
        transport.add_json(status=401,
                           payload={"error": {"message": "invalid key"}})
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "auth"
        assert exc.value.status == 401
        assert "invalid key" in str(exc.value)

    def test_forbidden_is_auth(self):
        """403 同归 auth."""
        transport = MemoryAiTransport()
        transport.add_json(status=403, text="forbidden")
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "auth"

    def test_rate_limit(self):
        """429 归 rate_limit."""
        transport = MemoryAiTransport()
        transport.add_json(status=429, payload={"message": "slow down"})
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "rate_limit"
        assert "slow down" in str(exc.value)

    def test_server_error(self):
        """5xx 归 server."""
        transport = MemoryAiTransport()
        transport.add_json(status=502, text="bad gateway")
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "server"

    def test_unexpected_status(self):
        """其余非 2xx 归 protocol."""
        transport = MemoryAiTransport()
        transport.add_json(status=302, text="")
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "protocol"

    def test_bad_json_body(self):
        """响应体非 JSON 归 protocol."""
        transport = MemoryAiTransport()
        transport.add_json(text="<html>")
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "protocol"

    def test_missing_choices(self):
        """缺 choices 字段归 protocol."""
        transport = MemoryAiTransport()
        transport.add_json(payload={"model": "m"})
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "protocol"

    def test_network_error(self):
        """网络层故障归 network."""
        transport = MemoryAiTransport()
        transport.add_error(AiNetworkError("dns fail"))
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "network"
        assert "dns fail" in str(exc.value)

    def test_unconfigured(self):
        """base_url/model 未配置直接抛 config, 不发请求."""
        transport = MemoryAiTransport()
        client = AiClient(AiConfig("", "", ""), transport)
        with pytest.raises(AiError) as exc:
            client.chat(MESSAGES)
        assert exc.value.kind == "config"
        assert not transport.requests


class TestAiClientStream:
    """流式对话."""

    def test_stream_aggregates_and_calls_on_delta(self):
        """增量序列聚合为全文, on_delta 逐块收到."""
        transport = MemoryAiTransport()
        lines = ["data: " + json.dumps(
                     {"choices": [{"delta": {"role": "assistant"}}]}),
                 _delta_line({"content": "水木"}),
                 _delta_line({"content": "工作"}),
                 _delta_line({"content": "台"}, finish="stop"),
                 "data: [DONE]"]
        transport.add_stream(lines)
        pieces = []
        reply = _client(transport).chat(MESSAGES, stream=True,
                                        on_delta=pieces.append)
        assert reply.content == "水木工作台"
        assert pieces == ["水木", "工作", "台"]
        assert reply.finish_reason == "stop"
        assert transport.requests[0][3] is True

    def test_stream_request_body(self):
        """流式请求体 stream=true."""
        transport = MemoryAiTransport()
        transport.add_stream(["data: [DONE]"])
        _client(transport).chat(MESSAGES, stream=True)
        assert transport.requests[0][2]["stream"] is True

    def test_stream_usage_chunk(self):
        """末尾 usage 块(部分服务附带)被提取."""
        transport = MemoryAiTransport()
        lines = [_delta_line({"content": "hi"}),
                 "data: " + json.dumps({"choices": [],
                                        "usage": {"total_tokens": 9}}),
                 "data: [DONE]"]
        transport.add_stream(lines)
        reply = _client(transport).chat(MESSAGES, stream=True)
        assert reply.content == "hi"
        assert reply.usage == {"total_tokens": 9}

    def test_stream_keepalive_ignored(self):
        """注释行与空行不产出内容."""
        transport = MemoryAiTransport()
        transport.add_stream([": keep-alive", _delta_line({"content": "x"}),
                              "data: [DONE]"])
        reply = _client(transport).chat(MESSAGES, stream=True)
        assert reply.content == "x"

    def test_stream_bad_payload(self):
        """流中坏 JSON 抛 protocol."""
        transport = MemoryAiTransport()
        transport.add_stream(["data: {bad"])
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES, stream=True)
        assert exc.value.kind == "protocol"

    def test_stream_http_error(self):
        """流式请求 4xx 同样分类(错误体整读)."""
        transport = MemoryAiTransport()
        transport.add_stream(['{"error": {"message": "bad key"}}'],
                             status=401)
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES, stream=True)
        assert exc.value.kind == "auth"
        assert "bad key" in str(exc.value)

    def test_stream_network_error(self):
        """流式网络层故障归 network."""
        transport = MemoryAiTransport()
        transport.add_error(AiNetworkError("timeout"))
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES, stream=True)
        assert exc.value.kind == "network"


class TestAiConfigStore:
    """配置存储."""

    def test_save_load_roundtrip(self, tmp_path):
        """写入后读回三键."""
        store = AiConfigStore(str(tmp_path / "ai-config.json"))
        store.save({"base_url": "https://api.example.com/v1",
                    "model": "m", "api_key": "k"})
        assert store.load() == {"base_url": "https://api.example.com/v1",
                                "model": "m", "api_key": "k"}

    @pytest.mark.skipif(os.name == "nt",
                        reason="Windows 无 POSIX 权限位, chmod 仅切只读标志")
    def test_file_mode_600(self, tmp_path):
        """文件权限 0o600."""
        path = str(tmp_path / "ai-config.json")
        AiConfigStore(path).save({"api_key": "k"})
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600

    def test_missing_returns_empty(self, tmp_path):
        """文件缺失返回空 dict."""
        store = AiConfigStore(str(tmp_path / "none.json"))
        assert not store.load()

    def test_corrupt_returns_empty(self, tmp_path):
        """损坏 JSON 返回空 dict 不抛."""
        path = tmp_path / "ai-config.json"
        path.write_text("{bad", encoding="utf-8")
        assert not AiConfigStore(str(path)).load()

    def test_merge_save(self, tmp_path):
        """部分键写入只覆盖该键."""
        store = AiConfigStore(str(tmp_path / "ai-config.json"))
        store.save({"base_url": "u", "model": "m"})
        store.save({"model": "m2"})
        assert store.load() == {"base_url": "u", "model": "m2"}

    def test_clear_key_keeps_others(self, tmp_path):
        """clear_key 只删 api_key, base_url/model 保留."""
        store = AiConfigStore(str(tmp_path / "ai-config.json"))
        store.save({"base_url": "u", "model": "m", "api_key": "k"})
        store.clear_key()
        assert store.load() == {"base_url": "u", "model": "m"}

    def test_unknown_keys_ignored(self, tmp_path):
        """未知键与非字符串值被忽略."""
        path = tmp_path / "ai-config.json"
        path.write_text(json.dumps({"base_url": "u", "extra": 1,
                                    "model": 5}), encoding="utf-8")
        assert AiConfigStore(str(path)).load() == {"base_url": "u"}


    def test_profiles_save_switch_delete(self, tmp_path):
        """多组配置可保存、切换当前组并删除, 旧接口始终读当前组."""
        store = AiConfigStore(str(tmp_path / "profiles.json"))
        store.save_profile("智谱", {"base_url": "u1", "model": "m1",
                                    "api_key": "k1"})
        store.save_profile("本地", {"base_url": "u2", "model": "m2"},
                           activate=False)
        assert store.load()["model"] == "m1"
        store.set_active_profile("本地")
        assert store.load()["model"] == "m2"
        store.delete_profile("本地")
        assert store.load()["model"] == "m1"
        profiles, active = store.load_profiles()
        assert list(profiles) == ["智谱"] and active == "智谱"

    def test_legacy_config_becomes_default_profile(self, tmp_path):
        """旧单组配置自动呈现为默认配置组, 保存后迁移为多组结构."""
        path = tmp_path / "legacy.json"
        path.write_text(json.dumps({"base_url": "u", "model": "m",
                                    "api_key": "k"}), encoding="utf-8")
        store = AiConfigStore(str(path))
        assert store.load_profiles()[1] == "默认配置"
        store.save({"model": "m2"})
        profiles, active = store.load_profiles()
        assert active == "默认配置"
        assert profiles[active]["model"] == "m2"
        assert store.load()["api_key"] == "k"


ANTHROPIC_BASE = "https://open.bigmodel.cn/api/anthropic"


def _anthropic_config():
    """Anthropic 协议配置(base_url 含 /anthropic 片段)."""
    return AiConfig(base_url=ANTHROPIC_BASE, api_key="sk-ant",
                    model="glm-5.3")


def _anthropic_payload(text="答案", stop="end_turn"):
    """构造一条 Anthropic 非流式响应体."""
    return {"type": "message", "role": "assistant", "model": "glm-5.3",
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop,
            "usage": {"input_tokens": 10, "output_tokens": 3}}


def _anth_event(obj):
    """构造一条 Anthropic SSE 行(event 行 + data 行)."""
    return ["event: " + obj.get("type", "x"),
            "data: " + json.dumps(obj, ensure_ascii=False)]


class TestAnthropicNonStream:
    """Anthropic 协议非流式."""

    def test_protocol_inferred_and_headers(self):
        """base_url 含 /anthropic: 端点 /v1/messages, x-api-key 头."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload())
        AiClient(_anthropic_config(), transport).chat(MESSAGES)
        url, headers, body, _stream = transport.requests[0]
        assert url == (ANTHROPIC_BASE + "/v1/messages")
        assert headers["x-api-key"] == "sk-ant"
        assert headers["anthropic-version"] == "2023-06-01"
        assert "Authorization" not in headers
        assert body["max_tokens"] == 4096

    def test_success_and_usage_mapped(self):
        """content 数组拼接, usage 映射为 OpenAI 键名."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload("第一段"))
        reply = AiClient(_anthropic_config(), transport).chat(MESSAGES)
        assert reply.content == "第一段"
        assert reply.finish_reason == "end_turn"
        assert reply.usage == {"prompt_tokens": 10,
                               "completion_tokens": 3, "total_tokens": 13}
        assert reply.model == "glm-5.3"

    def test_system_lifted_to_top_level(self):
        """system 消息抽为顶层 system 参数, 不进 messages."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload())
        messages = [{"role": "system", "content": "资料"}, MESSAGES[0]]
        AiClient(_anthropic_config(), transport).chat(messages)
        body = transport.requests[0][2]
        assert body["system"] == "资料"
        assert body["messages"] == [MESSAGES[0]]

    def test_error_body_message_extracted(self):
        """Anthropic 错误体 error.message 提取, 401 归 auth."""
        transport = MemoryAiTransport()
        transport.add_json(status=401, payload={
            "type": "error",
            "error": {"type": "authentication_error",
                      "message": "invalid api key"}})
        with pytest.raises(AiError) as exc:
            AiClient(_anthropic_config(), transport).chat(MESSAGES)
        assert exc.value.kind == "auth"
        assert "invalid api key" in str(exc.value)

    def test_missing_content_protocol(self):
        """缺 content 字段归 protocol."""
        transport = MemoryAiTransport()
        transport.add_json(payload={"type": "message"})
        with pytest.raises(AiError) as exc:
            AiClient(_anthropic_config(), transport).chat(MESSAGES)
        assert exc.value.kind == "protocol"

    def test_balance_error_is_rate_limit(self):
        """智谱余额不足形态(429 + error.code 1113)归 rate_limit."""
        transport = MemoryAiTransport()
        transport.add_json(status=429, payload={
            "type": "error",
            "error": {"code": "1113",
                      "message": "余额不足或无可用资源包,请充值。"}})
        with pytest.raises(AiError) as exc:
            AiClient(_anthropic_config(), transport).chat(MESSAGES)
        assert exc.value.kind == "rate_limit"


class TestAnthropicStream:
    """Anthropic 协议流式."""

    def test_stream_events_aggregate(self):
        """事件流逐块回调, 增量聚合, usage/stop_reason 提取."""
        transport = MemoryAiTransport()
        lines = []
        lines += _anth_event({"type": "message_start", "message": {
            "model": "glm-5.3", "usage": {"input_tokens": 7}}})
        lines += _anth_event({"type": "ping"})
        lines += _anth_event({"type": "content_block_start",
                              "index": 0})
        lines += _anth_event({"type": "content_block_delta", "index": 0,
                              "delta": {"type": "text_delta",
                                        "text": "水木"}})
        lines += _anth_event({"type": "content_block_delta", "index": 0,
                              "delta": {"type": "text_delta",
                                        "text": "工作台"}})
        lines += _anth_event({"type": "content_block_stop", "index": 0})
        lines += _anth_event({"type": "message_delta",
                              "delta": {"stop_reason": "end_turn"},
                              "usage": {"output_tokens": 4}})
        lines += _anth_event({"type": "message_stop"})
        lines.append("data: [DONE]")
        transport.add_stream(lines)
        pieces = []
        reply = AiClient(_anthropic_config(), transport).chat(
            MESSAGES, stream=True, on_delta=pieces.append)
        assert reply.content == "水木工作台"
        assert pieces == ["水木", "工作台"]
        assert reply.finish_reason == "end_turn"
        assert reply.usage == {"prompt_tokens": 7, "completion_tokens": 4,
                               "total_tokens": 11}
        assert reply.model == "glm-5.3"

    def test_stream_non_text_delta_ignored(self):
        """非 text_delta 增量(如工具调用)不产出文本."""
        transport = MemoryAiTransport()
        lines = _anth_event({"type": "content_block_delta",
                             "delta": {"type": "input_json_delta",
                                       "partial_json": "{\"x\""}})
        lines += _anth_event({"type": "content_block_delta",
                              "delta": {"type": "text_delta",
                                        "text": "ok"}})
        lines.append("data: [DONE]")
        transport.add_stream(list(lines))
        reply = AiClient(_anthropic_config(), transport).chat(
            MESSAGES, stream=True)
        assert reply.content == "ok"

    def test_stream_bad_json(self):
        """流中坏 JSON 抛 protocol."""
        transport = MemoryAiTransport()
        transport.add_stream(["data: {bad"])
        with pytest.raises(AiError) as exc:
            AiClient(_anthropic_config(), transport).chat(
                MESSAGES, stream=True)
        assert exc.value.kind == "protocol"


class TestThinking:
    """深度思考(thinking/reasoning)解析."""

    def test_anthropic_nonstream_thinking(self):
        """anthropic 非流式: thinking 块与 text 块分离."""
        transport = MemoryAiTransport()
        transport.add_json(payload={
            "type": "message", "model": "glm-5.3",
            "content": [{"type": "thinking", "thinking": "先分析一下"},
                        {"type": "text", "text": "结论"}],
            "stop_reason": "end_turn", "usage": {}})
        client = AiClient(AiConfig(ANTHROPIC_BASE, "k", "glm-5.3"),
                          transport)
        reply = client.chat(MESSAGES, think=True)
        assert reply.content == "结论"
        assert reply.thinking == "先分析一下"

    def test_anthropic_think_request_body(self):
        """think=True: 请求带 thinking 参数, max_tokens 放大."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload())
        client = AiClient(AiConfig(ANTHROPIC_BASE, "k", "glm-5.3"),
                          transport)
        client.chat(MESSAGES, think=True)
        body = transport.requests[0][2]
        assert body["thinking"] == {"type": "enabled",
                                    "budget_tokens": 2000}
        assert body["max_tokens"] == 8192

    def test_anthropic_no_think_sends_disabled(self):
        """think=False: 显式带 thinking disabled (端点默认思考, 2026-12-02 探针)."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload())
        client = AiClient(AiConfig(ANTHROPIC_BASE, "k", "glm-5.3"),
                          transport)
        client.chat(MESSAGES)
        body = transport.requests[0][2]
        assert body["thinking"] == {"type": "disabled"}
        assert body["max_tokens"] == 4096

    def test_anthropic_stream_thinking(self):
        """anthropic 流式: thinking_delta 走 on_thinking, text 走 on_delta."""
        transport = MemoryAiTransport()
        lines = []
        lines += _anth_event({"type": "content_block_delta",
                              "delta": {"type": "thinking_delta",
                                        "thinking": "想"}})
        lines += _anth_event({"type": "content_block_delta",
                              "delta": {"type": "signature_delta",
                                        "signature": "sig"}})
        lines += _anth_event({"type": "content_block_delta",
                              "delta": {"type": "text_delta",
                                        "text": "答"}})
        lines.append("data: [DONE]")
        transport.add_stream(lines)
        thoughts, pieces = [], []
        reply = AiClient(AiConfig(ANTHROPIC_BASE, "k", "glm-5.3"),
                         transport).chat(MESSAGES, stream=True,
                                         on_delta=pieces.append,
                                         on_thinking=thoughts.append)
        assert reply.content == "答"
        assert reply.thinking == "想"
        assert thoughts == ["想"]
        assert pieces == ["答"]

    def test_openai_reasoning_content_nonstream(self):
        """OpenAI 协议非流式: reasoning_content 被动解析为思考."""
        transport = MemoryAiTransport()
        transport.add_json(payload={
            "choices": [{"message": {"role": "assistant",
                                     "content": "答",
                                     "reasoning_content": "推理"},
                         "finish_reason": "stop"}],
            "usage": {}, "model": "m"})
        reply = _client(transport).chat(MESSAGES)
        assert reply.content == "答"
        assert reply.thinking == "推理"

    def test_openai_reasoning_stream(self):
        """OpenAI 协议流式: delta.reasoning_content 走 on_thinking."""
        transport = MemoryAiTransport()
        lines = ["data: " + json.dumps({"choices": [
            {"delta": {"reasoning_content": "思"}}]}),
                 "data: " + json.dumps({"choices": [
                     {"delta": {"content": "答"}}]}),
                 "data: [DONE]"]
        transport.add_stream(lines)
        thoughts, pieces = [], []
        reply = _client(transport).chat(MESSAGES, stream=True,
                                        on_delta=pieces.append,
                                        on_thinking=thoughts.append)
        assert reply.content == "答"
        assert reply.thinking == "思"
        assert thoughts == ["思"] and pieces == ["答"]

    def test_openai_no_think_sends_disabled(self):
        """OpenAI 分支 think=False: 请求体带 thinking disabled (端点默认思考)."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        _client(transport).chat(MESSAGES)
        assert transport.requests[0][2]["thinking"] == {"type": "disabled"}

    def test_openai_think_true_no_thinking_param(self):
        """OpenAI 分支 think=True: 不发 thinking 参数 (被动解析语义不变)."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        _client(transport).chat(MESSAGES, think=True)
        assert "thinking" not in transport.requests[0][2]

    def test_openai_disable_rejected_fallback_nonstream(self):
        """端点 400 拒收 thinking: 去参重试一次成功, 主机入拒收记忆."""
        transport = MemoryAiTransport()
        transport.add_json(status=400, text='{"error":{"message":"unknown"}}')
        transport.add_json(payload=_chat_payload())
        reply = _client(transport).chat(MESSAGES)
        assert reply.content == "你好!"
        bodies = [request[2] for request in transport.requests]
        assert bodies[0]["thinking"] == {"type": "disabled"}
        assert "thinking" not in bodies[1]
        assert "api.example.com" in ai_module._THINKING_REJECTED_HOSTS

    def test_openai_disable_rejected_fallback_stream(self):
        """流式路径同样回落: 400 后去参重发, 增量照常聚合."""
        transport = MemoryAiTransport()
        transport.add_stream([], status=400)
        transport.add_stream([_delta_line({"content": "答"}, finish="stop"),
                              "data: [DONE]"])
        pieces = []
        reply = _client(transport).chat(MESSAGES, stream=True,
                                        on_delta=pieces.append)
        assert reply.content == "答" and pieces == ["答"]
        bodies = [request[2] for request in transport.requests]
        assert "thinking" in bodies[0] and "thinking" not in bodies[1]

    def test_openai_disable_memoized_host_skips_param(self):
        """已拒收主机: 后续请求不再携带 thinking (免重复 400)."""
        ai_module._THINKING_REJECTED_HOSTS.add("api.example.com")
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        _client(transport).chat(MESSAGES)
        assert "thinking" not in transport.requests[0][2]

    def test_openai_disable_not_retried_on_other_status(self):
        """非 400 (如 401) 不触发回落, 直接按状态分类报错."""
        transport = MemoryAiTransport()
        transport.add_json(status=401, text='{"error":{"message":"bad key"}}')
        with pytest.raises(AiError) as exc:
            _client(transport).chat(MESSAGES)
        assert exc.value.kind == "auth"
        assert len(transport.requests) == 1


class TestWebSearch:
    """联网搜索工具的请求体与响应推断 (2026-11-28)."""

    def test_openai_web_search_request_body(self):
        """OpenAI 分支: 智谱端点带 tools, 默认不带."""
        zhipu = AiConfig(base_url="https://open.bigmodel.cn/api/paas/v4",
                         api_key="sk", model="glm-5.3")
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        AiClient(zhipu, transport).chat(MESSAGES, web_search=True)
        body = transport.requests[0][2]
        assert body["tools"] == [{"type": "web_search",
                                  "web_search": {"enable": True}}]
        transport2 = MemoryAiTransport()
        transport2.add_json(payload=_chat_payload())
        AiClient(zhipu, transport2).chat(MESSAGES)
        assert "tools" not in transport2.requests[0][2]

    def test_openai_web_search_zhipu_only(self):
        """非智谱端点(标准 OpenAI 兼容)不发 tools(实测 DeepSeek 400)."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_chat_payload())
        _client(transport).chat(MESSAGES, web_search=True)
        assert "tools" not in transport.requests[0][2]

    def test_anthropic_web_search_request_body(self):
        """Anthropic 分支: 带 web_search server tool."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload())
        AiClient(_anthropic_config(), transport).chat(
            MESSAGES, web_search=True)
        body = transport.requests[0][2]
        assert body["tools"] == [{"type": "web_search_20250305",
                                  "name": "web_search"}]
        assert body["max_tokens"] == 4096

    def test_anthropic_think_web_arbitration(self):
        """think 与 web_search 同开: 联网优先, 显式关思考(实测同发 500)."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload())
        AiClient(_anthropic_config(), transport).chat(
            MESSAGES, think=True, web_search=True)
        body = transport.requests[0][2]
        assert body["thinking"] == {"type": "disabled"}
        assert "tools" in body
        assert body["max_tokens"] == 4096   # 未放大到思考档

    def test_anthropic_nonstream_server_tool_blocks(self):
        """非流式: server_tool_use 块不进正文, 仅推断 web_searched."""
        transport = MemoryAiTransport()
        transport.add_json(payload={
            "type": "message", "role": "assistant", "model": "glm-5.3",
            "content": [
                {"type": "server_tool_use", "id": "srv1",
                 "name": "web_search", "input": {}},
                {"type": "web_search_tool_result", "tool_use_id": "srv1",
                 "content": []},
                {"type": "text", "text": "答"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 3}})
        reply = AiClient(_anthropic_config(), transport).chat(
            MESSAGES, web_search=True)
        assert reply.content == "答"
        assert reply.web_searched is True

    def test_anthropic_nonstream_no_search_flag(self):
        """纯 text 响应: web_searched 为 False."""
        transport = MemoryAiTransport()
        transport.add_json(payload=_anthropic_payload())
        reply = AiClient(_anthropic_config(), transport).chat(
            MESSAGES, web_search=True)
        assert reply.content == "答案"
        assert reply.web_searched is False

    def test_anthropic_stream_server_tool_events(self):
        """流式: content_block_start(server_tool_use) 推断, 只聚合文本."""
        transport = MemoryAiTransport()
        lines = []
        lines += _anth_event({"type": "message_start", "message": {
            "model": "glm-5.3", "usage": {"input_tokens": 5}}})
        lines += _anth_event({"type": "content_block_start", "index": 0,
                              "content_block": {"type": "server_tool_use",
                                                "id": "srv1",
                                                "name": "web_search"}})
        lines += _anth_event({
            "type": "content_block_delta", "index": 0,
            "delta": {"type": "input_json_delta",
                      "partial_json": '{"query": "头条"}'}})
        lines += _anth_event({"type": "content_block_start", "index": 1,
                              "content_block": {"type": "text", "text": ""}})
        lines += _anth_event({
            "type": "content_block_delta", "index": 1,
            "delta": {"type": "text_delta", "text": "答"}})
        lines += _anth_event({"type": "message_delta", "delta": {
            "stop_reason": "end_turn"}})
        lines.append("data: [DONE]")
        transport.add_stream(lines)
        pieces = []
        reply = AiClient(_anthropic_config(), transport).chat(
            MESSAGES, stream=True, web_search=True,
            on_delta=pieces.append)
        assert reply.content == "答"
        assert pieces == ["答"]
        assert reply.web_searched is True
