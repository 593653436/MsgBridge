# MsgBridge

让 **Foxmail 直接打开 `.msg` 邮件**，版式和原件一致 —— 双击就好，看不出中间转过。

Windows 上收到 `.msg` 附件，用 Foxmail 打开只会得到一个空邮件、`.msg` 被当成附件挂上去；双击邮件里的 `.msg` 附件更是只弹出一个文件夹。MsgBridge 把这件事补上：拦截 `.msg` 的打开动作，转成标准 `.eml`，再交给 Foxmail 原生渲染。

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

从 [Releases](../../releases) 下载 `MsgBridgeSetup.exe`（约 46 MB，单文件，**无需管理员权限**）。

1. 双击运行，点「安装」
2. 装到 `%LOCALAPPDATA%\MsgBridge`，写入用户级注册表（`HKCU`），不动系统目录
3. 装完托盘出现 Foxmail 图标，右键可退出
4. 卸载：开始菜单 → MsgBridge → 卸载 MsgBridge

**前提**：目标机器上已安装 Foxmail。没有的话双击 `.msg` 会弹窗提示先安装。

## 实测数据

| 项 | 数值 |
|---|---|
| 单封转换（0.5 MB 邮件） | 0.6–1.5 秒 |
| 缓存命中 | < 0.3 秒 |
| 安装体积 | 133 MB（含一份卸载器副本） |
| 常驻内存 | 约 25 MB，无窗口无托盘菜单时常驻 |
| 转换成功率 | 样本 21 封全部成功（含第三方归档工具产出的降级件） |

## 已知限制

- **`.msg` 正文由 RTF 承载时，排版还原依赖 `extract_msg` 对 `{\*\htmltag}` 的提取**。少数第三方归档工具写出的 `.msg` 里 RTF 流不是标准 `MS-OXRTFCP` 封装（缺 `MELA` 签名），这类文件的排版无法还原，只能取到纯文本。
- Foxmail 双击 `.msg` 附件时会先弹一次「Attach」文件夹，这是它的固定行为，程序只能事后把它关掉，所以会闪一下。
- 文件关联写在 `HKCU`。如果用户手动在「设置 → 默认应用」里指定过 `.msg`，Windows 会写 `UserChoice` 并做哈希校验，注册表直接改是无效的，需要走一次「打开方式 → 始终使用」。
- 安装包用 PyInstaller 打包，部分国产安全软件可能对未签名的 exe 报警。

## 从源码构建

```powershell
pip install -r requirements.txt

# 1) 主程序（单目录，供安装包内嵌）
pyinstaller app_entry.py --name MsgBridge --windowed --onedir ^
  --icon app.ico --collect-all extract_msg --collect-all RTFDE --collect-all compressed_rtf

# 2) 把 dist\MsgBridge 打成 payload.zip
python -c "import zipfile,os;r=r'dist\MsgBridge';z=zipfile.ZipFile('payload.zip','w',zipfile.ZIP_DEFLATED);[z.write(os.path.join(d,f),os.path.relpath(os.path.join(d,f),r)) for d,_,fs in os.walk(r) for f in fs];z.close()"

# 3) 安装程序（单文件）
pyinstaller setup_ui.py --name MsgBridgeSetup --windowed --onefile --icon app.ico ^
  --add-data "payload.zip;." --add-data "app.ico;."
```

产物在 `dist2\MsgBridgeSetup.exe`。

也可以直接用 `build.ps1`。

## 代码结构

| 文件 | 作用 |
|---|---|
| `app_entry.py` | 统一入口：带路径 → 转换并打开；`--watch` → 托盘 + 监听 |
| `msgbridge.py` | 转换 + 找 Foxmail + 调起 + 窗口前置 + 日志 |
| `msg2eml2.py` | `.msg` → `.eml`，组 `multipart/related` 让内嵌图回原位 |
| `watchdog.py` | 监听 Foxmail 的 `Temp-*\\Attach`，带启动基线、速率闸、去重台账 |
| `tray.py` | 托盘图标与右键菜单 |
| `setup_ui.py` | 带进度条的安装/卸载界面 |
| `extract_icon.py` | 从 exe 里导出多尺寸 `.ico`（构建期工具） |
| `make_icon.py` | 绘制本项目图标并导出多尺寸 `app.ico` |

日志：`%LOCALAPPDATA%\MsgBridge\log.jsonl`（每次调用一行）、`watch.jsonl`（监听器）。

## 许可

代码以 **MIT** 发布，见 [LICENSE](LICENSE)。

第三方依赖：`extract-msg`（MIT）、`olefile`（BSD-2-Clause）、`RTFDE`（LGPL-3.0）、`compressed-rtf`（MIT）、`Pillow`（MIT-CMU）。

`app.ico` 是本项目自绘的图标（深蓝圆角方块 + 白色信封 + 折角），随 MIT 一并授权，可自由修改替换。

如果你希望 `.msg` 文件在资源管理器里继续沿用 Foxmail 的图标（便于用户识别成「邮件」），把那枚 `.ico` 放到项目根目录命名为 `foxmail.ico`，然后用 `build.ps1 -FoxmailIcon` 构建 —— **该图标属于腾讯，不在 MIT 授权范围内**，只建议在自己的机器或内部部署里这样用。
