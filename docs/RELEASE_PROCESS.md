# 发布流程

## 规则

1. 没有明确“发布/推送/上传”指令，不要 push、不要创建 Release。
2. 本地修改期间**不要改 `APP_VERSION`、不要生成安装包/便携包/程序更新包**。
3. 所有本地改动累计在 `docs/PENDING.md`；只有明确推送时才统一升一次版本号、构建、发 Release。
4. 一次只发一个版本，资产一次传齐。
5. 每次改动记录 `docs/WORKLOG.md`；用户可见改动的累计说明写 `docs/RELEASE_NOTES.md`。
6. 发版前跑构建脚本和检查清单。

## 版本位置

| 位置 | 内容 |
|---|---|
| `app.py` | `APP_VERSION` |
| 构建产物名 | `MaxLairHelper-<版本>-...` |
| `update.json` | `version` / 资产大小 / SHA256 |
| `README.md` | 下载文件名 |

## 步骤

```powershell
cd build
.\build_release.ps1 -Version 0.1.0

git status
git add -A
git commit -m "Release 0.1.0"
git tag v0.1.0

# 私有仓库阶段：只 push，不建公开 Release
git push origin main --tags
```

公开后：

```powershell
gh release create v0.1.0 `
  ..\release\MaxLairHelper-0.1.0-portable.zip `
  ..\release\MaxLairHelper-0.1.0-Setup.exe `
  ..\release\update.json `
  ..\release\SHA256SUMS.txt `
  --title "v0.1.0" --notes-file ..\docs\RELEASE_NOTES.md --latest
```

## 回滚

不要删除 Release。重新构建更高版本号并上传；或替换同一 Release 的资产并同步 `update.json`。

## 更新清单

`update.json` 由构建脚本生成，指向 `junlifun/max-lair-helper` 的 Release。安装版读取 `releases/latest/download/update.json`。

便携版不检查更新。
