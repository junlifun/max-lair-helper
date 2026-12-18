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
