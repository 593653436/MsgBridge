# MsgBridge

让 **Foxmail 直接打开 `.msg` 邮件**，版式和原件一致 —— 双击就好，看不出中间转过。

Windows 上收到 `.msg` 附件，用 Foxmail 打开只会得到一个空邮件、`.msg` 被当成附件挂上去；双击邮件里的 `.msg` 附件更是只弹出一个文件夹。MsgBridge 把这件事补上：拦截 `.msg` 的打开动作，转成标准 `.eml`，再交给 Foxmail 原生渲染。

当前版本：**1.1.1**（2026-11-26）

## 它做了什么

```
双击 x.msg ──► Windows 查 .msg 关联 ──► MsgBridge.exe "x.msg"
                                          │
                                          ├─ 转成 eml（正文/内嵌图/附件/日期全保留）
                                          └─ 调 Foxmail.exe "缓存/xxx.eml"
                                                │
                                                └─► Foxmail 原生邮件窗口
```

两种来源都覆盖：

| 来源 | 说明 |
|---|---|
| 本地 `.msg` 文件 | 双击直接打开 |
| **邮件里的 `.msg` 附件** | Foxmail 自己的动作是「落地到 Temp\Attach + 弹出文件夹」，无法拦截，所以由托盘里的监听器盯着那个目录，发现新文件就自动转换并调起 Foxmail |

## 安装

从 [Releases](../../releases) 下载 `MsgBridgeSetup.exe`（约 30 MB，单文件，**无需管理员权限**）。

1. 双击运行，点「安装」
2. 装到 `%LOCALAPPDATA%\MsgBridge`（约 35 MB），写入用户级注册表（`HKCU`），不动系统目录
3. 装完托盘出现图标，右键可退出
4. 卸载：开始菜单 → MsgBridge → 卸载 MsgBridge

**前提**：目标机器上已安装 Foxmail。没有的话双击 `.msg` 会弹窗提示先安装。

### 升级已安装的旧版本

下载 Release 里的 `MsgBridge-<版本>-update.zip`，解压到任意位置，双击里面的 `更新到<版本>.cmd`：

- 停掉正在运行的 MsgBridge
- 把旧 `app` 目录改名成 `app.bak-<时间>` **保留不删**
- 释放新版本、重启托盘
- 缓存、日志、注册表关联都不动

想回滚就把 `app` 删掉、把 `app.bak-<时间>` 改回 `app`。也可以直接重跑安装包覆盖安装。

## 实测数据

| 项 | 数值 |
|---|---|
| 单封转换（500 KB 正文 RTF） | 约 0.06 s（1.0 版是 2.7 s） |
| 单封转换（200 KB 正文 RTF） | 约 0.015 s（1.0 版是 0.9 s） |
| 缓存命中 | < 0.05 s（不再加载解析库） |
| 双击到 Foxmail 窗口出现 | 约 0.7 s（0.1 进程启动 + 0.15 导入/解析 + Foxmail 自身开窗 0.3–2.9 s） |
| 安装体积 | 安装包约 30 MB / 装完约 35 MB（1.0 版是 46 MB / 133 MB） |
| 常驻内存 | 约 25 MB，无窗口，只有托盘图标 |
| 转换成功率 | 18 / 18 可解析样本全部成功（含带 12 张内嵌图 + 6 个 PDF 的件） |

**剩余的大头是 Foxmail 自己创建读信窗**（实测 0.3–2.9 s，开的窗口越多越慢），这一层在 Foxmail 内部，外部改不了。

### 自己量一下慢在哪

```
MsgBridge.exe --selftest "C:\path\to\x.msg"
```

结果写到 `%LOCALAPPDATA%\MsgBridge\selftest.txt`，含 `proc_age_ms`（exe 启动）/ `import_ms`（加载解析库）/ `build_ms`（转换）/ `total_ms`。

双击打开一次后，`%LOCALAPPDATA%\MsgBridge\log.jsonl` 里那条 `result: ok` 会多带两个字段：

- `detect_ms` —— 投递命令到 Foxmail 窗口出现
- `guard_ms` —— 之后抢前台的时间（用户看不见）

## 已知限制

