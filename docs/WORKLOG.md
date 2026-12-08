# 开发记录

## 2026-12-08（0.1.0）

- 目录改为英文：`resources/`、`vendor/`、`data/`（运行时）
- 新增 `core/paths.py`：安装版数据在 `%LOCALAPPDATA%`，便携版在 `data/`
- 新增宝可梦图片按需下载（只下载方案需要的编号）
- 新增安装版在线更新（完整 Setup）
- 新增 launcher、portable ZIP、Inno Setup
- 移除仓库内密钥/宝可梦图片/旧备份
- 保留两条底线：关底闪停手、绝不带走关底

未验证：

- 真实干净 Windows 机器上的 portable/Setup 安装
- 私有仓库阶段的在线更新 URL

- 安装版卸载增加“保留 / 删除用户数据”选择，默认保留
