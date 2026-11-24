# CLI 使用说明

CLI 与图形界面共用同一数据库和业务逻辑, 适合无头环境, 脚本与外部工具调用. 本文覆盖**核心功能**(不含插件; 插件见各自文档).

## 启动方式

```bash
python cli.py <子命令> [参数]    # 单次执行
python cli.py                    # 交互 REPL: 逐行输入命令, help 查看, exit 退出
```

REPL 由 readline 提供上下历史与 Tab 补全; 两种方式参数完全一致.

全局选项(须在子命令之前):

| 选项 | 说明 |
|---|---|
| `--db PATH` | 数据库路径, 默认 `data/shuimu.db`, 仅启动时生效 |
| `--schedule PATH` | 日程 YAML 路径, 默认 `data/schedule.yaml` |
| `--links PATH` | 常用链接 YAML 路径, 默认 `data/links.yaml` |

输出约定: 成功走 stdout, 失败与错误提示走 stderr; 退出码 0 成功, 2 失败(便于脚本判断).

## 课程与资源索引

索引只存引用: 登记不移动不复制文件; 删除索引条目不动磁盘. 文件被外部移动/删除后条目保留并标"失效", 内容变化标"已变更".

```bash
python cli.py courses                    # 列出全部课程(含文件目录)
python cli.py add-course 高等数学         # 新建课程(管理区自动建同名目录)
python cli.py add-course 线性代数 --dir ~/courses/线代   # 指定现有目录为文件目录
python cli.py set-course-dir 2 ~/courses/新目录          # 修改课程文件目录
python cli.py del-course 2               # 删除课程及其索引(不动磁盘文件)
python cli.py add 1 /path/to/file.pdf    # 登记文件/目录/链接(http(s) 开头自动识别为链接)
python cli.py resources 1                # 列出课程资源与状态(失效/已变更/ok)
python cli.py remove 12                  # 按 id 移除一条索引
python cli.py search 关键词              # 跨课程搜索(子串, 大小写不敏感, 按课程分组)
```

同一文件可以登记进多门课; `add` 的第一个参数是课程 id(`courses` 输出的 `#N`).

**课程文件目录**: 每门课有一个真实文件目录, 新建课程时在课程文件管理区
(config `workspace.root`, 默认 data/courses, 可在设置对话框修改)自动建出
同名目录作为默认选项(GUI 建课会弹目录选择器, CLI 用 `--dir` 覆盖);
`set-course-dir` 可随时修改. 学堂课件/附件下载在未指定目录时默认落到
关联课程的文件目录. **指定目录建课时, 目录内容会递归导入左栏课程索引,
课程自身即该目录的根** — 子目录成为课程下的顶层文件夹, 不再嵌一层同名
目录 (GUI 选择器确认与 CLI `--dir` 同款行为; 左栏"添加目录"导入仍用
同名文件夹包裹).

## 目录整理

按 `config.yaml` 的 `organize.categories`(类别 -> 扩展名列表)归类:

```bash
python cli.py organize ./downloads        # 只预览: 显示每个文件的移动计划
python cli.py organize ./downloads --yes  # 执行; 目标同名自动加 _1 后缀
```

整理计划自动跳过程序自身的数据库文件.

## 文件操作

与 GUI 文件页同源 (复制/移动/重命名/新建/删除入回收站/撤销), 全部留痕, 索引同步:

```bash
python cli.py cp a.txt b.txt ./dst               # 复制 (可多个源)
python cli.py mv a.txt ./dst                     # 移动 (剪切)
python cli.py cp a.txt ./dst --on-conflict skip  # 同名策略见下表
python cli.py rm old.txt                         # 移入回收站 (--yes 跳过确认)
python cli.py rename a.txt b.txt                 # 同目录重命名
python cli.py mkdir ./dst 资料                    # 新建文件夹 (名字可省, 重名自动加 _1)
python cli.py undo                               # 撤销最近一次文件操作
```

同名冲突策略 (`--on-conflict`, cp/mv):

| 策略 | 行为 |
|---|---|
| `rename` (默认) | 目标重名自动加 `_1` 后缀 |
| `skip` | 跳过冲突源, 其余照常 |
| `overwrite` | 目标旧文件先移入回收站再执行 |

`rm` 是移入回收站而非永久删除; `undo` 可恢复 (复制/新建入回收站, 移动移回原位, 删除从回收站恢复, 重命名改回). 撤销栈为会话内内存态, **单次调用进程间不共享**, 适合在 REPL 中使用.

**递归导入目录为课程索引** (与 GUI 左栏"添加目录"同源, 只取导入瞬间的磁盘结构):

```bash
python cli.py add-course 高等数学
python cli.py import-dir 1 ./hw              # 顶层建同名虚拟文件夹, 子目录递归, 文件登记索引
python cli.py import-dir 1 ./hw --folder 3   # 落到指定虚拟文件夹下
```

## 操作留痕

```bash
python cli.py log        # 最近 200 条操作: 动作/参数/路径快照/时间/状态
```

留痕覆盖索引增删, 整理, 文件页操作, 插件运行与校园/学堂动作(不含密码与验证码).

