# 第三方组件、数据与素材

项目作者：MaxLairHelper contributors
项目许可证：GNU AGPL-3.0（见 [`LICENSE`](LICENSE)）

## 1. pokeldn

- 上游：https://github.com/kinnay/pokeldn
- 本仓库位置：`vendor/pokeldn/`
- 许可证：AGPL-3.0（完整文本见 `vendor/pokeldn/LICENSE`）
- 本项目的修改：手柄服务支持 `--no-serial`，避免扫描串口时占用开房板的 COM 口。
- 因为本项目包含并调用 pokeldn，整体按 AGPL-3.0 发布；源码在本仓库提供。

## 2. Python 依赖

主要依赖：

- Flask
- OpenCV
- NumPy
- Pillow
- RapidOCR / onnxruntime
- pywebview / pythonnet / Edge WebView2
- pyserial / psutil

开房运行时依赖（`vendor/pokeldn/requirements.txt`）：

- trio、pycryptodome、zstandard、websockets、bleak、unicorn、pyserial、certifi
- vendor/LDN（AGPL-3.0）

各依赖保留其自身许可证与版权声明。

## 3. 宝可梦图片

- 来源：PokeAPI / PokeAPI/sprites
- 获取方式：程序不打包图片；用户在设置页主动下载，缓存到本地。
- 权利：宝可梦名称、形象、游戏素材与商标归 Nintendo、The Pokémon Company、GAME FREAK、Creatures 及相应权利人所有。
- 本项目与 PokeAPI、任天堂均无关联；公开仓库不包含这些图片。

## 4. Nintendo 密钥

本项目**不包含** `prod.keys` / `title.keys`。用户必须自行准备；仓库和发布包中不提供、不下载、不分发。

## 5. 识别模板

`resources/labels/` 是从游戏界面截取的小块识别模板，仅用于本地 OCR/模板匹配。它们不是完整的游戏素材；如权利人要求，发布者可移除并由用户自行生成。

## 6. 界面字体 / 图标

使用系统字体和项目自绘图形；不包含宝可梦官方 Logo。
