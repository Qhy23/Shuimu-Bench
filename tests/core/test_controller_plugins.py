"""controller.py 插件动作测试: 运行留痕/权限门禁/启用状态/框架扩展语义.

自 test_controller.py 分出 (2026-11-21, hwcheck 移出发现后测试合成插件化,
文件超 1000 行按分域变体拆分). 框架测试小白鼠为合成的 demo 检查插件.
"""

import json

import pytest

from shuimu.core.controller import Controller
from shuimu.core.storage import Storage
from tests.plugin_util import make_plugin_dir


def make_external_plugin(ext, dirname, *, manifest=None, body=None):
    """在外部插件目录造一个测试插件(缺省返回空报告)."""
    return make_plugin_dir(
        ext, dirname, manifest=manifest,
        body=body or ("from shuimu.core.pluginapi import make_report\n"
                      "def run(job):\n"
                      "    return make_report([], summary='done')\n"))


# 演示检查插件: 目录含 report.pdf 报 ok, 缺失报 error (hwcheck 移出
# 发现后的框架测试替身, 语义对标原"必交文件"检查)
DEMO_CHECK_BODY = (
    "import os\n"
    "from shuimu.core.pluginapi import finding, make_report\n"
    "\n"
    "\n"
    "def run(job):\n"
    "    root = job.targets[0] if job.targets else ''\n"
    "    if os.path.exists(os.path.join(root, 'report.pdf')):\n"
    "        return make_report([finding('ok', 'required_files',\n"
    "                                    '找到 report.pdf')])\n"
    "    return make_report([finding('error', 'required_files',\n"
    "                                '缺少必交文件 report.pdf')])\n"
)


def make_demo_plugin(ext):
    """造演示检查插件(id=demo, applies_to=[dir], read)."""
    return make_external_plugin(
        ext, "demo", manifest={"name": "演示检查", "applies_to": ["dir"]},
        body=DEMO_CHECK_BODY)


# 上下文回显插件: 把 job.context 排序后写进 finding.title
CONTEXT_ECHO_BODY = (
    "from shuimu.core.pluginapi import finding, make_report\n"
    "\n"
    "\n"
    "def run(job):\n"
    "    ctx = ';'.join(f'{k}={v}' for k, v in sorted(job.context.items()))\n"
    "    return make_report([finding('ok', 'context', ctx or '(空)')])\n"
)


def make_echo_plugin(ext):
    """造上下文回显插件(id=echo, applies_to=[app])."""
    return make_external_plugin(ext, "echo", manifest={"applies_to": ["app"]},
                                body=CONTEXT_ECHO_BODY)


@pytest.fixture()
def ctl_ext(tmp_path, monkeypatch):
    """带外部插件目录的 controller: 返回 (controller, 外部目录)."""
    monkeypatch.setattr("shuimu.core.controller.template_links_path",
                        lambda: str(tmp_path / "no-such-links-template.yaml"))
    ext = tmp_path / "ext"
    ext.mkdir()
    storage = Storage(str(tmp_path / "ctl.db"))
    yield Controller(storage, schedule_path=str(tmp_path / "s.yaml"),
                     links_path=str(tmp_path / "links.yaml"),
                     plugins_state_path=str(tmp_path / "plugins.yaml"),
                     external_plugins_dir=str(ext)), ext
    storage.close()


