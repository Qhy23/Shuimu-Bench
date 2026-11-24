"""CampusActions 混入 (Controller 继承): 校园账户动作.

自 controller.py 分出 (2026-11-22, 文件超 1000 行, 与 learn/cloud/ai
动作混入同构): 登录/状态/登出/教学日历拉取. 门禁与会话存储 helper
(_campus_gate/_campus_store) 留在 controller 宿主 — learn_actions 同款
依赖方式, 且测试隔离的 monkeypatch 锚点在 controller 命名空间.
"""

import time
from datetime import timedelta

from shuimu.core.actions import ActionResult
from shuimu.core.campus import CampusClient, CampusError, perform_login
from shuimu.core.campus_calendar import (
    CalendarClient,
    CalendarError,
    parse_jxrl,
)
from shuimu.core.campus_net import CookieJar, TransportError
from shuimu.core.schedule import save_schedule


class CampusActions:
    """校园账户相关动作 (依赖宿主的 storage/plugins/会话路径与传输工厂)."""

    # ---- 校园 ----

    def campus_login(self, username: str, password: str,
                     ask_2fa=None) -> ActionResult:
        """登录校园统一认证并留痕(密码/验证码绝不入留痕与结果 detail).

        ask_2fa 交互语义见 core.campus.perform_login.
        """
        gate = self._campus_gate()
        if gate is not None:
            return gate
        username = str(username).strip()
        if not username:
            return ActionResult(False, "学号不能为空")
        outcome = perform_login(self._campus_store(),
                                self._campus_transport_factory,
                                username, password, ask_2fa=ask_2fa)
        status = "ok" if outcome.state == "success" else (
            "cancelled" if outcome.state == "cancelled" else "failed")
        detail = {"state": outcome.state}
        if outcome.profile is not None:
            detail["name"] = outcome.profile.name
            detail["username"] = outcome.profile.username
        self.storage.log_operation(
            "campus_login", status=status,
            params={"username": username}, detail=detail)
        return ActionResult(outcome.state == "success", outcome.message,
                            {"state": outcome.state,
                             "profile": outcome.profile,
                             "options": outcome.options})

    def campus_status(self, check: bool = False) -> ActionResult:
        """读会话状态; check=True 联网校验并刷新本人信息(只读不留痕).

        网络异常与失效区分: 网络异常保留会话仅提示; 失效提示重新登录.
        """
        store = self._campus_store()
        session = store.load()
        if session is None:
            return ActionResult(False, "未登录", {"state": "logged_out"})
        if not check:
            cached = session.get("profile") or {}
            message = f"已登录 {session.get('username', '')} " \
                      f"{cached.get('name', '')}".strip()
            return ActionResult(True, message, {"state": "cached",
                                                "session": session})
        gate = self._campus_gate()
        if gate is not None:
            return gate
        jar = CookieJar()
        jar.load(session.get("cookies") or {})
        client = CampusClient(self._campus_transport_factory(), jar,
                              store.fingerprint())
        try:
            profile = client.check_session(session.get("username", ""))
        except TransportError as exc:
            return ActionResult(False, f"暂时无法校验(网络异常): {exc}",
                                {"state": "network_error"})
        except CampusError as exc:
            # 协议层异常(如 XSRF 令牌拿不到/页面不可识别): 多为会话在
            # 服务端已失效但本地无法确认, 与网络异常同款处理 — 保留会话
            # 仅提示, 不冒泡成 GUI 裸 traceback (2026-11-23 用户实测反馈)
            return ActionResult(False, f"暂时无法校验(校园服务异常): {exc}",
                                {"state": "network_error"})
        if profile is None:
            return ActionResult(False, "会话已失效, 请重新登录",
                                {"state": "expired"})
        session["profile"] = {"username": profile.username,
                              "name": profile.name, "raw": profile.raw}
        session["checked_at"] = time.time()
        store.save(session)
        return ActionResult(True, f"会话有效: {profile.name}",
                            {"state": "valid", "profile": profile})

    def campus_logout(self) -> ActionResult:
        """清除本机会话(设备指纹保留), 留痕."""
        store = self._campus_store()
        existed = store.load() is not None
        store.clear_session()
        self.storage.log_operation("campus_logout", status="ok",
                                   detail={"had_session": existed})
        message = "已登出, 会话已清除" if existed else "本无会话"
        return ActionResult(True, message, {"had_session": existed})

    def campus_calendar_import(self) -> ActionResult:
        """从信息门户拉取个人教学日历, 替换 schedule 的 courses 段.

        与 import_courses (手动另存 HTML) 同语义: manual 与 todos 不动,
        联排自动合并; 学期范围由 config semester_start + week_count 推算,
        分块拉取(单块 21 天, 对齐参考实现的分组上限).
        """
        gate = self._campus_gate()
        if gate is not None:
            return gate
        start = self.semester_start()
        weeks = self.semester_week_count()
        if start is None or not weeks:
            return ActionResult(False,
                                "请先在 config.yaml 配置 semester_start"
                                " 与 week_count")
        store = self._campus_store()
        session = store.load()
        if session is None:
            return ActionResult(False, "未登录校园账号",
                                {"state": "logged_out"})
        jar = CookieJar()
        jar.load(session.get("cookies") or {})
        client = CalendarClient(self._campus_transport_factory(), jar)
        end = start + timedelta(days=weeks * 7 - 1)
        rows: list = []
        try:
            client.roam()
            chunk_start = start
            while chunk_start <= end:
                chunk_end = min(chunk_start + timedelta(days=20), end)
                rows.extend(client.fetch_range(chunk_start, chunk_end))
                chunk_start = chunk_end + timedelta(days=1)
        except CalendarError as exc:
            return ActionResult(False, str(exc))
        except TransportError as exc:
            return ActionResult(False, f"网络失败: {exc}")
        parsed = parse_jxrl(rows)
        data = self.schedule_snapshot()
        replaced = len(data.courses)
        data.courses = parsed.events
        try:
            save_schedule(self.schedule_path, data)
        except OSError as exc:
            return ActionResult(False, f"保存失败: {exc}")
        session["cookies"] = jar.as_dict()
        session["saved_at"] = time.time()
        store.save(session)
        detail = {"courses": len(parsed.events), "replaced": replaced,
                  "merged": parsed.merged, "fetched": len(rows)}
        self.storage.log_operation("campus_calendar_import",
                                   params={"semester_start": str(start),
                                           "week_count": weeks},
                                   detail=detail)
        message = (f"已拉取课程 {len(parsed.events)} 条"
                   f"(替换原 {replaced} 条")
        if parsed.merged:
            message += f", 联排合并 {parsed.merged} 条"
        if parsed.warnings:
            message += f", {len(parsed.warnings)} 行无法解析"
        message += ")"
        return ActionResult(True, message, detail)
