# 发布流程

## 规则

1. 没有明确“发布/推送/上传”指令，不要 push、不要创建 Release。
2. 本地修改期间**不要改 `APP_VERSION`、不要生成安装包/便携包/程序更新包**。
3. 所有本地改动累计在 `docs/PENDING.md`；本地测试版使用 `0.3.x-v1 / v2 / v3 / v4 ...`，编号不设上限，不推送、不发 Release。
4. 只有明确推送时，才把当前最后一个测试版内容合并成一个正式版号，例如：
   `0.3.16-v1 ... vN` 全部完成后，vN 推送为正式版 `0.3.17`。
   vN 不是固定三次，可以是 v4、v5，按实际测试次数决定。
5. 一次只发一个版本，资产一次传齐。
6. 每次改动记录 `docs/WORKLOG.md`；用户可见改动的累计说明写 `docs/RELEASE_NOTES.md`。
7. 正式版更新清单的 `incremental.from` 要包含最后的测试版号（如 `0.3.16-v3`），
   这样测试版即使内容和正式版一样，也能通过版本号更新到正式版。
8. 发版前跑构建脚本和检查清单。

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
