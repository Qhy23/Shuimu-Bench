"""虚拟文件夹与目录导入动作: Controller 的混入层.

左栏索引/链接资源管理器的业务面 (2026-11-16~17): 文件夹层级仅存在于
folders 表, 与磁盘目录无关; 目录导入是把磁盘结构瞬时快照为虚拟文件夹
层级 + 文件索引, 不建目录索引. 对齐 learn_actions/cloud_actions 的
"动作沉 core, 界面归插件/主窗口"分层. 课程真实文件目录的查询/修改也
在此 (2026-11-24 自 controller 挪入避免超行数; 下载默认地址消费见
learn_actions).
"""

import os

from shuimu.core.actions import ActionResult


class FolderActions:
    """文件夹 CRUD/移动与目录导入动作, 经 Controller 混入."""

    def set_course_real_dir(self, course_id: int,
                            real_dir: str) -> ActionResult:
        """修改课程真实文件目录(须为现有目录; 下载默认地址随之改变)."""
        course = self.storage.get_course(course_id)
        if course is None:
            return ActionResult(False, f"课程不存在: #{course_id}")
        real_dir = (real_dir or "").strip()
        if not os.path.isdir(real_dir):
            return ActionResult(False, f"目录不存在: {real_dir}")
        self.storage.set_course_real_dir(course_id, real_dir)
        self.storage.log_operation(
            "set_course_real_dir", path_snapshot=course["name"],
            detail={"real_dir": real_dir})
        return ActionResult(True, f"已设 {course['name']} 文件目录: {real_dir}",
                            {"real_dir": real_dir})

    def course_real_dir(self, course_id: int) -> str:
        """课程真实文件目录(未设/课程不存在返回 "")."""
        course = self.storage.get_course(course_id)
        return course["real_dir"] if course is not None else ""

    def import_directory(self, course_id: int, path: str,
                         folder_id: int = None,
                         as_root: bool = False) -> ActionResult:
        """把磁盘目录导入为虚拟文件夹层级 + 文件索引(不建目录索引).

        缺省在落点(课程根或 folder_id)下建一个以目录名命名的虚拟文件
        夹包裹内容; as_root=True 时不建这层同名文件夹, 目录内容直接
        落在课程根 — 建课导入用, 课程自身即该目录 (2026-11-24 用户
        指定: 挂载后课程为根, 不再嵌同名目录). 子目录递归建文件夹,
        文件登记为所在层文件夹的索引条目; 同课程已登记的文件跳过.
        只取导入瞬间的磁盘结构, 之后左栏文件夹与磁盘目录不再关联.

        整个导入在 storage.transaction() 单事务内 (2026-12-04 新问题10):
        万级文件逐条 commit 每次都 fsync, GUI 线程实测阻塞 11.6s;
        单事务降为毫秒级, 且中途异常整体回滚, 与"单条留痕"原子一致.
        """
        if not os.path.isdir(path):
            return ActionResult(False, f"不是目录: {path}")
        if self.storage.get_course(course_id) is None:
            return ActionResult(False, f"课程不存在: #{course_id}")
        if folder_id is not None:
            folder = self.storage.get_folder(folder_id)
            if folder is None or folder["course_id"] != course_id:
                return ActionResult(False, f"目标文件夹不可用: #{folder_id}")
        name = os.path.basename(os.path.abspath(path))
        # 该课程已登记路径集合: 一次查出, 导入中增量维护, 免逐文件查库
        known = {row["path_or_url"] for row in
                 self.storage.list_resources(course_id)}
        stats = {"folders": 0, "files": 0, "skipped": 0}
        try:
            with self.storage.transaction():
                if as_root:
                    root_fid = folder_id
                else:
                    root_fid = self.storage.add_folder(course_id, folder_id,
                                                       name)
                    stats["folders"] += 1          # 计入顶层文件夹本身
                self._import_children(course_id, root_fid, path, known, stats)
                self.storage.log_operation(
                    "import_directory",
                    params={"path": path, "folder_id": folder_id,
                            "as_root": as_root},
                    path_snapshot=path,
                    detail=dict(stats, root_folder=root_fid))
        except ValueError as exc:
            return ActionResult(False, str(exc))
        message = (f"已导入目录 {name}: {stats['folders']} 个文件夹, "
                   f"{stats['files']} 个文件")
        if stats["skipped"]:
            message += f"(跳过已登记 {stats['skipped']})"
        return ActionResult(True, message, {"folder_id": root_fid, **stats})

    def _import_children(self, course_id: int, folder_id: int, path: str,
                         known: set, stats: dict) -> None:
        """递归导入一层目录: 子目录建文件夹, 文件登记索引(重复跳过).

        单项失败(权限/损坏等)跳过不拖垮整目录. stats 与 known 由上层
        持有原地累积/维护; 文件路径统一 abspath 后与 known 比对
        (登记侧本就存绝对路径, 相对路径入参同样正确去重).
        """
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_dir():
                    sub = self.storage.add_folder(course_id, folder_id,
                                                  entry.name)
                    stats["folders"] += 1
                    self._import_children(course_id, sub, entry.path,
                                          known, stats)
                elif entry.is_file():
                    abs_path = os.path.abspath(entry.path)
                    if abs_path in known:
                        stats["skipped"] += 1
                        continue
                    stat = entry.stat()   # 复用 scandir 元数据, 免二次 stat
                    self.storage.add_resource(
                        course_id, "file", abs_path, folder_id=folder_id,
                        size=stat.st_size, mtime=stat.st_mtime)
                    known.add(abs_path)
                    stats["files"] += 1
            except (ValueError, OSError):
                continue

    def folder_create(self, course_id: int, parent_id,
                      name: str) -> ActionResult:
        """新建虚拟文件夹(parent_id None=课程根), 同名兄弟拒绝."""
        name = name.strip()
        if not name:
            return ActionResult(False, "名称不能为空")
        if self.storage.get_course(course_id) is None:
            return ActionResult(False, f"课程不存在: #{course_id}")
        try:
            fid = self.storage.add_folder(course_id, parent_id, name)
        except ValueError as exc:
            return ActionResult(False, str(exc))
        self.storage.log_operation("folder_create",
                                   params={"name": name,
                                           "parent_id": parent_id},
                                   path_snapshot=name)
        return ActionResult(True, f"已新建文件夹 {name}",
                            {"folder_id": fid})

    def folder_rename(self, folder_id: int, name: str) -> ActionResult:
        """文件夹改名(仅索引层, 不动磁盘)."""
        folder = self.storage.get_folder(folder_id)
        if folder is None:
            return ActionResult(False, f"文件夹不存在: #{folder_id}")
        name = name.strip()
        if not name:
            return ActionResult(False, "名称不能为空")
        if name == folder["name"]:
            return ActionResult(False, "名称未变化")
        siblings = self.storage.list_folders(folder["course_id"])
        if any(f["name"] == name and f["parent_id"] == folder["parent_id"]
               and f["id"] != folder_id for f in siblings):
            return ActionResult(False, f"同级已有同名文件夹: {name}")
        self.storage.folder_rename(folder_id, name)
        self.storage.log_operation("folder_rename",
                                   params={"name": name},
                                   path_snapshot=folder["name"])
        return ActionResult(True,
                            f"已重命名文件夹 {folder['name']} -> {name}")

    def folder_delete(self, folder_id: int,
                      cascade: bool = False) -> ActionResult:
        """删除虚拟文件夹; cascade=True 连同子孙文件夹与其中索引一并移除.

        两种模式都只动索引, 磁盘文件不受影响.
        """
        folder = self.storage.get_folder(folder_id)
        if folder is None:
            return ActionResult(False, f"文件夹不存在: #{folder_id}")
        children = self.storage.count_folder_children(folder_id)
        if children and not cascade:
            return ActionResult(
                False, f"文件夹非空(含 {children} 项), 请先移走条目"
                       "或选择\"全部移除并删除\"")
        descendants = self.storage.folder_descendants(folder_id)
        removed = 0
        if cascade:
            removed = self.storage.remove_resources_in_folders(descendants)
        self.storage.folder_delete_tree(folder_id)
        sub_folders = len(descendants) - 1
        self.storage.log_operation(
            "folder_delete", path_snapshot=folder["name"],
            detail={"cascade": cascade, "removed_resources": removed,
                    "removed_folders": sub_folders})
        message = f"已删除文件夹 {folder['name']}"
        if removed or sub_folders:
            message += (f"(级联移除 {removed} 条索引"
                        + (f", {sub_folders} 个子文件夹" if sub_folders else "")
                        + ")")
        return ActionResult(True, message,
                            {"removed_resources": removed,
                             "removed_folders": sub_folders})

    def folder_move(self, folder_id: int, parent_id) -> ActionResult:
        """移动文件夹到另一文件夹下(None=课程根), 含环检测."""
        folder = self.storage.get_folder(folder_id)
        if folder is None:
            return ActionResult(False, f"文件夹不存在: #{folder_id}")
        if parent_id == folder["parent_id"]:
            return ActionResult(False, "已在目标位置")
        if parent_id == folder_id:
            return ActionResult(False, "不能移入自身")
        if parent_id is not None:
            parent = self.storage.get_folder(parent_id)
            if parent is None:
                return ActionResult(False, f"目标文件夹不存在: #{parent_id}")
            if parent["course_id"] != folder["course_id"]:
                return ActionResult(False, "目标文件夹不属于该课程")
            if parent_id in self.storage.folder_descendants(folder_id):
                return ActionResult(False, "不能移入自己的子文件夹")
        self.storage.folder_set_parent(folder_id, parent_id)
        self.storage.log_operation("folder_move",
                                   params={"parent_id": parent_id},
                                   path_snapshot=folder["name"])
        return ActionResult(True, f"已移动文件夹 {folder['name']}")

    def resource_move(self, resource_id: int, folder_id) -> ActionResult:
        """把索引条目移入文件夹(None=课程根), 只动索引."""
        res = self.storage.get_resource(resource_id)
        if res is None:
            return ActionResult(False, f"资源不存在: #{resource_id}")
        if folder_id is not None:
            folder = self.storage.get_folder(folder_id)
            if folder is None:
                return ActionResult(False, f"目标文件夹不存在: #{folder_id}")
            if folder["course_id"] != res["course_id"]:
                return ActionResult(False, "目标文件夹不属于该课程")
        if folder_id == res["folder_id"]:
            return ActionResult(False, "已在该文件夹")
        old = res["folder_id"]
        self.storage.set_resource_folder(resource_id, folder_id)
        self.storage.log_operation(
            "resource_move", resource_id, params={"folder_id": folder_id,
                                                  "from": old},
            path_snapshot=res["path_or_url"])
        return ActionResult(True, "已移动索引条目")
