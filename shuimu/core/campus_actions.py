"""CampusActions 混入 (Controller 继承): 校园账户动作.

自 controller.py 分出 (2026-11-22, 文件超 1000 行, 与 learn/cloud/ai
动作混入同构): 登录/状态/登出/教学日历拉取/课程名录刷新. 门禁与会话
存储 helper (_campus_gate/_campus_store) 留在 controller 宿主 —
learn_actions 同款依赖方式, 且测试隔离的 monkeypatch 锚点在
controller 命名空间.
"""

import time
from datetime import timedelta

from shuimu.core.actions import ActionResult
from shuimu.core import campus_catalog
from shuimu.core.campus import CampusClient, CampusError, perform_login
from shuimu.core.campus_calendar import (
    CalendarClient,
    CalendarError,
    parse_jxrl,
)
from shuimu.core.campus_catalog import (
    CatalogClient,
    CatalogError,
    load_catalog_names,
)
from shuimu.core.campus_net import CookieJar, TransportError
from shuimu.core.paths import default_course_catalog_path


class CampusActions:
    """校园账户相关动作 (依赖宿主的 storage/plugins/会话路径与传输工厂)."""

    # 名录名字集缓存 (None=未加载; 类属性默认, 刷新动作实例级置 None)
    _catalog_names_cache = None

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
        replaced = self.replace_schedule_courses(parsed)
        if replaced < 0:
            return ActionResult(False, "保存失败")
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

    # ---- 课程名录 (2026-11-28, 云盘目录识别用) ----

    def _course_catalog_path(self) -> str:
        """课程名录缓存路径(宿主可注入; 默认经 paths 分发).

        default_course_catalog_path 的调用点在本模块命名空间 — 测试
        隔离 monkeypatch 锚点为 shuimu.core.campus_actions.
        """
        return self._catalog_path or default_course_catalog_path()

    def _catalog_names(self):
        """课程名录名字集(惰性缓存; 无缓存文件返回 None).

        云盘目录识别用 (cloud_actions 注入 plan_share); 名录刷新动作
        置空缓存重载.
        """
        if self._catalog_names_cache is None:
            self._catalog_names_cache = \
                load_catalog_names(self._course_catalog_path())
        return self._catalog_names_cache or None

    def campus_catalog_status(self) -> ActionResult:
        """只读: 课程名录缓存的学期与条数 (零联网不留痕)."""
        catalog = campus_catalog.load_catalog(self._course_catalog_path())
        if catalog is None:
            return ActionResult(
                True, "课程名录未生成; 刷新后云盘可识别未建课程的目录",
                {"semesters": {}})
        semesters = {name: {
            "courses": len((section or {}).get("courses") or []),
            "fetched": (section or {}).get("fetched", 0)}
            for name, section in (catalog.get("semesters") or {}).items()}
        total = sum(item["courses"] for item in semesters.values())
        refreshed = catalog.get("refreshed_at") or ""
        detail = {"semesters": semesters, "total": total,
                  "refreshed_at": refreshed}
        parts = ", ".join(f"{name} {item['courses']} 门"
                          for name, item in sorted(semesters.items()))
        message = f"课程名录: {parts}(共 {total} 门)" if parts else \
            "课程名录为空"
        return ActionResult(True, message, detail)

    def campus_catalog_refresh(self, semesters=None,
                               on_page=None) -> ActionResult:
        """拉取全校开课名录并入缓存, 留痕 action=catalog_import.

        semesters 为学期代码列表 (YYYY-YYYY-[123]), 缺省取最近一组
        可用学期 (当前 + 往前共 4 个, 覆盖最近的秋/春/夏; 服务端
        已清档或未发布的学期拉到空结果自动跳过, 2026-11-28 实测
        保留窗口约一年); 显式指定时空结果同样跳过不落缓存.
        重复刷新整体替换该学期段 (按课程名去重存储). on_page(学期,
        当前页, 总页数) 每页回调 (GUI 进度用). 拉取走 campus 插件
        的显式授权联网, 读取纯本地 (核心零网络不破).
        """
        gate = self._campus_gate()
        if gate is not None:
            return gate
        wanted = [str(item).strip() for item in semesters] if semesters \
            else campus_catalog.recent_semesters()
        wanted = [item for item in wanted if item]
        bad = [item for item in wanted
               if not campus_catalog.valid_semester(item)]
        if bad:
            return ActionResult(
                False, "学期代码形态应为 YYYY-YYYY-[123]: "
                       + ", ".join(bad))
        store = self._campus_store()
        session = store.load()
        if session is None:
            return ActionResult(False, "未登录校园账号",
                                {"state": "logged_out"})
        jar = CookieJar()
        jar.load(session.get("cookies") or {})
        client = CatalogClient(self._campus_transport_factory(), jar)
        catalog = campus_catalog.load_catalog(self._course_catalog_path()) \
            or {"semesters": {}}
        detail = {"semesters": {}, "skipped_empty": [],
                  "path": self._course_catalog_path()}
        try:
            for semester in wanted:
                rows, stats = client.fetch_semester(
                    semester,
                    on_page=(lambda page, pages, sem=semester:
                             on_page(sem, page, pages))
                    if on_page is not None else None)
                if not rows:
                    # 服务端无数据 (往年清档/未发布): 跳过, 既有缓存段保留
                    detail["skipped_empty"].append(semester)
                    continue
                campus_catalog.merge_semester(catalog, semester, rows)
                detail["semesters"][semester] = {
                    "fetched": len(rows), "pages": stats.get("pages", 0),
                    "courses": len(
                        catalog["semesters"][semester]["courses"])}
        except CatalogError as exc:
            return ActionResult(False, str(exc),
                                {"state": "campus_error"})
        except TransportError as exc:
            return ActionResult(False, f"网络失败: {exc}",
                                {"state": "network_error"})
        catalog["refreshed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        try:
            campus_catalog.save_catalog(self._course_catalog_path(),
                                        catalog)
        except OSError as exc:
            return ActionResult(False, f"保存失败: {exc}")
        session["cookies"] = jar.as_dict()
        session["saved_at"] = time.time()
        store.save(session)
        self._catalog_names_cache = None   # 下次浏览重载名录
        self.storage.log_operation("catalog_import",
                                   params={"semesters": wanted},
                                   detail=detail)
        parts = ", ".join(
            f"{name} {item['courses']} 门"
            for name, item in detail["semesters"].items()) or "无新数据"
        message = f"课程名录已更新: {parts}"
        if detail["skipped_empty"]:
            message += ("(无数据跳过: "
                        + ", ".join(detail["skipped_empty"]) + ")")
        return ActionResult(True, message, detail)
