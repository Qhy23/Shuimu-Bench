"""云盘资料库挂载编排: 目录树收集, 课程名匹配, 引用式登记.

controller(留痕动作)与插件壳共用的业务层: 协议在 core/cloud.py,
存取在 core/storage.py, 本模块负责一次浏览/挂载事务的顺序与汇总.
不整库下载: 只把匹配课程的子目录链接登记为 kind=link 资源.
"""

import os
import sqlite3
import unicodedata
from dataclasses import dataclass, field

from shuimu.core.cloud import (
    MAX_WALK_DIRS,
    CloudClient,
    CloudDirent,
    CloudError,
    normalize_dir_path,
    ShareRef,
    parse_share_url,
    subdir_url,
)

# 遍历深度边界(防失控遍历): 根的直接子目录为第 1 层
MIN_DEPTH = 1
MAX_DEPTH = 3
DEFAULT_DEPTH = 3


@dataclass
class CloudMountPlan:
    """一个待挂载目录: 云盘子目录 + 匹配到的本地课程."""

    path: str            # 云盘目录路径, 如 /专业核心课程/核仪器原理/
    name: str            # 目录名(作为资源显示名)
    url: str             # 子目录网页地址
    course_id: int
    course_name: str


@dataclass
class CloudPlanOutcome:
    """一次浏览(不登记)的汇总."""

    share: ShareRef
    share_title: str = ""
    mounts: list = field(default_factory=list)    # [CloudMountPlan]
    recognized: list = field(default_factory=list)  # [CloudDirent] 课程名录命中
    unmatched: list = field(default_factory=list)  # [目录路径]

    def summary(self) -> str:
        """单行中文汇总."""
        title = self.share_title or "云盘资料库"
        text = (f"资料库 «{title}»: {self.dir_count()} 个目录,"
                f" 匹配到课程 {len(self.mounts)} 个")
        if self.recognized:
            text += f", 识别为未建课程 {len(self.recognized)} 个"
        return text

    def dir_count(self) -> int:
        """目录总数(含识别与未匹配)."""
        return len(self.mounts) + len(self.recognized) + len(self.unmatched)


@dataclass
class CloudMountOutcome:
    """一次挂载(登记)的汇总."""

    share: ShareRef
    share_title: str = ""
    mounted: list = field(default_factory=list)
    # [(course_name, dir_name, url, resource_id)]
    skipped: list = field(default_factory=list)    # 已登记过 [(课程名, 目录名)]
    unmatched: list = field(default_factory=list)  # [目录名]

    def summary(self) -> str:
        """单行中文汇总."""
        title = self.share_title or "云盘资料库"
        return (f"资料库 «{title}»: 新挂载 {len(self.mounted)},"
                f" 已挂载 {len(self.skipped)}, 未匹配 {len(self.unmatched)}")


def clamp_depth(max_depth) -> int:
    """深度收敛到 [MIN_DEPTH, MAX_DEPTH]; 非整数按默认 3."""
    try:
        value = int(max_depth)
    except (TypeError, ValueError):
        return DEFAULT_DEPTH
    return max(MIN_DEPTH, min(MAX_DEPTH, value))


def nfkc_name(value) -> str:
    """课程/目录名归一: NFKC + 去空白 (全角括号/字母与半角互认)."""
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def match_course(dir_name: str, local: dict):
    """云盘目录名 -> 本地课程 id (NFKC 归一后全等); 不匹配返回 None.

    2026-11-27 收紧: 原三级规则(全等 > 前缀互含 > 互含)在多层遍历下
    会把课程内部的子文件夹错误挂载(真实分享库实测出现过 阶段测试 ->
    测试, A -> 大学物理A(1)); 自动匹配只认全等, 名字不一致的目录经
    cloud_mount_one 显式指定课程的手动挂载兜底. 2026-11-28 起 全角/
    半角形态经 NFKC 归一后互认 (学堂课名常用全角括号).
    """
    name = nfkc_name(dir_name)
    if not name:
        return None
    for cid, value in local.items():
        if name == nfkc_name(value):
            return cid
    return None


