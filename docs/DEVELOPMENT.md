# 开发说明

## 结构

- `app.py`：Flask + pywebview 入口，API 注册、窗口/更新/通知
- `core/engine.py`：一趟冒险的状态机
- `core/capture.py` + `capworker.py`：采集卡子进程/共享内存
- `core/ocr.py` + `templates.py`：ROI OCR 与 .IL 模板匹配
- `core/launcher.py`：调用 `vendor/pokeldn/bin/swsh_host.py` 开房
- `core/padservice.py` / `pad.py`：手柄服务与注入
- `core/paths.py`：所有路径的唯一入口
- `core/sprites.py`：宝可梦图片按需下载
- `core/updater.py`：安装版在线更新
- `ui/`：前端（运行/宝可梦/设置）
- `core/profiles.py`：每只物种/每条预设的配置与统计（当前 schema v6）；`upsert` 保留服务端统计/时间轴，`load` 返回深拷贝视图
- `core/guard.py`：过载/卡死保护；它调用 `engine.stop(user=False)`，属于异常保护停机而非用户主动停止
- `core/settings.py`：默认设置；通知开关和 `debug.boss_judge_shot` 在这里定义

## 路径

- 安装版程序：`%LOCALAPPDATA%\Programs\MaxLairHelper`
- 安装版数据：`%LOCALAPPDATA%\MaxLairHelper`
- 便携版：程序目录 + `data\`
- 资源：`resources/`（只读）
- 开房：`vendor/pokeldn/`

不要在任何业务代码里手写 `运行/`、`资源/`、`外部/`；统一用 `core/paths.py`。

## 两条底线

见 [`AGENTS.md`](../AGENTS.md)：

1. 神兽闪 → 立即停手，不按键；按开关退出/停止
2. 神兽（无论闪不闪）绝不带走
3. 性能优先

改 `engine.py` 的结算/带走/恢复逻辑前必须重读。

## 测试

- 隔离自动测试：在源码根目录运行 `python -m unittest discover -s tests -v`。测试只访问本机临时 HTTP 服务、使用假手柄/假进程，不连接真实 GitHub、采集卡或手柄。
- 不要在正在使用正式版时直接启动源码正常模式或源码测试模式；先确认隔离方式。需要看点图时先备份，测试数据用临时 `MAXLAIR_DATA_DIR`，不碰正式用户数据。
- 演练：设置里开「演练」不发按键；真机实跑由用户确认安排，便携版/安装版重点验证神兽闪光停手、不带走时落位、结算检查、开房 COM 口。

## 版本

`app.py` 的 `APP_VERSION` 是唯一版本来源；构建脚本校验。

## 接手地图：运行身份、配置保存与显示

- `Api.engine_start(profile_id)` 从 `ProfileStore.load()` 取独立副本传给 `Engine.start(profile)`；运行线程的权威对象是 `engine.profile`，不是前端 `S.currentId`。
- 前端 `S.currentId` / `gd_active` 只表示“下次开始选谁”，`S.editingId` 表示“配置抽屉正在看谁”。`pasteCurrentConfig` / `profile_save` / `openCfgFor` 不得改运行身份；`pickProfile` 在 `engine.running` 时拒绝切换，运行中也禁止删除当前上阵预设。
- `Api.state()` 只读返回 `run_profile`（id/name/species/seed/preset_name，仅真正 running 时非空）。`ui/app.js::shownProfile(s)` 让运行页、页眉、悬浮窗、小窗显示该快照；`activeProfile()` 仍按本地选择，供准备阶段与配置编辑使用。
- 若排查“编辑其他宝可梦后标题不对”：先查 `engine.log` 本次 `开始：<名字>`、host `legendary` 和 `profiles.json` 的 `updated`；再确认页面 `run_profile`。只改显示通常不是后台被换。回归见 `tests/test_profile_edit_isolation.py`。

## 接手地图：结算验闪 / 采集 / 手柄 / 开房

- **结算不把断帧当失败**：`_stage_settle` 中 `_frame() is None` 时记录“结算识别暂停”，允许采集恢复等待，最多 90 秒；恢复后补回识别预算。`_allow_capture_wait` 只用于这段等待，让 `_check()` 暂不触发通用 40 秒 stale 停止。测试：`test_settle_capture_recovery.py`（恢复后识别、确认未闪继续、真实未知页面安全停、持续无帧安全停）。
- **开菜单时序**：`_stage_settle` 识别成标题后固定 `_sleep(1000)`，`_open_detail` 再 `_stable(500, ...)`，首次 A 后短等菜单；仅当整屏 `_screen_pixels` 与原列表一致、`_menu_pixels` ROI 一致、列表标题仍在且无菜单/详情/离开确认，才重按同一个 A 一次。画面变了但 OCR 漏读绝不重按。测试：`test_open_detail_menu_retry.py`。
- **手柄**：`core/pad.py::call` 对 `ConnectionError` 和明确 BLE 链路失联回复各给一次恢复机会；`PadClient.tap` 的松开仍单独尽力重发中性报告。`recovery_count` 增长时 `Engine.press` 记录“手柄蓝牙瞬断一次”。只有错误文本是 `disconnected` / `not connected` / `no POKELDN-PAD found` 才重试；超时可能有副作用，必须原样抛。测试：`test_pad_recovery.py`。
- **开房**：`HostLauncher.start` 启动后观察 1.2 秒，子进程若秒退就 join reader、读尾日志、写 `last_error` 并返回 False；`startup_error_from_log` 把 `could not open port 'COM5': PermissionError(13)` 翻译成“COM5 被其他程序独占”。`_read` 用 `proc.wait(timeout=1)` 回收真实返回码，异常退出保留原因。`Api._ensure_host` 因此能按原有重试立即再试。测试：`test_host_startup_detection.py`。

## 接手地图：日志、通知、诊断截图

- **日志入口**：安装版看 `%LOCALAPPDATA%\MaxLairHelper\logs\engine.log`，轮转为 `engine.1.log`；`app.log` 是启动/HTTP 简要，`capworker.log` 是采集子进程。`engine.log` 的 `[see]`=识图结论，`[act]`=已成功发给手柄客户端（不等于 Switch 一定接受），`[info]`=流程/状态，`[warn]`=保守分支/恢复，`[error]`=停机原因。开房原始输出带 `[host]` 前缀。
- **日志诊断关键词**：`结算识别暂停`=等采集恢复；`采集画面已恢复（无新帧约 N 秒）`=重新识别；`结算列表已识别：固定等满 1 秒，并确认画面稳定后再按 A 打开详情`=等待动画并防吞键；`按 A 后没有识别到菜单，但画面不能确认仍是原结算列表`=拒绝补按；`第一次按 A 后画面仍是原结算列表` + `只重按同一个 A 一次`=整屏确认未变后的唯一补按；`手柄蓝牙瞬断一次`=pad 层恢复；`自动重连失败`=恢复失败；`开房进程启动后立即退出`/`COM5 被其他程序独占`=开房秒退；`停机告警已交给后台进程发送`=新兜底邮件。
- **神兽判定截图**：设置 `debug.boss_judge_shot` 默认 False；`Engine.set_boss_judge_shot` 热更新；`_settle_with_shiny` 在每个 `i == boss_idx` 的 `_hit(("闪光",))` 之前调用 `_save_boss_judge_shot`。输出 `paths.boss_judge_dir()`，不影响判闪。它是调试图，不是 `captures/` 的真实闪光证据。测试：`test_boss_judge_shot.py`。
- **通知事件**：`Engine._notify(kind, ...)` 只负责去重并回调 app；app `_on_notify` 决定开关/内容/发送。`incomplete`=仅闪检流程未完成；`stopped_unrecovered`=最终异常停机未恢复。`Engine._run` finally 只在非演练、非手动停止、非正常结束、确有异常原因时上报 stopped；若本轮 `_notified` 中专属类别已开启，app 跳过通用邮件；专属开关关闭时仍由通用兜底发。boss/stopped 用 `_notify_detached` 脱离发送，normal/incomplete 后台线程。测试：`test_unrecovered_stop_notify.py`、`test_diagnostics_and_notifications.py`。
- **分类清理**：`Api.DIAG_SCOPES=("logs","dialog","boss_judge","updates")`；`_diag_scope_tuple` 接受 `all`、单字符串或勾选 key 列表并拒绝未知/混合保护项。`logs_info` 返回每类 `label/bytes/files/cleanable/desc`，前端 `_diagSelected` + `syncDiagButtons` + `cleanDiagnostics`。保留 `captures/sprites/webview/backups`；运行中禁止；更新中/选中更新包保护。`logs` 的内存面板另有“清空本页日志”，不等于清磁盘。测试：`test_diagnostics_and_notifications.py`。

## 验证入口（AI 接手）

- 全量：用带 cv2 的运行环境 `python -B -W error::ResourceWarning -m unittest discover -s tests -v`；离线无硬件测试依赖见 `tests/`，不得改成连接真实硬件。
- 本仓库 `0.4.14` 正式版累计测试：基线回归 + v5～v12 热修专项；发布前全部 `OK`。重点专项：`test_settle_capture_recovery.py`、`test_open_detail_menu_retry.py`、`test_boss_judge_shot.py`、`test_diagnostics_and_notifications.py`、`test_unrecovered_stop_notify.py`、`test_pad_recovery.py`、`test_host_startup_detection.py`、`test_profile_edit_isolation.py`。
- 任何修复都同步三处：代码里说明为什么这样判断；`docs/RELEASE_NOTES.md` 写用户能感知的变化；`tests/` 留可复现断言。内部交接/事故时间线只写本地，不提交公开仓库或打进包。