class TestPluginActions:
    """插件动作: 运行留痕, 权限门禁与启用状态.

    hwcheck 移出发现后 (2026-11-21), 原以它为小白鼠的用例改用
    合成的 demo 检查插件 (ctl_ext 注入外部目录).
    """

    def test_run_plugin_logs_operation(self, ctl_ext, tmp_path):
        """成功运行留痕 action=plugin:demo, params/detail 可 JSON 还原."""
        ctl, ext = ctl_ext
        make_demo_plugin(ext)
        (tmp_path / "report.pdf").write_bytes(b"%PDF-1.4")
        result = ctl.run_plugin("demo", [str(tmp_path)])
        assert result.ok
        assert isinstance(result.detail["report"].summary, str)
        assert result.detail["op_id"] > 0
        row = ctl.storage.list_operations(1)[0]
        assert row["action"] == "plugin:demo"
        assert row["status"] == "ok"
        assert json.loads(row["params"])["targets"] == [str(tmp_path)]
        detail = json.loads(row["detail"])
        assert detail["counts"]["ok"] >= 1

    def test_findings_not_ok_but_status_ok(self, ctl_ext, tmp_path):
        """检查发现问题: 留痕 status=ok 而 ActionResult.ok=False."""
        ctl, ext = ctl_ext
        make_demo_plugin(ext)
        result = ctl.run_plugin("demo", [str(tmp_path)])   # 空目录缺 PDF
        assert not result.ok
        assert ctl.storage.list_operations(1)[0]["status"] == "ok"

    def test_unknown_plugin_rejected_no_log(self, ctl_ext, tmp_path):
        """未知插件拒绝且不留痕."""
        ctl, _ext = ctl_ext
        before = len(ctl.storage.list_operations(200))
        result = ctl.run_plugin("ghost", [str(tmp_path)])
        assert not result.ok
        assert len(ctl.storage.list_operations(200)) == before

    def test_param_error_rejected_no_log(self, ctl_ext, tmp_path):
        """参数校验失败拒绝且不留痕."""
        ctl, ext = ctl_ext
        make_demo_plugin(ext)
        (tmp_path / "report.pdf").write_bytes(b"%PDF-1.4")
        result = ctl.run_plugin("demo", [str(tmp_path)], {"ghost": 1})
        assert not result.ok
        assert "参数错误" in result.message

    def test_kind_mismatch_rejected(self, ctl_ext, tmp_path):
        """目标类型不在 applies_to 内拒绝."""
        ctl, ext = ctl_ext
        make_demo_plugin(ext)
        target = tmp_path / "a.txt"
        target.write_text("x", encoding="utf-8")
        result = ctl.run_plugin("demo", [str(target)])
        assert not result.ok
        assert "不适用" in result.message

    def test_disable_enable_roundtrip(self, ctl_ext, tmp_path):
        """禁用后运行被拒, 启用恢复, 状态切换留痕."""
        ctl, ext = ctl_ext
        make_demo_plugin(ext)
        (tmp_path / "report.pdf").write_bytes(b"%PDF-1.4")
        ctl.set_plugin_enabled("demo", False)
        result = ctl.run_plugin("demo", [str(tmp_path)])
        assert not result.ok
        assert "已禁用" in result.message
        assert ctl.set_plugin_enabled("demo", True).ok
        assert ctl.run_plugin("demo", [str(tmp_path)]).ok
        actions = [r["action"] for r in ctl.storage.list_operations(200)]
        assert "plugin_disable" in actions
        assert "plugin_enable" in actions

    def test_cancel_plugin_logs_cancelled(self, ctl_ext, tmp_path):
        """取消留痕 status=cancelled."""
        ctl, ext = ctl_ext
        make_demo_plugin(ext)
        ctl.cancel_plugin("demo", [str(tmp_path)])
        row = ctl.storage.list_operations(1)[0]
        assert row["action"] == "plugin:demo"
        assert row["status"] == "cancelled"

    def test_write_plugin_confirm_gate(self, ctl_ext, tmp_path):
        """write 插件: 拒绝确认留痕 cancelled, 同意后运行成功."""
        ctl, ext = ctl_ext
        make_external_plugin(ext, "writer",
                             manifest={"permissions": ["write"]})
        denied = ctl.run_plugin("writer", [str(tmp_path)],
                                confirm=lambda m: False)
        assert not denied.ok
        assert "已取消" in denied.message
        assert ctl.storage.list_operations(1)[0]["status"] == "cancelled"
        allowed = ctl.run_plugin("writer", [str(tmp_path)],
                                 confirm=lambda m: True)
        assert allowed.ok
        assert ctl.storage.list_operations(1)[0]["status"] == "ok"

    def test_write_plugin_without_confirm_cancelled(self, ctl_ext, tmp_path):
        """write 插件未提供 confirm 回调视为取消."""
        ctl, ext = ctl_ext
        make_external_plugin(ext, "writer",
                             manifest={"permissions": ["write"]})
        result = ctl.run_plugin("writer", [str(tmp_path)])
        assert not result.ok
        assert ctl.storage.list_operations(1)[0]["status"] == "cancelled"

    def test_broken_run_logs_failed(self, ctl_ext, tmp_path):
        """入口 run 抛异常: 留痕 failed, 宿主不崩."""
        ctl, ext = ctl_ext
        make_external_plugin(
            ext, "badrun",
            body="def run(job):\n    raise ZeroDivisionError('x')\n")
        result = ctl.run_plugin("badrun", [str(tmp_path)])
        assert not result.ok
        assert "运行失败" in result.message
        assert ctl.storage.list_operations(1)[0]["status"] == "failed"


