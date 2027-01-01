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

## 接手地图：结算验闪 / 选球 / 采集 / 手柄 / 开房

- **采集断帧统一等待，不自动停**：引擎普通循环超过约 3 秒没有新帧、按键前没有新鲜画面、结算识别没有画面时，都进入 `Engine._wait_for_capture_recovery()`。等待期间不识别、不按键、不触发自动停止；逻辑时钟 `_capture_wait_total` 与界面时钟 `_capture_wait_active_total` 冻结，恢复后自动继续，仍用原识别预算。进入时一条 warn、恢复时一条 info，不按重试次数刷屏；只有用户手动停止才以 `StopRequested` 结束这段等待。`_capture_waiting` 为真时 `LoadGuard` 跳过 8 分钟卡死判断；普通循环 stale 判断也不再抛“40 秒无新帧”，结算不再 90 秒自动停。旧的 `_allow_capture_wait` 已移除，不要再恢复。测试：`test_settle_capture_recovery.py`（等待冻结/恢复/手动停止/结算超过旧 90 秒仍等待/真实未知页安全停/恢复后验闪）、`test_guard_capture_wait.py`。
- **采集看门狗只重连**：`Api._cap_watch_tick` 只调用 `capture_restart(quiet=True)` 和记录状态变化，绝不调用 `engine.stop()`；退避 `CAP_WATCH_BACKOFF=(5,10,20,30,60,120,240,300)`，之后每 300 秒重试，不设放弃。进入无帧只 warn 一次，恢复只 info 一次，重连过程内部不逐条写日志。测试：`test_cap_watchdog.py`。
- **选球保底与移动后识别**：实机截图的 OCR 原文是「竞赛球×700」，旧 `BALL_NAMES` 只有 25 项且缺竞赛球/贵重球/公园球，OCR 明明读到了字却被解析成空串；v8 还在单个位置读空时提前停止。现在 `BALL_NAMES` 已补到 28 项，界面选球器 `ui/app.js::BALLS` 也必须同步（v10 才补上界面，回归会直接比对两边集合，别只补引擎）。`_read_ball_name_settled()` 每次移动后原位轮询、`_read_ball_name(fresh=True)` 通过 `_ocr_here(..., force=True)` 绕过页面 OCR 缓存，连续两次读到同一球名才确认。`_pick_ball()` 遇到单个位置读空**继续扫**，记录读过的球名，绕回已读过球名才结束；只有整圈都读不出任何球名（`BALL_SCAN_MAX` 上限内）才清空 `_last_ball` 并停止。没找到指定球不算停止条件；`_choose_ball_for_throw()` 使用绕回/继续扫描后确认到的当前球，只有当前球名无法确认时才 `StopRequested`——不允许 `or "第一颗"` 盲投。路线节点与最终捕获的 `ball_name` 独立。测试：`test_ball_selection_fallback.py`。
- **极巨化后的极巨招式菜单**：极巨化确认后，极巨招式行的 Y 位置由 `_MOVE_CURSOR_MAX_Y` 覆盖，普通招式行用 `_MOVE_CURSOR_NORMAL_Y`；换行动画明显慢于普通招式菜单。实机失败截图 `move_select_retry_221154/221700` 里光标已经到达目标极巨招式，但旧 `_step_move` 的 `_stable_move_cursor(query_timeout=2.4)` 误判不稳定并按 B 退回，命令栏约 56 秒后才恢复。现在方向键后先原地等 4.5 秒，仍不稳再等 0.4 秒重读 2.8 秒；期间只重读、不追加方向键、不按 A；最终确认也等 4 秒。回归：`test_float_progress_runtime.py::test_dynamax_move_step_retries_stable_read_without_extra_direction`。
- **开房方式交互与局域网按需授权**：界面统一写「本地局域网开房 / 板子开房」，右上角状态下拉和设置页共用 `ui/app.js::paintHostMode / switchHostMode`。切换不弹二次确认，先给「已切换至本地局域网 / 已切换至板子」反馈，再保存 `host.use_lan`；页面加载时只允许对本地局域网做一次只读 `lan_firewall_probe` 预检，只有用户主动切换/点击本地局域网且权限尚未确认，或明确点「申请授权」时，才调用 `api("lan_firewall_ensure", [], 180000)`；已放行后再点同一种方式必须直接返回，不重复探测、不重复弹 UAC。开始刷/按当前方式开房前只读已确认状态，不得重新检查。启动、轮询、切换板子都不得调用授权。后端 `app.py::lan_firewall_ensure` 调 `core/lan_firewall.py::ensure`：先只读探测；无阻止且已有有效 UDP 放行（或本进程已是管理员）时不弹 UAC；否则请求一次 UAC。授权脚本只处理 `settings.python_exe` 的精确路径：只停用 UDP/全部协议入站阻止规则（不删除），只新增 UDP 30000/40000/49152-49155、RemoteAddresses=LocalSubnet、Profiles=7 的允许规则；不按名字删除其它规则，不改整机配置。局域网模式不要求开房板/密钥；设置区必须提示 Switch 游戏「设置」界面同时按 L + R + 按下左摇杆开启本地功能。测试：`test_lan_firewall_and_ui.py`。
- **局域网真实连接状态与模式同步（v13）**：`core/launcher.py::HostLauncher.status` 从 swsh_host 日志提取 `process_use_lan / lan_stage / lan_broadcast_seen / lan_connected`；界面顶部计数与状态以真实阶段为准，等待 Switch 广播/只收到广播/上次没收到广播/旧方式房间都不能显示成“可以开始 3/3 就绪”。`app.py::state` 暴露 `running_use_lan / mode_mismatch`；`_host_current_for_trip` / `_host_prestart` 按实际启动方式拒绝复用旧房间并按新方式重开。`app.py::lan_diagnostics` + `ui/app.js::runLanDiagnostics` 只读检查权限、UDP 30000、实际进程方式、本机 IPv4、只读 ARP 里的 Nintendo 设备和 Switch 广播阶段，不申请管理员权限。界面右侧权限/连接状态区、Switch 分步提示和只读预检/不重复 UAC 的回归见 `test_lan_firewall_and_ui.py`。
- **Switch 本地模式组合键与等待横幅（v14）**：`ui/app.js::lanComboAction` 通过 `pad_tap` 把 `["L","R","LSTICK"]` 放进同一份手柄报告（掩码 0x0430），设置页和等待横幅各有按钮；只能由用户点击，且必须先把 Switch 停在游戏内「设置」界面，任务运行中/观察中禁用。`renderBanner` 在 LAN 主机等待 Switch 广播/上次 no_browse 时显示醒目横幅和按钮，广播/接入后自动消失。不会自动导航菜单或自动发送。外部 pokeldn 成功会话与本程序 `pia_lan.host_address` 字节码已核对一致，后续优先区分 Switch 本地模式未开启与电脑侧问题。测试：`test_lan_firewall_and_ui.py`（一次报告掩码、pad_tap 列表参数、横幅/按钮契约）。
- **游戏恢复重启后的 LAN 早停（v15，v16 起作为兜底）**：游戏重启会重置 Switch 本地模式。`Engine._recover_game` 成功回到洞口后设 `_game_restarted=True`；`_stage_open_room` 在“正在等待连接”且本地 LAN 开房进程在跑、未收到广播时，从首次等待起算 25 秒（`LAN_REENABLE_STOP_S`）仍无 `lan_broadcast_seen` 就设明确 `last_error` 并 `StopRequested`，不再连等两次 180 秒让 Switch 报“无人参加”。提示要求用户到 Switch 游戏内「设置」界面重按 L+R+左摇杆。`renderBanner` 在该错误时也显示“发送 L+R+左摇杆”按钮（停机后才可用）。v15 本身不自动发送组合键或自动导航菜单；v16 已改为重启后自动完成 21 系列开启，早停仅在自动开启意外未生效时兜底。进入房间后清标记；没重启过、板子方式或已收到广播不触发。测试：`test_open_room_retry.py` + `test_lan_firewall_and_ui.py`。
- **21 系列自动开启 Switch 本地局域网（v16）**：`core/lan_ui.py` 用参考图坐标做纯图像判据：红底菜单 `menu_state`（2×5 格中心亮度找出唯一变暗的选中格，21-3/21-7 的「设置」格约 28~35，其余九格 >190；红底占比阈值 0.45）、`dialog_overlay_state`（底部暗/白框，21-1 两值均为 0）、`white_panel_ratio`（21-6 约 0.94）。`resources/labels/` 新增 `初始画面21.IL`、`选项标题21.IL`、`成功白框21.IL`，分别只命中参考 21-1、21-4/21-5、21-6；`core/ocr.py` 新增 `lan_option_title / lan_progress / lan_success` ROI。`Engine._recover_game(enable_lan=...)` 在 LAN 模式或调试时只认 21-1 无对话框基准，再调用 `_enable_lan_mode_from_initial`：X → 每一步重新识图定位右下设置（LEFT 换行或 RIGHT 逐格，无固定次数；光标不动/离开菜单就停）→A→确认 OPTION→`press_combo(["L","R"],["LSTICK"])`（`PadClient.hold_combo` 先发 0x0030 再发 0x0430，finally 中性报告）→21-5 进度/21-6 白框“已切换为局域网模式”核验→A→B→再次确认 21-1。不移动 Options 其它项，不从非基准页面猜。失败安全停，进入房间后清 `_game_restarted`。`Observer._classify` 已增加 21 系列五种页面。测试：`test_lan_menu21.py`（参考图夹具 7 张）、`test_lan_game_flow.py`。
- **可取消的“重开并开启局域网”调试（v16）**：设置→调试与工具新增 `btnDebugLan`，后端 `Api.debug_lan_start/debug_lan_cancel`，状态 `state.debug_lan{running,phase,message,elapsed}`。独立线程强制关闭演练/单步，调用 `Engine.debug_restart_enable_lan_and_enter_match`：HOME→关闭/重开→21-1→自动开启 LAN→回到 21-1→`_stage_enter_lair` 到匹配页即停，不调用 `_stage_open_room`、不点「大家一起挑战」。再次点击同一按钮（前端本地 `debugLanLocalRunning` 防止刷新间隙重复触发）调用 cancel：设置取消事件并清 `engine._alive`；线程起跑用 `_debug_lan_lock` 防止取消后又被放行；`_check`/`_sleep` 在后续等待/按键前抛 `StopRequested`，当前 `PadClient` 按键先安全松开。结束时还原演练/单步、`_alive`、空闲状态；神兽安全停手时禁止启动。测试：`test_lan_game_flow.py`（线程成功/取消/竞态、UI 契约）、`test_lan_firewall_and_ui.py`。
- **调试强制重开不依赖 HOME/当前页识别（v17；v18 改为分阶段完整流程）**：v16 实机失败在 `_recover_game` 按 HOME 后 5 秒 OCR 没读到 `home_hint` 就返回，导致 X/A 关闭重开没执行。新增 `Engine._force_restart_game_to_initial`：调试线程不再调用 `_recover_game`，v18 按阶段执行 HOME（退出到桌面）→X（打开关闭菜单）→A（选择关闭游戏）→等待 8 秒让游戏完全退出→A（重新打开游戏）→循环等 21-1（只在 `user_pick` 或每 3 秒按 A 进入，不拿 HOME/关闭页 OCR 当门禁）→识别到最初画面后按 X。每个阶段用 `say()/state` 写清“关闭并等待”“重新打开”“已进入最初画面，下一步按 X”。成功后才 `_game_restarted=True`，随后 `_enable_lan_mode_from_initial`、`_stage_enter_lair`。失败错误精确区分“已执行强制重开但4分钟未见21-1”和开启 LAN 失败，并 `_dump_frame("force_restart_initial_miss")`。自动恢复仍用 `_recover_game`，旧“退出游戏并重开”调试传 `enable_lan=False` 保留原保护。测试：`test_lan_game_flow.py`（强制重开段 OCR 调用即失败的断言、HOME→X→A→A 键序、阶段日志）与 debug UI 确认文案。
- **对话采集拆分与运行按钮（v18）**：`core/settings.py` 的 `dialog` 增 `screenshot` / `log`，旧 `enabled` 在 `load()` 迁移为两者同值。`Engine.set_dialog_capture(screenshot, log=None)` 兼容单参旧调用；`_dialog_record` 只开截图时仅写 jpg，只开日志时仅写 `dialog.jsonl` 且 `img=""`，两项都关时不 OCR/不写文件；`_dialog_mark_end` 只在日志开关开时写 end。`Api.dialog_capture(shot, log)` 保存三字段并更新 engine；前端 `swDialogShot`/`swDialogLog` 双开关，同时提交 `[shotOn, logOn]`。`style.css` 增加 `#btnDebugLan[data-running="1"]` 深红底白字与 `::before` 旋转环（`animation:spin`），按钮仍可点击并经 `debug_lan_cancel` 立即停止。测试：`test_dialog_capture_split.py`（迁移/输出/API/UI/CSS）、`test_lan_game_flow.py`。
- **开菜单时序**：`_stage_settle` 识别成标题后固定 `_sleep(1000)`，`_open_detail` 再 `_stable(500, ...)`，首次 A 后短等菜单；仅当整屏 `_screen_pixels` 与原列表一致、`_menu_pixels` ROI 一致、列表标题仍在且无菜单/详情/离开确认，才重按同一个 A 一次。画面变了但 OCR 漏读绝不重按。测试：`test_open_detail_menu_retry.py`。
- **手柄**：`core/pad.py::call` 对 `ConnectionError` 和明确 BLE 链路失联回复各给一次恢复机会；`PadClient.tap` 的松开仍单独尽力重发中性报告。`recovery_count` 增长时 `Engine.press` 记录“手柄蓝牙瞬断一次”。只有错误文本是 `disconnected` / `not connected` / `no POKELDN-PAD found` 才重试；超时可能有副作用，必须原样抛。测试：`test_pad_recovery.py`。
- **开房启动**：`HostLauncher.start` 启动后观察 1.2 秒，子进程若秒退就 join reader、读尾日志、写 `last_error` 并返回 False；`startup_error_from_log` 把 `could not open port 'COM5': PermissionError(13)` 翻译成“COM5 被其他程序独占”。`_read` 用 `proc.wait(timeout=1)` 回收真实返回码并写 `last_exit_code`，异常退出保留原因。测试：`test_host_startup_detection.py`。
- **开房重开（0.4.15-v1）**：上游 `swsh_host.py --seconds` 默认等控制台 300 秒后以返回码 0 正常退出；引擎 `_stage_open_room` 只等 180 秒。旧版本在 180 秒判失败并恢复后，`Api._ensure_host` 只判断 `host.running`，因此下一趟复用了上一趟即将超时的旧进程；旧进程退出后又被误报成“开房板状态异常”。现在：① `Api._host_run_floor` 在每次新“开始”时记时间；`_host_current_for_trip()` 仅允许本次首趟复用刚预开的进程，除此之外凡 `started_at < trip_started`（且 `session_trips>0`）都判旧房间，先 `host.stop()` 再启动新进程；② `_stage_open_room` 在 `waiting` 发现 host 已退出时返回 False（不再 15 秒直接 `StopRequested`），180 秒超时也写明“等待控制台加入”而不是“没认出菜单”；③ `_run` 以 `_room_failed / _room_fail_streak` 把开房故障单独计数，`OPEN_ROOM_MAX_ATTEMPTS=2`：第一次失败自动恢复并重开一次，第二次仍失败安全停止并保留最后真实原因；成功进房后清掉失败计数和过期 `last_error`。测试：`tests/test_open_room_retry.py`。