- **正文排版靠自研的 RTF 解封装（`fastrtf.py`）还原 `{\*\htmltag}` 里的原始 HTML**，输出与 RTFDE 逐字节一致；遇到它拆不出来的文件会自动回退到 RTFDE，再不行退回纯文本。少数第三方归档工具写出的 `.msg` 里 RTF 流不是标准 `MS-OXRTFCP` 封装（缺 `MELA` 签名），这类文件只能取到纯文本。
- Foxmail 双击 `.msg` 附件时会先弹一次「Attach」文件夹，这是它的固定行为，程序只能事后把它关掉，所以会闪一下。
- 文件关联写在 `HKCU`。如果用户手动在「设置 → 默认应用」里指定过 `.msg`，Windows 会写 `UserChoice` 并做哈希校验，注册表直接改是无效的，需要走一次「打开方式 → 始终使用」。
- 安装包用 PyInstaller 打包，部分国产安全软件可能对未签名的 exe 报警。

## 从源码构建

```powershell
pip install -r requirements.txt

# 一次跑完：主程序（onedir）→ payload.zip + 更新包 → 安装程序（onefile）
powershell -ExecutionPolicy Bypass -File build.ps1
```

产物：`dist2\MsgBridgeSetup.exe`、`MsgBridge-<版本>-update.zip`。

拆开跑：

```powershell
pyinstaller MsgBridge.spec --noconfirm --clean --distpath dist --workpath build
python package.py                                    # payload.zip + 更新包
pyinstaller MsgBridgeSetup.spec --noconfirm --clean --distpath dist2 --workpath build2
```

想沿用 Foxmail 的图标（仅供自用/内部部署）：把 `foxmail.ico` 放到项目根目录，
用 `build.ps1 -FoxmailIcon` 构建，或设置环境变量 `MSGBRIDGE_ICON` 指向 `.ico`。

## 代码结构

| 文件 | 作用 |
|---|---|
| `app_entry.py` | 统一入口：带路径 → 转换并打开；`--watch` → 托盘 + 监听；`--selftest` → 只转换并记耗时 |
| `msgbridge.py` | 转换 + 找 Foxmail + 调起 + 窗口前置 + 日志 |
| `msg2eml2.py` | `.msg` → `.eml`，组 `multipart/related` 让内嵌图回原位；逐字段容错 |
| `fastrtf.py` | 快速还原 RTF 包裹的 HTML（与 RTFDE 等价，快 40–100 倍） |
| `rtf_lz.py` | MS-RTF 的 LZFu 解压（快速版，带长度/RTF 头校验） |
| `watchdog.py` | 监听 Foxmail 的 `Temp-*\Attach`，带启动基线、速率闸、去重台账 |
| `tray.py` | 托盘图标与右键菜单 |
| `setup_ui.py` | 带进度条的安装/卸载界面 |
| `package.py` | 打包 payload.zip 与「更新包」（旧目录改名保留，不删数据） |
| `MsgBridge.spec` / `MsgBridgeSetup.spec` | PyInstaller 构建描述（已剔除运行期不用的 numpy/PIL 等） |
| `tools/compare_rtfde.py` | 维护者工具：逐字节比对 `fastrtf` 与 RTFDE 的输出 |
| `extract_icon.py` | 从 exe 里导出多尺寸 `.ico`（构建期工具） |
| `make_icon.py` | 绘制本项目图标并导出多尺寸 `app.ico` |

日志：`%LOCALAPPDATA%\MsgBridge\log.jsonl`（每次调用一行）、`watch.jsonl`（监听器）、`selftest.txt`（自测）。

## 许可

代码以 **MIT** 发布，见 [LICENSE](LICENSE)。

第三方依赖：`extract-msg`（MIT）、`olefile`（BSD-2-Clause）、`RTFDE`（LGPL-3.0）、`compressed-rtf`（MIT）、`Pillow`（MIT-CMU）。

`app.ico` 是本项目自绘的图标（深蓝圆角方块 + 白色信封 + 折角），随 MIT 一并授权，可自由修改替换。

如果你希望 `.msg` 文件在资源管理器里继续沿用 Foxmail 的图标（便于用户识别成「邮件」），把那枚 `.ico` 放到项目根目录命名为 `foxmail.ico`，然后用 `build.ps1 -FoxmailIcon` 构建 —— **该图标属于腾讯，不在 MIT 授权范围内**，只建议在自己的机器或内部部署里这样用。