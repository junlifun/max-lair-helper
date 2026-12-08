# 构建与发布

## 环境

- Windows 10/11 x64
- Python 3.13 x64（构建机）
- [Inno Setup 6](https://jrsoftware.org/isinfo.php)（安装路径加入 PATH，或使用默认路径）
- 网络（安装 Python 依赖、生成 launcher）

## 目录约定

```text
app.py                  主程序
core/                   运行时模块
ui/                     前端
resources/              labels、默认神兽列表
vendor/pokeldn/         开房/手柄运行时代码
build/                  构建脚本
build/stage/            构建暂存（不提交）
release/                构建产物（不提交）
```

## 构建

```powershell
cd build
.\build_release.ps1 -Version 0.1.0
```

产物：

```text
release/MaxLairHelper-0.1.0-portable.zip
release/MaxLairHelper-0.1.0-Setup.exe
release/update.json
release/SHA256SUMS.txt
```

### 脚本做了什么

1. 复制程序文件、`resources`、`vendor`、文档
2. 复制 Python 3.13 运行时到 `runtime\`
3. 把主程序与 pokeldn 依赖放进 `runtime\Lib\site-packages`
4. 用 PyInstaller 编译 `launcher.py` → `MaxLairHelper.exe`
5. 打 portable ZIP
6. 用 Inno Setup 生成 Setup.exe
7. 生成 `update.json` 和 SHA256

## 版本号

只改 `app.py` 的 `APP_VERSION`，构建脚本会做一致性检查。第一版固定 `0.1.0`。

## 发布前检查

- [ ] 仓库/发布包不包含 `data/`、`keys/`、`captures/`、`logs/`、`.venv/`
- [ ] `APP_VERSION` 与产物名一致
- [ ] 便携版在没有系统 Python 的机器上能启动
- [ ] 安装版能检查更新、下载 Setup、静默安装、重启
- [ ] 关底闪停手/不带走逻辑未变
- [ ] SHA256 与 `update.json` 一致

## 发布

```powershell
git tag v0.1.0
gh release create v0.1.0 `
  release\MaxLairHelper-0.1.0-portable.zip `
  release\MaxLairHelper-0.1.0-Setup.exe `
  release\update.json `
  release\SHA256SUMS.txt `
  --title "v0.1.0" --notes-file ..\docs\RELEASE_NOTES.md
```

> 第一次先发私有仓库；确认构建和测试后再转公开。