## 接手地图：日志、通知、诊断截图

- **日志入口**：安装版看 `%LOCALAPPDATA%\MaxLairHelper\logs\engine.log`，轮转为 `engine.1.log`；`app.log` 是启动/HTTP 简要，`capworker.log` 是采集子进程。`engine.log` 的 `[see]`=识图结论，`[act]`=已成功发给手柄客户端（不等于 Switch 一定接受），`[info]`=流程/状态，`[warn]`=保守分支/恢复，`[error]`=停机原因。开房原始输出带 `[host]` 前缀。
- **日志诊断关键词**：`保持运行，暂停识别与按键，等待采集恢复`=引擎进入断帧等待；`采集画面已恢复（等待约 N 秒）→ 自动继续`=引擎恢复；`采集画面已 N 秒没有新帧：继续重连采集卡，不自动停止引擎`=采集看门狗进入无帧事故；`采集画面已恢复新帧（无新帧约 N 秒，期间重连 M 次）`=看门狗恢复；`结算列表已识别：固定等满 1 秒，并确认画面稳定后再按 A 打开详情`=等待动画并防吞键；`按 A 后没有识别到菜单，但画面不能确认仍是原结算列表`=拒绝补按；`第一次按 A 后画面仍是原结算列表` + `只重按同一个 A 一次`=整屏确认未变后的唯一补按；`手柄蓝牙瞬断一次`=pad 层恢复；`自动重连失败`=恢复失败；`开房进程启动后立即退出`/`COM5 被其他程序独占`=开房秒退；`上一趟的开房进程还在运行（旧房间）`=检测到旧进程并将先停后开；`开房失败：...自动重新开房一次`=等待中 host 退出，交给重试；`本趟开房失败（第 N 次）`/`连续 2 次开房失败，已安全停止`=开房自动重开的边界；`开房自动重开成功：已进入新房间`=恢复成功；`停机告警已交给后台进程发送`=新兜底邮件。
- **神兽判定截图**：设置 `debug.boss_judge_shot` 默认 False；`Engine.set_boss_judge_shot` 热更新；`_settle_with_shiny` 在每个 `i == boss_idx` 的 `_hit(("闪光",))` 之前调用 `_save_boss_judge_shot`。输出 `paths.boss_judge_dir()`，不影响判闪。它是调试图，不是 `captures/` 的真实闪光证据。测试：`test_boss_judge_shot.py`。
- **通知事件**：`Engine._notify(kind, ...)` 只负责去重并回调 app；app `_on_notify` 决定开关/内容/发送。`incomplete`=仅闪检流程未完成；`stopped_unrecovered`=最终异常停机未恢复。`Engine._run` finally 只在非演练、非手动停止、非正常结束、确有异常原因时上报 stopped；若本轮 `_notified` 中专属类别已开启，app 跳过通用邮件；专属开关关闭时仍由通用兜底发。boss/stopped 用 `_notify_detached` 脱离发送，normal/incomplete 后台线程。测试：`test_unrecovered_stop_notify.py`、`test_diagnostics_and_notifications.py`。
- **分类清理**：`Api.DIAG_SCOPES=("logs","dialog","boss_judge","updates")`；`_diag_scope_tuple` 接受 `all`、单字符串或勾选 key 列表并拒绝未知/混合保护项。`logs_info` 返回每类 `label/bytes/files/cleanable/desc`，前端 `_diagSelected` + `syncDiagButtons` + `cleanDiagnostics`。保留 `captures/sprites/webview/backups`；运行中禁止；更新中/选中更新包保护。`logs` 的内存面板另有“清空本页日志”，不等于清磁盘。测试：`test_diagnostics_and_notifications.py`。
- **启动自动保留策略（用户确认的例外）**：`_auto_storage_purge` 启动 20 秒后执行一次，若引擎在运行则每 30 秒重查、空闲后再执行，不停止引擎。`STORAGE_KEEP` 为对话/日志根目录排查图 3 天、steps/boss_judge 7 天、updates 最近 2 个 zip；`_storage_purge_worker` 启动时再检查运行状态，运行中直接跳过。手动分类勾选规则保持不变；不要把自动清理当成旧规则回退。测试：`test_auto_storage_purge.py`。