class TestPluginFrameworkExtensions:
    """框架扩展语义: network 启用确认, app 目标, secret 留痕剔除."""

    def test_network_enable_confirm_gate(self, ctl_ext):
        """network 插件启用: 拒确认留痕 cancelled, 同意后可用."""
        ctl, ext = ctl_ext
        make_external_plugin(ext, "nettool",
                             manifest={"permissions": ["network"]})
        denied = ctl.set_plugin_enabled("nettool", True,
                                        confirm=lambda m: False)
        assert not denied.ok
        assert "已取消" in denied.message
        row = ctl.storage.list_operations(1)[0]
        assert row["action"] == "plugin_enable"
        assert row["status"] == "cancelled"
        assert ctl.plugins.get("nettool").status == "disabled"
        allowed = ctl.set_plugin_enabled("nettool", True,
                                         confirm=lambda m: True)
        assert allowed.ok
        assert ctl.plugins.get("nettool").status == "ok"

    def test_run_plugin_empty_targets_app_kind(self, ctl_ext):
        """app 类型插件无需目标即可运行."""
        ctl, ext = ctl_ext
        make_external_plugin(ext, "apptool", manifest={"applies_to": ["app"]})
        result = ctl.run_plugin("apptool", [])
        assert result.ok
        row = ctl.storage.list_operations(1)[0]
        assert row["action"] == "plugin:apptool"
        assert row["path_snapshot"] == "apptool"

    def test_run_plugin_empty_targets_rejected_without_app(self, ctl_ext):
        """非 app 插件空目标拒绝且不留痕."""
        ctl, ext = ctl_ext
        make_demo_plugin(ext)
        before = len(ctl.storage.list_operations(200))
        result = ctl.run_plugin("demo", [])
        assert not result.ok
        assert len(ctl.storage.list_operations(200)) == before

    def test_run_plugin_secret_not_logged(self, ctl_ext):
        """secret 参数值不入留痕, 只记参数名清单."""
        ctl, ext = ctl_ext
        make_external_plugin(ext, "sectool", manifest={
            "applies_to": ["app"],
            "params": [
                {"name": "username", "type": "str", "label": "学号"},
                {"name": "password", "type": "secret", "label": "密码",
                 "required": True},
            ]},
            body=("from shuimu.core.pluginapi import make_report\n"
                  "def run(job):\n"
                  "    assert job.params['password'] == 'hunter2'\n"
                  "    return make_report([], summary='done')\n"))
        result = ctl.run_plugin("sectool", [],
                                {"username": "20231234567",
                                 "password": "hunter2"})
        assert result.ok
        row = ctl.storage.list_operations(1)[0]
        raw = f"{row['params']}{row['detail']}"
        assert "hunter2" not in raw
        params = json.loads(row["params"])
        assert params["username"] == "20231234567"
        assert params["secret_params"] == ["password"]


class TestPluginContext:
    """PluginJob 课程上下文注入 (2026-11-21)."""

    def test_context_passed_to_job_and_log(self, ctl_ext):
        """合法上下文键透传 job.context 并入留痕 params."""
        ctl, ext = ctl_ext
        make_echo_plugin(ext)
        cid = ctl.storage.add_course("AI 编程")
        result = ctl.run_plugin(
            "echo", [], context={"course_id": cid, "course_name": "AI 编程"})
        assert result.ok
        title = result.detail["report"].findings[0].title
        assert title == f"course_id={cid};course_name=AI 编程"
        row = ctl.storage.list_operations(1)[0]
        assert json.loads(row["params"])["context"] == {
            "course_id": cid, "course_name": "AI 编程"}

    def test_context_unknown_keys_dropped(self, ctl_ext):
        """未知名/类型不符剔除; bool 虽是 int 子类也不冒充 course_id."""
        ctl, ext = ctl_ext
        make_echo_plugin(ext)
        result = ctl.run_plugin(
            "echo", [], context={"course_id": True, "course_name": "x",
                                 "evil": "dropme"})
        assert result.ok
        assert result.detail["report"].findings[0].title == "course_name=x"

    def test_context_absent_empty(self, ctl_ext):
        """不传上下文时 job.context 为空且留痕无 context 键."""
        ctl, ext = ctl_ext
        make_echo_plugin(ext)
        result = ctl.run_plugin("echo", [])
        assert result.ok
        assert result.detail["report"].findings[0].title == "(空)"
        assert "context" not in json.loads(
            ctl.storage.list_operations(1)[0]["params"])
