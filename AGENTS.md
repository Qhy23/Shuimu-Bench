# AGENTS.md -- 水木工作台(ShuimuBench)

## 项目概述

本地优先的清华学习科研工作台. 以文件资源管理器为基底, 按课程组织资源(文件/文件夹引用 + 网页链接), 常用操作以插件形式执行并全程留痕. 清华大学《AI 编程进阶: 方法与实践》课程项目.

## 技术栈与环境

- 语言: Python 3.12
- GUI: PySide6 (Qt), 中栏文件浏览用 QFileSystemModel 直读磁盘
- 存储: SQLite(标准库 sqlite3, WAL 模式), 不用 ORM
- 测试: pytest + pytest-qt, 无头环境设 `QT_QPA_PLATFORM=offscreen`
- 开发环境: Linux/WSL2 (WSLg); 交付双平台: 打包 spec 在仓库根 `shuimu.spec`(PyInstaller onedir, GUI+CLI 双可执行), CI 在 `.github/workflows/build.yml`(Linux+Windows, 推 `v*` 标签自动发 Release, 标签须与 `shuimu/__init__.py` 的 APP_VERSION 一致), 详见 docs/packaging.md
- 运行时零网络零模型依赖(核心功能); 校园服务四件自 2026-11-08 经助教确认转为**可选 network 插件**(显式授权联网), 见"范围控制"

## 代码与文档约定(必须遵守)