def collect_candidates(client: CloudClient, token: str, root: str,
                       max_depth: int, local: dict, catalog=None,
                       on_progress=None) -> tuple:
    """按 "未命中才下降" 逐层收集候选目录 (2026-11-27).

    目录分类三态 (2026-11-28):
    - 与本地课程全等 -> 挂载候选, 不再下降 (子目录是课程内部结构);
    - 命中课程名录 catalog (全校开课名录, 未建本地课程) -> 识别为
      课程, 同样不再下降;
    - 其余 -> 未匹配 (完整路径), 继续下降至 max_depth 层.
    扫描根本身同样参与三态分类 (2026-11-28, ?p= 子目录链接): 名字取
    路径末段合成 (dirents 只列子项), 命中即止不再下降, 未命中落入
    队列继续; 根 "/" 无目录名, 不参与 (行为不变).
    目录总数超 MAX_WALK_DIRS 抛 CloudError.

    返回 (matched, recognized, unmatched): matched 为
    [(CloudDirent, course_id)], recognized 为 [CloudDirent],
    unmatched 为 [str 目录路径]. on_progress(已收集目录数) 每列完
    一个目录回调一次(GUI 进度提示用).
    """
    matched = []
    recognized = []
    unmatched = []
    seen = 0
    root_path = normalize_dir_path(root)
    root_name = root_path.rstrip("/").rsplit("/", 1)[-1]
    if root_name:
        seen += 1
        if seen > MAX_WALK_DIRS:
            raise CloudError("分享库目录过多, 请提高目录层级后再试")
        if on_progress is not None:
            on_progress(seen)
        root_item = CloudDirent(name=root_name, path=root_path, is_dir=True)
        course_id = match_course(root_name, local)
        if course_id is not None:
            return [(root_item, course_id)], [], []
        if catalog and nfkc_name(root_name) in catalog:
            return [], [root_item], []
        unmatched.append(root_path)
    queue = [(root_path, 1)]
    while queue:
        current, depth = queue.pop(0)
        for item in client.dirents(token, current):
            if not item.is_dir:
                continue
            seen += 1
            if seen > MAX_WALK_DIRS:
                raise CloudError("分享库目录过多, 请提高目录层级后再试")
            course_id = match_course(item.name, local)
            if course_id is not None:
                matched.append((item, course_id))
                continue
            if catalog and nfkc_name(item.name) in catalog:
                recognized.append(item)
                continue
            unmatched.append(item.path)
            if depth < max_depth:
                queue.append((item.path, depth + 1))
        if on_progress is not None and seen:
            on_progress(seen)
    return matched, recognized, unmatched


def plan_share(storage, client: CloudClient, url: str,
               max_depth: int = DEFAULT_DEPTH,
               on_progress=None, catalog=None) -> CloudPlanOutcome:
    """浏览分享库: 解析链接 -> 收集目录 -> 匹配课程(零登记).

    catalog 为课程名录名字集 (campus_catalog.catalog_name_set 产出,
    可 None): 命中而本地未建课的目录计入 outcome.recognized.
    url 可含 ?p= 子目录 (2026-11-28): 扫描根为该子目录且本身参与
    匹配, 根链接行为不变.
    """
    ref = parse_share_url(url)
    depth = clamp_depth(max_depth)
    title = client.share_title(ref.token)
    local = {row["id"]: row["name"] for row in storage.list_courses()}
    matched, recognized, unmatched = collect_candidates(
        client, ref.token, ref.path, depth, local, catalog, on_progress)
    outcome = CloudPlanOutcome(share=ref, share_title=title,
                               recognized=recognized, unmatched=unmatched)
    for item, course_id in matched:
        outcome.mounts.append(CloudMountPlan(
            path=item.path, name=item.name,
            url=subdir_url(ref.token, item.path),
            course_id=course_id, course_name=local[course_id]))
    return outcome


