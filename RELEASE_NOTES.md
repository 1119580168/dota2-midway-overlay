# 迷乱奇境商店悬浮窗 v1.0.0

作者　b站：普普通通的异邦人

[**下载 Windows x64 免安装版（36.2 MB）**](https://github.com/1119580168/dota2-midway-overlay/releases/download/v1.0.0/MidwayOverlay-v1.0.0-Windows-x64.zip)

完整解压后，打开 `MidwayOverlay` 文件夹，双击 `MidwayOverlay.exe`，无需另装 Python。第一次可以选择「试用离线演示」。下方的两个 `Source code` 压缩包供开发者使用。

## 功能

- 首次启动展示作者和三步引导，支持跳过、离线演示以及从设置回看。
- 按英雄查看物品池，追踪合成路线和未买齐的散件。商店为关注成品标金框，为缺件标青绿色框。
- 结合 GSI 数据、可见商店图标和关卡信息估算刷新概率。小窗支持点击穿透，按 Ctrl + Alt + F9 切换面板。
- OBS 可通过随附的 `obs.html` 在原有游戏采集上叠加小窗和商店高亮。

## 使用前请留意

要接入实时数据，请在引导里安装本机 GSI 配置，向 Steam 的 Dota 2 启动选项追加 `-gamestateintegration` 并重启游戏。离线预览不需要接入。

装备和配方数据来自客户端 7010，镶嵌词条来自 7004。游戏更新、画面遮挡或缩放都可能影响结果，概率仅供参考。Windows 版本未进行代码签名。升级时同一 Windows 用户的星标及偏好设置会保留。

## 文件校验

免安装包的 SHA-256 值如下，校验文件见附件 `SHA256SUMS.txt`。

`b56a0168994e94d5736baa775b222ca25814e0a80d83e5760161f5e434db4534`