- **标点**: 代码, Markdown, commit message 中全部使用半角标点(与用户的聊天不受此限).
- **导入**: shuimu 包内统一 `shuimu.` 前缀绝对导入, 不用相对导入; 子包 `__init__.py` 仅暴露必要接口(当前只有 cli 的 main).
- **Commit**: 遵循 Conventional Commits 1.0.0 (https://www.conventionalcommits.org/zh-hans/v1.0.0/), `<description>` 使用中文. 示例: `feat: 新增课程工作区的 SQLite 索引`.
- **lint**: 提交前运行 `.venv/bin/pylint --rcfile=../.pylintrc <changed-files>`; `.pylintrc` 位于课程根目录(项目外一层), PySide6 的 E0611 由其 extension-pkg-allow-list 处理, 不要用行内 disable 绕过.
- **Commit 署名**: AI 参与生成的提交在 message 末尾加 trailer, 如实注明本次实际使用的 AI 工具与模型, 如 `Co-Authored-By: OpenCode (Kimi K3) <opencode-agent[bot]@users.noreply.github.com>`, `Co-Authored-By: Claude Code (GLM-5.3) <noreply@anthropic.com>`.
- **Git 操作报批**: 一切修改仓库状态的 git 操作 (commit/merge/checkout/reset/rebase/tag/push 等) 须先经用户批准后执行 (2026-11-12 起; 只读命令不受限). 当前例外 (2026-11-20, CI 调试期): packaging 分支内的 commit 与向 github 远程该分支的 push 可直接执行, 调试结束由用户收回.
- **安全**: 不提交 API Key 等凭据; `.env`, `.venv/`, `*.db` 已在 .gitignore.

## 范围控制

- MVP: 三栏主窗口 + 课程工作区(SQLite 索引) + 文件浏览 + 本地日程 + 操作记录.
- 插件框架已落地(2026-11-09, plugin-framework 分支): 运行时在 `shuimu/core/pluginman.py`, 内置插件在 `shuimu/plugins/`(与外部插件同一加载路径, 无特权代码路径); 内置插件: campus(校园账户登录, 2026-11-11 经真实登录校准), learn(网络学堂, 2026-11-12 经真实登录校准), cloud(清华云盘分享链接挂载, 2026-11-13 经真实分享链接校准), ai(AI 工具, OpenAI 兼容问答, 2026-11-17). hwcheck 占位插件已于 2026-11-21 移出入口(目录改名 `_hwcheck`, 发现层跳过 `_` 前缀目录, 源码与直连测试保留待重设计).
- **在线接入边界**(2026-11-08 经助教确认放开): 学校服务以可选 network 插件形态提供, 插件默认禁用, 启用时经确认授权联网; 核心功能保持零网络. 校园服务四件: 校园账户登录(已完成) / 网络学堂(已完成) / 清华云盘(已完成) / AI 工具(已完成).
- 本学期不做: 插件市场, PDF 阅读器.
- 详细规划见 ../.claude/project-proposal.md.

## 常用命令

```bash
source .venv/bin/activate
python main.py                                # 运行 GUI
python cli.py --help                          # CLI(无头/外部测试用)
QT_QPA_PLATFORM=offscreen pytest              # 测试
pylint --rcfile=../.pylintrc main.py shuimu/ tests/   # lint(配置在课程根目录)
pyinstaller --noconfirm shuimu.spec           # 本地打包(需先 pip install "pyinstaller>=6,<7", 产物 dist/ShuimuBench/)
python cli.py plugins                         # 插件清单(含 network 状态)
python cli.py plugin-enable campus --yes      # 启用校园插件(联网授权)
python cli.py campus-login                    # 校园登录(密码交互输入)
python cli.py learn-refresh                   # 学堂全量刷新(需先启用 learn 并校园登录)
python cli.py cloud-mount "https://cloud.tsinghua.edu.cn/d/<分享id>/"   # 挂载云盘分享库(需先启用 cloud)
python cli.py ai-config && python cli.py ai-ask "问题" --course 1    # AI 问答(需先启用 ai 并配置服务)
```

## 数据组织

- 数据库: `project/data/shuimu.db`(SQLite, WAL; 已 gitignore).
- 主表: `courses`(课程), `resources`(索引: kind 为 file/dir/link, 文件类统一存绝对路径 + size/mtime, folder_id 归属虚拟文件夹), `folders`(虚拟文件夹: course_id/parent_id/name, 仅索引组织层, 与磁盘目录无关), `operations`(操作留痕, params/detail 为 JSON); 旧库缺 folder_id 列时 Storage 打开即自动 ALTER 迁移.
- 日程数据: `project/data/schedule.yaml`(独立于 SQLite; gitignore), 无模板文件 — 首次运行由 `ensure_schedule_file` 写空骨架 (HEADER + 空三段, 不含示例数据); 纯逻辑在 `shuimu/core/schedule.py`, 页签在 `shuimu/gui/schedule_view.py`.
- 常用链接: `project/data/links.yaml`(独立于 SQLite; gitignore), 模板 `data/links.example.yaml` 随仓库分发; 条目可带 `group` 分组(平铺字段, 组名不持久化, 显示时由 `grouped_links` 派生: 首现顺序+未分组末尾); 纯逻辑在 `shuimu/core/quicklinks.py`, 分组树页签在 `shuimu/gui/links_page.py`(中栏"链接"页, 经 `core/url_open.py` 分发层调系统浏览器打开, 为未来浏览器插件预留注册口).
- 插件: 清单/校验/发现/加载在 `shuimu/core/pluginman.py`(manifest YAML: id/权限/applies_to/声明式参数 str|bool|int|choice|path|secret, api_version 版本协商); 契约层 `shuimu/core/pluginapi.py`(PluginJob/PluginFinding/PluginReport + run(job) 签名, 纯数据零 Qt); 内置插件 `shuimu/plugins/`(`_` 前缀目录被发现层跳过, 源码保留不入载), 外部插件放 `~/.local/share/shuimu/plugins/<目录>/`; 启用状态 `data/plugins.yaml`(gitignore; disabled 与 network_enabled 两清单, disabled 优先); 插件动作经 `controller.run_plugin` 统一留痕(action 为 `plugin:<id>`, status 记运行成败, ActionResult.ok 记检查是否通过, 二者分离; **secret 参数值不入留痕**, 只记参数名); applies_to 含 `app` 表示无文件目标动作型(空 targets 放行); 插件动作不入 undo 栈. **权限是声明式门禁而非沙箱**: read 默认放行, write 由宿主先确认, **network 默认禁用, 启用经确认即授权联网**, 入口代码在宿主进程内运行, 外部插件放入即视为信任. **服务型插件的专属代码跟插件包走**: 每个内置服务插件包(campus/learn/cloud)内含 plugin.py(薄壳) + cli.py(专属子命令) + GUI 页签模块(campus_tab.py/learn_page.py/cloud_page.py, 主窗口仅 import 接线); 主 CLI 对三个插件均只做两行接线; GUI 页签由主窗口按启用状态显隐(见"数据组织"下主窗口条目).
- 主窗口: 左栏页签 = 课程(**索引/链接资源管理器**: 虚拟文件夹层级在前 + 索引条目在后, 文件夹/条目均仅索引层操作 — 新建目录/重命名(F2)/移动到(FolderPickerDialog, 文件夹排除自身与子孙)/删除(Del, 非空提供"全部移除并删除"仅动索引)/移除索引/打开; 索引条目另有"插件"右键子菜单(目标=条目 path_or_url, 按类型过滤, 链接型插件由此获得 GUI 入口); 展开会话内记忆, 默认全不展开; **操作整合进右键菜单, 无按钮行**(空白=新建课程/刷新, 无课程语境不给课程内操作); **不在左栏做磁盘文件操作**, 磁盘操作归中栏; 中栏"加入选中课程"落点跟随左栏选中文件夹; **选中目录时递归导入**为虚拟文件夹层级+文件索引(import_directory, 不建目录索引, 目录索引行不再显示, 只取导入瞬间结构, 之后与磁盘不再关联)) / 插件(**插件面板**: 全部插件记录 + 启用/禁用按钮, network 插件启用经确认框); 中栏页签 = 文件/链接/学堂/云盘, 右栏页签 = 整理/日程/校园; **服务型插件页签随启用状态显隐**(setTabVisible, 禁用即隐藏且状态保留, 隐藏当前活动页签先切回首页签). `gui/` 下只放通用组件(file/links/schedule/plugin_runner/dialogs/theme/titlebar/artwork 等), 插件专属页签模块在插件包内.
- 校园登录: 协议在 `shuimu/core/campus.py`(WebVPN+新统一认证两阶段, SM2 加密密码, 2FA 登录与漫游均可能出现, INFO 门户漫游), 传输层 `shuimu/core/campus_net.py`(单跳 Transport 抽象 + urllib 实现 + MemoryTransport 假 transport 离线测试), 国密实现 `shuimu/core/sm2.py`(纯标准库, 国标向量 + gmssl 双向互通 + 真实服务端验证); GUI 入口 = 右栏"校园"页签(`plugins/campus/campus_tab.py` 三态 + 2FA 对话框), CLI 入口 campus-login/status/logout(`plugins/campus/cli.py`, 密码 getpass 交互, 绝不走 argv); controller 动作 campus_login/status/logout/catalog_import 留痕(不含密码/验证码); 课程名录缓存 data/course-catalog.yaml (gitignored, 全校开课名录按学期分段, campus-catalog-refresh 拉取生成 供云盘目录识别, 读取纯本地; 协议 core/campus_catalog.py).  **凭据安全: 密码与验证码永不落盘不留痕**, 只持久化会话 `data/campus-session.json`(gitignored, 0o600) 与设备指纹 `data/campus-fingerprint`(登出保留); 登录为同步调用(网络慢时 UI 短暂冻结, 线程化留后续). 协议沉 core 是刻意的(11-09/11-12 决策): core 承载可离线测试的协议与编排, 插件包承载 GUI/CLI/壳, 主窗口与主 CLI 只接线.
- 网络学堂: 协议在 `shuimu/core/learn.py`(WebVPN 加密主机段直连复用校园会话, 学堂会话失效自动经 INFO 门户漫游重建, 判定串集中常量区), 编排 `core/learn_sync.py`(差分刷新/课程匹配/下载/待办同步), controller 动作在 `core/learn_actions.py`(LearnActions 混入, ActionResult 在 `core/actions.py`); 缓存为 storage 的 6 张 learn 表(差分保留关联/描述缓存/待办映射), 下载落 `learn.download_dir`(默认 data/learn/<课名>/, 关联课程引用式登记); 未交作业同步日程待办([学堂] 前缀 + DB todo_tid 映射, 手动待办永不碰); GUI = 中栏"学堂"页签(`plugins/learn/learn_page.py` 三态), CLI = learn-* 子命令(`plugins/learn/cli.py`). 用户文档在 `docs/`(README 只留介绍与用法, 开发约定归本文件, 进度归 HANDOFF).
- 清华云盘: 协议在 `shuimu/core/cloud.py`(匿名读分享链接, 目录列举 API + og:title 抓取 + ?p= 子目录链接, ShareRef.url 为留痕用规范链接, 判定串集中常量区), 编排 `core/cloud_sync.py`(未命中才下降的目录收集/**扫描根 = ?p= 子目录且根本身参与三态分类, 根 "/" 除外 (2026-11-28)**/课程名全等匹配/手动挂载兜底/引用式登记, 重复挂载因 UNIQUE 转 skipped 幂等; 2026-11-27 匹配收紧: 三级模糊规则在多层遍历下误挂课程子文件夹, 弃用), controller 动作在 `core/cloud_actions.py`(CloudActions 混入, 浏览只读不留痕/挂载登记留痕, cloud_mount_one 带显式 course_id 手动挂载; 四动作统一传 ref.url 保真 ?p=, 留痕 url 记实际扫描的规范链接); 免登录免凭据, 不整库下载(只登记 kind=link 资源, display_name=目录名, storage.add_resource 因此带 display_name 可选参); GUI = 中栏"云盘"页签(`plugins/cloud/cloud_page.py` 两态: 未启用引导/主视图, 无登录态; 主视图上下两栏 2026-11-28: 上=整盘结构树(仅目录到课程层, 层级由路径重建), 下=匹配课程列表(待挂载+课程·未建); 行三态: 匹配/课程·未建(名录命中, 右键一键建课并挂载)/未匹配容器(右键手动挂载); 两栏行按 path 登记联动刷新), CLI = cloud-* 子命令(`plugins/cloud/cli.py`, cloud-mount --only --course); 校准探针 `test/workspace/cloud_probe.py`(2026-11-13 实测: dirents 参数名是 path 非 p, 无效 token 404+error_msg; 匹配诊断探针 cloud_match_probe.py).
- AI 工具: 客户端在 `shuimu/core/ai.py`(OpenAI 兼容 chat/completions, 非流式+流式 SSE, 自带最小 AiTransport 协议 post_json/post_stream + urllib/Memory 双实现, 不动 campus_net; AiError 错误分类; **联网搜索工具 2026-11-28 探针校准**: web_search 形参带 tools 常量集中, openai 分支仅智谱 host 发(ZHIPU_MARK 门控), anthropic 分支 think+web 同开联网优先, AiReply.web_searched 由 server_tool_use 推断), 上下文构建 `core/ai_context.py`(资源枚举+扩展名分派提取: 纯文本直读/PDF 经 pypdf/HTML 转文本/docx 与 pptx zipfile+XML 粗提+字符预算先到先得; link_fetch 回调注入 + extra_entries, 模块自身零网络), **宿主侧网页抓取 `core/web_fetch.py`(2026-11-28)**(extract_urls 白名单字符集识别/fetch_url_text favicon 同款防护 2MB+15s+文本类+编码回退/web_context_plan+build_web_context 问题 URL 3 条与课程 link 资源 5 条上限, controller 与 plugin 通道共用; 测试锚点 monkeypatch "shuimu.core.web_fetch.fetch_url_text"), controller 动作在 `core/ai_actions.py`(AiActions 混入; ai_ask 带会话级 web_search 开关, 留痕 detail 增 web_search/searched/fetched, 抓取正文不入留痕); 对话历史 = storage 的 ai_sessions/ai_messages 两表(外键级联, 裁剪保最近 N 条); **用户级配置(base_url/model/api_key)只存 `data/ai-config.json`(0o600, 不入仓库, 多组 profiles)**, config.yaml 的 ai 段只有调优项(预算/页数/超时/保留条数); 留痕只记元数据(问题前 60 字/模型/上下文统计/耗时), 完整对话只在 ai_messages, key 永不入留痕; GUI = 右栏"AI"页签(`plugins/ai/ai_tab.py` 三态: 未启用引导/配置表单/对话主视图, 流式 on_delta 增量追加+processEvents, 上下文课程级选择, 联网/思考/学堂三勾选, 问答在 QRunnable 后台线程), CLI = ai-* 子命令(`plugins/ai/cli.py`, ai-ask 默认流式 --web 联网, key 经 getpass 绝不走 argv).
- 索引只存引用, 不复制文件本体; 文件失效保留记录, 由 UI 标灰.
- 文件页操作(复制/移动/删除/重命名/新建文件夹)经 controller 留痕; **操作与索引同步**(2026-11-16): 移动/重命名同步登记路径(storage.resources_under/retarget_resource, 含子孙), 删除移除索引行(完整行入撤销条目), 撤销时索引一并回滚(路径改回/重插原行/复制撤销清其后登记行), add_resource 同课程重复登记幂等拒绝; 纯逻辑在 `shuimu/core/fileops.py`(find_conflicts 预检/move_back 撤销移动); 粘贴同名冲突逐个弹框决策(覆盖=旧文件先入回收站/跳过/保留两者加 _1, 可"应用于其余全部"), 决策框与粘贴内核在 `gui/dialogs.py`(ask_conflict/resolve_conflicts/perform_paste, 中栏文件页使用); Ctrl+Z 撤销栈在 controller(内存 LIFO, 上限 100, 不跨会话, 无 redo): 复制与新建入回收站, 移动移回原位, 删除从回收站恢复, 重命名改回; 删除移入回收站, 后端在 `shuimu/core/trash.py` — 优先 config.yaml `fileops.trash_dir` 指定目录(WSL 测试用, 布局同 freedesktop: files/ + info/*.trashinfo), 留空用系统回收站(Windows Shell / XDG Trash).
- 测试伪资料: 课程根目录 `content/`(仓库外), 单元测试一律用 tmp_path 保持隔离.
- 界面主题: `gui/theme.py` 以 ThemeTokens 统一颜色, 内置 dark/light; `config.yaml` 的 `app.theme` 指定启动默认, 标题栏齿轮菜单会话级切换. 用户自定义主题放用户数据目录 `themes/<id>.yaml`(name/extends/colors, 颜色覆盖继承内置主题), 加载与容错见 docs/theme.md; 主题切换通知 artwork 清缓存, 主窗口统一刷新通用页面与 campus/learn/cloud/ai 页签, 不触碰业务状态.
- 图标: 课程树文件按后缀经 `gui/file_icons.py` 显示系统文件类型图标, 无系统图标时用内置扩展名回退; 链接页默认 WEB 图标, `core/favicon.py` 解析目标站点 favicon 并做公开图标缓存, `gui/favicons.py` 后台加载. 标题栏齿轮菜单可显式开启"联网获取网站图标(favicon)", 默认关闭, 不影响核心零网络; 缓存只存公开图片, 不存正文/凭据. 主窗口关闭时停止后台队列.
