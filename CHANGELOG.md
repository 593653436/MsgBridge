# 更新记录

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