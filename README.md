# 极巨大冒险助手（MaxLairHelper）

Windows 上的《宝可梦 剑/盾》极巨大冒险自动化助手：采集卡识图 + 本地 OCR/模板匹配 + pokeldn 开房 + ESP32 手柄板注入。

> **非官方项目**，与 Nintendo、The Pokémon Company、GAME FREAK、Creatures 无任何关联。
> 本项目不包含游戏 ROM、Nintendo 密钥、宝可梦图片；使用前请自行确认当地法律、任天堂用户协议和账号风险。

## 两条底线

1. **绝对不主动带走关底神兽**：无论关底是否闪光，都不选择带走。
2. **关底 BOSS 闪光 → 立即停手、不按任何键**：按设置退出程序或停在详情页等人工处理；不会自动重启游戏、也不会自动重启程序。
3. **性能优先**：过载先暂停，持续过载 / 长时间无动作才安全停止。

修改任何自动恢复、重试、重启逻辑前，先读 [`AGENTS.md`](AGENTS.md)。

## 功能

- 按每只神兽独立方案自动跑极巨大冒险
- 选路、NPC 事件、战斗出招、捕捉、替换、结算、闪光检查
- 关底闪光立即停手；普通闪光可按方案带走
- 小窗实时状态、QQ 邮箱出闪通知（可选，带截图附件）
- 在线更新（仅安装版）

## 系统要求

- Windows 10/11 x64
- Microsoft Edge WebView2 Runtime（Win11 自带；Win10 如缺失请安装）
- USB 采集卡（或 OBS 虚拟摄像头）输出 **1920×1080**
- 用于开房的 ESP32 板子（pokeldn 固件）
- 用于手柄注入的 ESP32 板子（蓝牙）或兼容串口板
- Switch 的 `prod.keys` / `title.keys`：**需自行准备，本项目不提供**

## 下载与安装

- 安装版：`MaxLairHelper-0.1.5-Setup.exe`（推荐，支持在线更新）
- 便携版：`MaxLairHelper-0.1.5-portable.zip`（解压即用，不支持在线更新）

安装版数据保存在 `%LOCALAPPDATA%\MaxLairHelper`；便携版数据保存在程序目录的 `data\` 下。

卸载安装版时可选择**保留**或**删除**用户数据（默认保留，删除前会二次确认）。

## 首次使用

1. 把 `prod.keys`、`title.keys` 放到 `%LOCALAPPDATA%\MaxLairHelper\keys\`（便携版：`data\keys\`）。
2. 启动程序，在「设置」里选择采集卡、手柄服务、开房板串口。
3. 在「宝可梦」页选一只神兽，配置路线/招式/球/结算策略。
4. 游戏停在洞口菜单，点「开始刷」。

### 宝可梦图片

程序默认不包含任何宝可梦图片。需要图标时在「设置 → 宝可梦图片」点「下载缺失图片」，程序会通过 PokeAPI 只下载当前方案需要的编号，缓存到本地；缺图时界面用名字首字占位。

图片版权归 Nintendo / The Pokémon Company / GAME FREAK / Creatures 所有；PokeAPI 与本项目无关联。

## 构建

见 [`docs/BUILD.md`](docs/BUILD.md)。需要 Python 3.13 x64、Inno Setup 6。

## 目录

```text
app.py            入口：Flask + pywebview
core/             采集、OCR、状态机、方案、设置、更新
ui/               前端
resources/        labels 识别模板、默认神兽列表
vendor/pokeldn/   开房/手柄运行时代码（AGPL-3.0）
docs/             安装、构建、发版文档
```

## 许可证

项目整体按 **GNU AGPL-3.0** 发布，因为包含/调用了 AGPL-3.0 的 [pokeldn](https://github.com/kinnay/pokeldn)。
第三方组件与素材说明见 [`LICENSES.md`](LICENSES.md)。

## 免责声明

本项目仅供学习与个人自动化研究。使用本工具可能违反游戏用户协议、导致账号封禁或存档异常；作者不对任何直接或间接损失负责。请勿用于商业用途或大规模在线匹配。
