# 构建与本地更新

## 环境

- Windows 10/11 x64
- Python 3.13 x64（构建机）
- Inno Setup 6
- PyInstaller（系统 Python 已安装）

## 目录

```text
app.py / core / ui / vendor     程序
resources/                      图标、labels、默认方案
build/                          构建脚本
build/stage/                    构建暂存（不提交）
```

## 构建（日常）

```powershell
cd D:\ai项目\大冒险自动化\01_源码\max-lair-helper\build
.\build_release.ps1 -Version 0.3.16
```

第一次或运行时依赖变化时，才需要完整重建。  
之后脚本会自动拿 `D:\ai项目\大冒险自动化\00_发布\极巨大冒险助手-0.3.16-便携版.zip` 作为基础包，只覆盖程序文件，不再复制完整 Python 运行时。

产物固定输出到：

```text
D:\ai项目\大冒险自动化\00_发布\
  极巨大冒险助手-0.3.16-便携版.zip
  极巨大冒险助手-0.3.16-安装版.exe
  极巨大冒险助手-0.3.16-程序更新.zip
  SHA256SUMS.txt
```

只保留最新一份，文件名不带版本号。  
`程序更新.zip` 只有约 1～2 MB，用于日常本地更新。

## 本地手动更新

安装版：

```text
设置 → 图片与更新 → 选择本地更新包
```

支持：

- `.zip`：程序更新包或完整便携包
- `.exe`：安装包

确认后程序退出，覆盖程序文件并重启；用户数据在 `%LOCALAPPDATA%\MaxLairHelper`，不会覆盖。

## 版本与发布

- 日常构建**不升版本号、不推 GitHub**。
- 所有未发布改动记录在 [`PENDING.md`](PENDING.md)。
- 等确认发布时，汇总 PENDING、升一次版本、更新 RELEASE_NOTES，再推送 GitHub。
- 在线更新继续保留，发布时另行生成带版本号的 Release 资产。
