# 插件: 校园账户登录(campus)

经 WebVPN 与清华统一认证(id.tsinghua.edu.cn)登录, 获取本人信息; 为网络学堂等后续校园服务提供会话. 属 network 插件: **默认禁用, 启用即授权联网**; 不启用不影响任何本地功能.

## 启用

```bash
python cli.py plugin-enable campus --yes   # --yes 跳过联网授权确认
```

或 GUI 右栏"校园"页签的启用按钮(弹确认框). 启用状态保存在本机, 禁用用 `plugin-disable campus`.

## 登录

**CLI**(密码交互输入, 绝不经过命令行参数):

```bash
python cli.py campus-login 20231234567     # 学号也可省略, 交互输入
python cli.py campus-status               # 会话状态与本人信息(默认联网校验)
python cli.py campus-status --no-check    # 只读本机会话, 不联网
python cli.py campus-logout               # 清除会话(设备指纹保留)
```

**GUI**: 右栏"校园"页签登录表单(密码掩码输入), 需要二次认证时弹出对话框: 选方式 -> 发送验证码 -> 输入 -> 可勾选"信任此设备".

## 拉取教学日历

登录后可一键把信息门户的个人课表拉进日程(与"个人校历"页面另存 HTML 导入同语义: 替换课程段, 手动事件与待办不动, 联排自动合并):

```bash
python cli.py campus-calendar
```

GUI 入口在右栏"日程"页签的"从门户拉取..."按钮. 学期范围取自 `config.yaml` 的 `schedule.semester_start` 与 `week_count`, 未配置会提示. 会话失效时提示重新 `campus-login`.

## 刷新课程名录 (2026-11-28)

从信息门户的"开课信息"(教务处)应用拉取**全校开课名录**, 存为本机缓存 `data/course-catalog.yaml` (按学期分段, 按课程名去重). 云盘插件的目录匹配用它把"是一门课但本地还没建"的目录识别出来, 因此**不要求先建课程**:

```bash
python cli.py campus-catalog-refresh                       # 当前学期 (约几分钟, 逐页拉取)
python cli.py campus-catalog-refresh --semester 2025-2026-3   # 指定学期, 可重复多学期累积
python cli.py campus-catalog                               # 只读查看缓存状态 (不联网)
```

- 缺省拉取**最近一组可用学期** (当前学期 + 往前共 4 个, 恰好覆盖最近的秋/春/夏); 服务端只保留约一年, 已清档或未发布的学期拉到空结果自动跳过提示; 显式 `--semester` 时空结果同样跳过
- 名录**只增不减** (增加式维护): 重复刷新与跨学期累积都保留既有课程条目, 不因新学期不再开课而删除
- 读取纯本地: 名录只在刷新时联网 (campus 插件的显式授权), 云盘浏览匹配不再联网
- GUI 入口在右栏"校园"页签 (已登录页) 的"刷新课程名录"按钮, 逐页显示进度

## 二次认证(2FA)

账号开启二次认证时, 登录与门户漫游都可能要求验证(未信任设备每个应用授权都会再要一轮). 非交互场景可预置:

```bash
python cli.py campus-login --method sms --code 123456
# 方式: sms(短信) / wechat(微信) / totp(动态口令, 无需发送)
```

## 信任此设备

勾选(或 `--trust`)后, 本机指纹被记入账号的可信设备列表, 之后漫游新应用免二次认证.

- 本地保存的只有一个随机生成的设备标识(`data/campus-fingerprint`, 登出也保留), 不含隐私信息
- 服务端记录可在统一认证个人中心的可信设备管理里删除(设备名显示"水木工作台"); 修改密码通常也会使全部可信设备失效
- 想在本机"取消信任": 删除上述指纹文件即可(下次生成新标识, 等效未信任)
- 可信设备数量有服务端上限, 满了会静默失败, 不影响登录

## 数据与隐私

- **密码与验证码永不落盘, 不入留痕**, 只存在于登录瞬间的内存
- 本机持久化仅有: 会话 cookie 与本人信息缓存(`data/campus-session.json`, 权限 0600, gitignore)与设备指纹
- 登出清除会话文件, 指纹保留(下次登录维持信任)
- 登录为同步调用, 网络慢时界面短暂等待; WSL 系统时间偏差会导致 HTTPS 证书校验失败, 遇到网络异常先校时

## 通用插件入口

不依赖专属子命令, 也可以经通用入口运行(结果以 findings 表格呈现):

```bash
python cli.py plugin-run campus --set action=status
python cli.py plugin-run campus --set action=login --set username=20231234567
```

密码参数类型为 secret, 输入与留痕时自动脱敏.
