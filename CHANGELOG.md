# 更新记录

## 1.2.0 — 2026-12-10

### 打开与运行速度全面升级

- **31 KB 纯 Win32 原生极速转发器（`MsgBridgeOpen.exe`）+ 热常驻 `WM_COPYDATA` IPC**：
  - 双击 `.msg` 由原生零依赖转发器在 ~6 ms 内将路径与前台权限交接给常驻 `--watch` 守护进程，彻底消除每次双击的 PyInstaller/Python 冷启动与模块冷导入开销；守护未运行时自动无感回落到独立 `MsgBridge.exe`。
  - 常驻守护增加单实例锁与后台预热（预加载核心解析模块、头解析器与 Foxmail 路径缓存）。
- **附件监听改用 `ReadDirectoryChangesW` 事件驱动 + 异步非阻塞（`watchdog.py`）**：
  - 替代原有的 0.4s 定时 `glob` 轮询与跨轮等待，文件落盘 ~1.5 ms 触发、~70 ms 稳定后即转换，附件打开延迟减少约 500–700 ms。
  - Foxmail 进程保活改用 `OpenProcess(SYNCHRONIZE)` + `WaitForSingleObject`，待机零扫盘、零全进程快照。
  - 附件转换与 2.5s 前台守卫全部异步化，连点多封附件不再串行卡顿。
- **纯 `olefile` 主解析器（`fastmsg.py`）+ 直出 MIME 拼接（`msg2eml2.py`）**：
  - 主路径不再导入 `extract_msg`，有 `PR_HTML` 时跳过冗余 RTF 解压，二进制附件/内嵌图改用 C 级 `base64.encodebytes` 直接拼装，20 份实测样本批量转换再提速 ~2 倍、冷导入提速 ~3 倍。
  - 构建剔除 `extract_msg` / `lxml` / `tzdata`（604 个文件）等无用依赖，目录文件数与安装体积大幅缩减。
- **热路径减负**：
  - 新增 L1 `(path, size, mtime_ns)` 缓存快查，缓存命中跳过全文件 SHA-1；`_eml_subject()` 改为仅读前 32 KB 邮件头（新鲜转换时直接透传主题）；窗口探测改为 PID 集合快筛 + 40 ms 轮询；`_ppid_info()` 移出打开关键路径。

### 修复

- 修复 Foxmail 正占用旧缓存 `.eml` 时重转触发 `os.replace` `PermissionError (WinError 5)` 的问题。
- 修复托盘「关于」弹窗版本号写死 `1.0` 及缺少 `foxmail.ico` 时未回退 `app.ico` 的小问题。

## 1.1.1 — 2026-11-26

### 修复

- **部分 `.msg` 双击报 `'gbk' codec can't decode byte 0xa1` 打不开。**
  根因：正文 RTF 里出现了 `\'a1\'88`（GBK 不认、只有 GB18030 认的双字节）和单个
  `\'a0`（不换行空格），RTFDE 用字体代码页严格解码时抛 `UnicodeDecodeError`，
  `htmlBody` 整个属性失败，弹「转换失败」。
  修法三层：新增 `fastrtf.py` 自己按 RTF 语义还原 HTML（解码走「严格 → 同族编码
  → 单字节兜底」，永不抛异常）；兜底路径给 RTFDE 打同样的解码补丁；正文、纯文本、
  头、附件逐字段容错，单个附件坏掉不再毁整封邮件。

### 提速

- 正文解析不再走 RTFDE 的 lark 语法树：500 KB 正文 2.76 s → 0.06 s，200 KB
  0.91 s → 0.015 s（约 45–60 倍），输出与 RTFDE **逐字节相同**。
- 压缩 RTF 解压重写（`rtf_lz.py`）：500 KB 388 ms → 87 ms。
- 缓存命中时不再导入解析库，省约 150 ms。
- 安装体积 133 MB → 35 MB（构建时剔除运行期不用的 numpy / PIL / lxml 等）。

### 其它

- 新增 `MsgBridge.exe --selftest "x.msg"`，把启动/导入/转换耗时写进
  `%LOCALAPPDATA%\MsgBridge\selftest.txt`。
- 日志新增 `proc_age_ms` / `import_ms` / `detect_ms` / `guard_ms` 分段计时。
- 修复旧版「Foxmail 窗口已出现但标题未刷新」时 3 秒后重投一次、导致多开一封的问题。
- 新增「更新包」：旧 `app` 目录改名成 `app.bak-<时间>` 保留，缓存/日志/关联不动，可回滚。

## 1.1.0 — 2026-11-04

- 换成项目自绘图标 `app.ico`（不涉及第三方素材），镜像里含多尺寸。

## 1.0.0 — 2026-11-04

- 首个公开版本：`.msg` 关联接管、RTF/HTML 正文还原、内嵌图 `cid:` 重绑、
  附件保留、托盘监听 Foxmail 的 Attach 目录（覆盖邮件内 `.msg` 附件场景）、
  交互式安装/卸载器。