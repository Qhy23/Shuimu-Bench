"""云盘业务动作: Controller 的混入部分(门禁/浏览/挂载).

依赖宿主属性与方法: storage, plugins, _campus_transport_factory
(通用传输层工厂, 云盘匿名访问无需会话). 动作语义与留痕约定同
controller 本体: 浏览只读不留痕, 挂载登记资源并留痕.
"""

from shuimu.core.actions import ActionResult
from shuimu.core.campus_net import TransportError
from shuimu.core.cloud import (
    CloudClient,
    CloudError,
    parse_share_url,
    subdir_url,
)
from shuimu.core.cloud_sync import (
    DEFAULT_DEPTH,
    CloudMountPlan,
    clamp_depth,
    download_share_dir,
    mount_share,
    plan_share,
    register_mount,
)


class CloudActions:
    """云盘动作集合(由 Controller 继承)."""

    def _cloud_gate(self):
        """云盘插件门禁: 未启用/不可用时返回失败结果(零联网), 可用为 None."""
        record = self.plugins.get("cloud")
        if record is None:
            return ActionResult(False, "云盘插件未安装")
        if record.status == "broken":
            return ActionResult(False, f"云盘插件损坏: {record.error}")
        if record.status == "disabled":
            return ActionResult(False, "云盘插件未启用(需网络授权)")
        return None

    def cloud_browse(self, url: str, max_depth: int = DEFAULT_DEPTH,
                     on_progress=None) -> ActionResult:
        """浏览分享库: 列目录并按课程名匹配(只读, 不留痕).

        遍历 "未命中才下降" (见 cloud_sync.collect_candidates),
        on_progress(已扫描目录数) 逐层回调(GUI 进度提示用).
        """
        gate = self._cloud_gate()
        if gate is not None:
            return gate
        try:
            ref = parse_share_url(url)
        except CloudError as exc:
            return ActionResult(False, str(exc))
        client = CloudClient(self._campus_transport_factory())
        try:
            outcome = plan_share(self.storage, client, ref.url,
                                 clamp_depth(max_depth),
                                 on_progress=on_progress,
                                 catalog=self._catalog_names())
        except TransportError as exc:
            return ActionResult(False, f"暂时无法访问(网络异常): {exc}",
                                {"state": "network_error"})
        except CloudError as exc:
            return ActionResult(False, str(exc), {"state": "cloud_error"})
        detail = {
            "share": outcome.share_title,
            "token": outcome.share.token,
            "path": outcome.share.path,
            "url": outcome.share.url,
            "mounts": [{"path": m.path, "name": m.name, "url": m.url,
                        "course_id": m.course_id,
                        "course_name": m.course_name}
                       for m in outcome.mounts],
            "recognized": [{"path": r.path, "name": r.name}
                           for r in outcome.recognized],
            "unmatched": list(outcome.unmatched),
        }
        return ActionResult(True, outcome.summary(), detail)

    def cloud_mount(self, url: str, max_depth: int = DEFAULT_DEPTH,
                    on_progress=None) -> ActionResult:
        """挂载分享库: 匹配目录登记为课程链接资源, 留痕."""
        gate = self._cloud_gate()
        if gate is not None:
            return gate
        try:
            ref = parse_share_url(url)
        except CloudError as exc:
            return ActionResult(False, str(exc))
        client = CloudClient(self._campus_transport_factory())
        try:
            outcome = mount_share(self.storage, client, ref.url,
                                  clamp_depth(max_depth),
                                  on_progress=on_progress)
        except TransportError as exc:
            return ActionResult(False, f"暂时无法访问(网络异常): {exc}",
                                {"state": "network_error"})
        except CloudError as exc:
            return ActionResult(False, str(exc), {"state": "cloud_error"})
        detail = {
            "share": outcome.share_title,
            "token": outcome.share.token,
            "depth": clamp_depth(max_depth),
            "mounted": [{"course": c, "dir": d, "url": u, "resource_id": r}
                        for c, d, u, r in outcome.mounted],
            "skipped": [list(item) for item in outcome.skipped],
            "unmatched": list(outcome.unmatched),
        }
        self.storage.log_operation(
            "cloud_mount", params={"url": outcome.share.url,
                                   "depth": clamp_depth(max_depth)},
            detail=detail)
        return ActionResult(True, outcome.summary(), detail)

    def cloud_mount_one(self, url: str, path: str, course_id=None,
                        max_depth: int = DEFAULT_DEPTH) -> ActionResult:
        """挂载分享库中的单个目录 (2026-11-24 todo#5 右键单独挂载).

        course_id 缺省: 重新浏览定位该 path 的匹配目录再登记(不信任
        界面缓存的匹配结果, 与整库挂载同款零假设), 未匹配到课程则失败.
        显式给定 (2026-11-27): 手动挂载 -- 目录改为挂到指定课程
        (未匹配目录也可挂, 须为本次浏览所见), 课程须存在.
        幂等: 已挂载转跳过提示. 留痕与整库挂载同 action, params 记
        single=path 以区分, 手动挂载加 course_id.
        """
        gate = self._cloud_gate()
        if gate is not None:
            return gate
        try:
            ref = parse_share_url(url)
        except CloudError as exc:
            return ActionResult(False, str(exc))
        client = CloudClient(self._campus_transport_factory())
        try:
            planned = plan_share(self.storage, client, ref.url,
                                 clamp_depth(max_depth),
                                 catalog=self._catalog_names())
        except TransportError as exc:
            return ActionResult(False, f"暂时无法访问(网络异常): {exc}",
                                {"state": "network_error"})
        except CloudError as exc:
            return ActionResult(False, str(exc), {"state": "cloud_error"})
        plan = next((item for item in planned.mounts
                     if item.path == path), None)
        if course_id is not None:
            courses = {row["id"]: row["name"]
                       for row in self.storage.list_courses()}
            if course_id not in courses:
                return ActionResult(False, f"课程不存在: {course_id}")
            if plan is None and path not in planned.unmatched and \
                    path not in [r.path for r in planned.recognized]:
                return ActionResult(
                    False, f"浏览结果中没有该目录: {path or '(根)'}")
            plan = CloudMountPlan(
                path=path,
                name=(path or "").rstrip("/").rsplit("/", 1)[-1]
                or planned.share_title or "分享根目录",
                url=subdir_url(planned.share.token, path),
                course_id=course_id, course_name=courses[course_id])
        if plan is None:
            return ActionResult(False,
                                f"目录未匹配到本地课程: {path or '(根)'}")
        rid, skipped = register_mount(self.storage, plan)
        detail = {
            "share": planned.share_title,
            "token": planned.share.token,
            "depth": clamp_depth(max_depth),
            "mounted": [] if skipped else
                [{"course": plan.course_name, "dir": plan.name,
                  "url": plan.url, "resource_id": rid}],
            "skipped": [[plan.course_name, plan.name]] if skipped else [],
            "recognized": [{"path": r.path, "name": r.name}
                           for r in planned.recognized],
            "unmatched": list(planned.unmatched),
        }
        params = {"url": planned.share.url,
                  "depth": clamp_depth(max_depth), "single": path}
        if course_id is not None:
            params["course_id"] = course_id
        self.storage.log_operation("cloud_mount", params=params,
                                   detail=detail)
        message = f"已挂载过: {plan.name} -> {plan.course_name}" if skipped \
            else f"已挂载 {plan.name} -> {plan.course_name}"
        return ActionResult(True, message, detail)

    def cloud_download(self, url: str, path: str, out_dir: str = None,
                       on_progress=None) -> ActionResult:
        """下载分享库中的一个目录到本地, 按结构落盘 (2026-11-24 todo#6).

        path 语义同 cloud_mount_one(重新浏览定位, 须匹配到课程);
        out_dir 缺省取该课程的真实文件目录. 改版服务端无目录整树
        zip, 走 dirents 遍历 + 逐文件下载(已存在且同大小跳过, 重名
        加 _1 不覆盖), on_progress(index, total, name) 逐文件回调;
        不动既有索引(挂载的链接资源仍有效). 留痕 action=cloud_download.
        """
        gate = self._cloud_gate()
        if gate is not None:
            return gate
        try:
            ref = parse_share_url(url)
        except CloudError as exc:
            return ActionResult(False, str(exc))
        client = CloudClient(self._campus_transport_factory())
        try:
            planned = plan_share(self.storage, client, ref.url,
                                 catalog=self._catalog_names())
        except TransportError as exc:
            return ActionResult(False, f"暂时无法访问(网络异常): {exc}",
                                {"state": "network_error"})
        except CloudError as exc:
            return ActionResult(False, str(exc), {"state": "cloud_error"})
        plan = next((item for item in planned.mounts
                     if item.path == path), None)
        if plan is None:
            return ActionResult(False,
                                f"目录未匹配到本地课程: {path or '(根)'}")
        if out_dir is None:
            out_dir = self.course_real_dir(plan.course_id)
            if not out_dir:
                return ActionResult(
                    False,
                    f"课程 {plan.course_name} 没有真实文件目录, 请指定"
                    "下载目录或在课程右键设置文件目录")
        try:
            stats = download_share_dir(client, ref.token, path, out_dir,
                                       on_progress=on_progress)
        except TransportError as exc:
            return ActionResult(False, f"暂时无法下载(网络异常): {exc}",
                                {"state": "network_error"})
        except CloudError as exc:
            return ActionResult(False, str(exc), {"state": "cloud_error"})
        except OSError as exc:
            return ActionResult(False, f"下载落盘失败: {exc}")
        detail = {"share": planned.share_title, "path": path,
                  "out_dir": out_dir, **stats}
        self.storage.log_operation(
            "cloud_download",
            params={"url": planned.share.url, "path": path},
            path_snapshot=out_dir, detail=detail)
        message = (f"已下载 {plan.name} 到 {out_dir}: "
                   f"{stats['files']} 个文件 {stats['folders']} 个文件夹")
        if stats["skipped"]:
            message += f"(已存在跳过 {stats['skipped']})"
        if stats["renamed"]:
            message += f"(重名改名 {stats['renamed']})"
        return ActionResult(True, message, detail)