## 插件命令

通用插件框架入口(各插件的具体用法见其文档):

```bash
python cli.py plugins                        # 插件清单: 来源/状态/权限/适用类型
python cli.py plugin-enable campus --yes     # 启用(--yes 跳过 network 授权确认)
python cli.py plugin-disable campus          # 禁用(禁用即不加载其代码)
python cli.py plugin-run <id> --path <目标> --set K=V   # 运行并留痕
```

服务型插件的专属子命令(用法见各插件文档: [campus](plugin-campus.md) / [learn](plugin-learn.md) / [cloud](plugin-cloud.md)):

```bash
python cli.py campus-calendar                  # 从信息门户拉取课表进日程(需校园登录)
python cli.py cloud-browse "https://cloud.tsinghua.edu.cn/d/<分享id>/"   # 云盘分享库浏览预览(只读)
python cli.py cloud-mount  "https://cloud.tsinghua.edu.cn/d/<分享id>/"   # 挂载: 同名目录登记为课程链接资源
```

## 常用链接

链接保存在 `data/links.yaml`, 打开走系统浏览器(WSL 下自动优先 wslview):

```bash
python cli.py links                                        # 按分组列出
python cli.py add-link 网络学堂 https://learn.tsinghua.edu.cn --group 课堂资源
python cli.py edit-link 网络学堂 --url https://new.example   # 只改给定的字段
python cli.py rm-link 网络学堂
python cli.py open-link 网络学堂
```

`--group` 可选, 缺省归入"未分组"; 分组名不持久化, 由条目顺序派生.

## 日程

数据在 `data/schedule.yaml`, 三段: `courses`(校历导入) / `manual`(手动事件) / `todos`(待办). 外部编辑保存后 GUI 自动重载; GUI 保存会全量重写文件, 手写注释会丢失.

```bash
python cli.py schedule                  # 本周周历(带 #N 全局序号)
python cli.py schedule --week 6         # 指定周
python cli.py schedule --date 2026-11-20
python cli.py todos                     # 待办(未完成在前, 逾期红色)
python cli.py add-todo 微积分作业 --due 2026-10-26 --course 高等数学
python cli.py toggle-todo 3             # 按 id 翻转完成状态
```

**导入个人校历**: 信息门户"个人校历"页设置整学期日期范围后, 把页面另存为 .html 再导入. 逐次事件含确切课时与调休调课; 同日同名且间隔不超过 15 分钟的联排课自动合并; 编码自动兼容 utf-8/gb18030. 导入只替换 courses 段, 手动事件与待办不动.

```bash
python cli.py import-schedule 个人校历.html
```

**手动事件**两种模式:

```bash
# 按日期和时间(一次性)
python cli.py add-event 答疑 --date 2026-11-20 --start 14:00 --end 16:00 --location 系馆

# 按周数与节次(展开为系列, 共享系列号)
python cli.py add-event 实验课 --weekday 3 --session 2 --weeks 1-8,11
```

`--session` 为大节 1-6(按标准时段填充起止), 也可用 `--start/--end HH:MM` 自定义. 修改与删除按 `schedule` 输出的 `#N` 序号, 系列事件可仅本次或整个系列(`--series`):

```bash
python cli.py edit-event #5 --start 15:00
python cli.py rm-event #5 --series
```

## 配置文件

项目根 `config.yaml`, 全部字段可选(注释即说明), 主要段落:

| 段 | 字段 | 说明 |
|---|---|---|
| app | window_size / splitter_sizes / font_size | 界面尺寸与字号(界面内 Ctrl+=/-/0 可调) |
| app | theme | 启动主题 dark/light/用户主题 id; 界面切换见 [主题说明](theme.md) |
| organize | categories / fallback_category | 整理规则: 类别 -> 扩展名 |
| schedule | semester_start / week_count | 学期第 1 周的周一(YYYY-MM-DD)与总周数; 填写后界面显示学期周次 |
| fileops | trash_dir | 文件页删除的回收站目录; 留空用系统回收站(WSL 建议自建目录) |
| learn | download_dir | 学堂下载根目录; 留空用 data/learn |
| ai | 预算/页数/超时/保留条数等 | AI 工具调优项(base_url/model/api_key 在 AI 页签配置) |

常用项不必手工编辑 yaml, 两个入口都会写入用户层并立即生效(GUI 会话内
热改项当场刷新):

- GUI: 标题栏齿轮菜单 -> "设置..." 对话框
- CLI: `config` 查看生效配置, `config-set <键> <值>` 修改单项

```bash
python cli.py config
python cli.py config-set schedule.week_count 18
python cli.py config-set fileops.trash_dir "data/trash"
```

可配置键即上表中的用户可改项(app.title/window_size 等启动布局项除外);
`organize.categories` 为多值结构, 请在 GUI 设置对话框的整理页编辑.

用户数据目录(~/.local/share/shuimu/config.yaml)的同名配置优先级更高, 适合放本机专属路径; 设置对话框与 config-set 写的正是这一层, 与低层同值的键会在保存时自动移除覆盖.