def register_mount(storage, plan: CloudMountPlan) -> tuple:
    """把单个匹配目录登记为课程链接资源(引用式).

    返回 (resource_id 或 None, 是否重复跳过); 同一链接在同一课程下
    重复挂载因 UNIQUE(course_id, path_or_url) 冲突转跳过, 幂等.
    单条挂载与整库挂载共用此原语 (2026-11-24 todo#5).
    """
    try:
        rid = storage.add_resource(
            plan.course_id, "link", plan.url,
            display_name=plan.name)
        return rid, False
    except sqlite3.IntegrityError:
        return None, True


def mount_share(storage, client: CloudClient, url: str,
                max_depth: int = DEFAULT_DEPTH,
                on_progress=None) -> CloudMountOutcome:
    """挂载分享库: 浏览 + 把匹配目录登记为课程的链接资源(引用式).

    同一链接在同一课程下重复挂载因 UNIQUE(course_id, path_or_url)
    冲突转为 skipped, 动作幂等.
    """
    planned = plan_share(storage, client, url, max_depth, on_progress)
    outcome = CloudMountOutcome(
        share=planned.share, share_title=planned.share_title,
        unmatched=list(planned.unmatched))
    for plan in planned.mounts:
        rid, skipped = register_mount(storage, plan)
        if skipped:
            outcome.skipped.append((plan.course_name, plan.name))
            continue
        outcome.mounted.append(
            (plan.course_name, plan.name, plan.url, rid))
    return outcome


# 逐文件下载的安全上限(防失控分享库把下载拖死)
MAX_DOWNLOAD_FILES = 1000


def _safe_name(name: str) -> str:
    """文件/目录名落盘清洗: 去路径分隔符/控制符/非法字符."""
    cleaned = "".join(
        ch if ch.isprintable() and ch not in '\\/:*?"<>|' else "_"
        for ch in str(name or ""))
    cleaned = cleaned.strip().strip(". ")
    return cleaned or "cloud_file"


def download_share_dir(client, token: str, path: str, out_dir: str,
                       on_progress=None) -> dict:
    """递归遍历分享目录并逐文件下载, 本地重建结构 (2026-11-24 todo#6).

    改版服务端无目录整树 zip(分享页仅文件行有下载), 故走 dirents
    遍历 + files/?p=..&dl=1 逐文件拉取. 已存在且同大小的文件跳过
    (重复下载幂等); 重名不同内容加 _1 不覆盖. on_progress(index,
    total, name) 在每个文件下载前回调(GUI 进度提示用).
    """
    root = normalize_dir_path(path)
    queue = [(root, "")]
    folders = 0
    files = []
    while queue:
        current, rel = queue.pop(0)
        for item in client.dirents(token, current):
            name = _safe_name(item.name)
            if item.is_dir:
                folders += 1
                if folders > MAX_WALK_DIRS:
                    raise CloudError("分享库目录过多, 请缩小下载范围")
                queue.append((item.path, os.path.join(rel, name)))
            else:
                files.append((item, rel, name))
                if len(files) > MAX_DOWNLOAD_FILES:
                    raise CloudError("分享库文件过多, 请缩小下载范围")
    stats = {"folders": folders, "files": 0, "skipped": 0, "renamed": 0}
    total = len(files)
    for index, (dirent, rel, name) in enumerate(files, 1):
        if on_progress is not None:
            on_progress(index, total, dirent.name)
        target = os.path.join(out_dir, rel, name)
        os.makedirs(os.path.dirname(target) or out_dir, exist_ok=True)
        if os.path.exists(target) and \
                os.path.getsize(target) == dirent.size:
            stats["skipped"] += 1
            continue
        if os.path.exists(target):
            base, ext = os.path.splitext(target)
            candidate = f"{base}_1{ext}"
            counter = 1
            while os.path.exists(candidate):
                counter += 1
                candidate = f"{base}_{counter}{ext}"
            target = candidate
            stats["renamed"] += 1
        data = client.download_file(token, dirent.path)
        with open(target, "wb") as f:
            f.write(data)
        stats["files"] += 1
    return stats
