# 密钥说明

本项目不提供、不下载、不分发 Nintendo 的 `prod.keys` / `title.keys`。

## 放置位置

- 安装版：`%LOCALAPPDATA%\MaxLairHelper\keys\`
- 便携版：`<程序目录>\data\keys\`

文件名：

```text
prod.keys
title.keys
```

## 说明

- 开房（pokeldn）需要 `prod.keys` 解密 LDN 报文；没有它开房进程会报 `FileNotFoundError`。
- 密钥属于用户自己的主机数据；请自行确认来源合法。
- 设置里的“开房 → 密钥路径”也可以指向已有密钥文件。