## 验证入口（AI 接手）

- 全量：用带 cv2 的运行环境 `python -B -W error::ResourceWarning -m unittest discover -s tests -v`；离线无硬件测试依赖见 `tests/`，不得改成连接真实硬件。
- `0.4.15-v16` 本地测试版新增 21 系列自动开启 LAN 与可取消调试：`test_lan_menu21.py`（7 张参考图夹具：模板唯一命中、菜单光标格、底部框/白框、OCR ROI、Observer 判页）、`test_lan_game_flow.py`（两帧组合键/异常松开、逐步导航/换行失败回退、不动就停、流程顺序、OPTION 校验、进度期间不重按、已开启被关闭时只重试一次、恢复先等 21-1、调试不点挑战、再次点击取消、线程标志恢复、UI 契约）。`0.4.15-v15` 新增 `test_open_room_retry.py` 重启标记/25 秒早停/已收到广播不早停。`0.4.15-v14` 新增 L+R+LSTICK 报告、`pad_tap` 列表、设置按钮/横幅契约；`0.4.15-v13` 新增只读预检/不重复 UAC、等待 Switch 广播不宣称已连接、旧方式房间拒绝复用、连接诊断、高对比与右侧状态区契约；`0.4.15-v12` 新增按需授权、取消重试、精确程序路径、切换反馈、阶段一～四与顶部状态色契约。`0.4.15-v11` 及更早专项、`0.4.14` 正式版累计基线继续保留。
- `0.4.15-v17` 修复调试强制重开：`test_lan_game_flow.py` 新增强制重开段完全不调用 OCR 的用例，debug 流程断言改为 force_restart→enable_lan→enter_lair，且仍禁止调用开房/挑战；其余 v16 的 21 系列模板/流程/取消回归全部保留。v18 将键序改为 HOME→X→A关闭→等待8秒→A重开→21-1→按X，并校验阶段日志。
- `0.4.15-v18` 新增调试分阶段重开、对话采集双开关与运行按钮样式：`test_dialog_capture_split.py`（旧 enabled 迁移为两项、仅截图不写 JSONL、仅日志不存 jpg 且 img 空、都关无文件、end 标记只有日志开才写、API 双参数/旧单参数、HTML 双开关、CSS 红底与旋转环）；`test_lan_game_flow.py` 更新键序和阶段日志断言。
- 任何修复都同步三处：代码里说明为什么这样判断；`docs/RELEASE_NOTES.md` 写用户能感知的变化；`tests/` 留可复现断言。内部交接/事故时间线只写本地，不提交公开仓库或打进包。
