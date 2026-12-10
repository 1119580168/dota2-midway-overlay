<p align="center"><img src="branding/midway.png" alt="迷乱奇境商店悬浮窗" width="100"></p>

# 迷乱奇境商店悬浮窗

**作者　b站：普普通通的异邦人**　 · 　Windows x64　 · 　玩家制作

[**下载 Windows x64 免安装版 v1.1.1**](https://github.com/1119580168/dota2-midway-overlay/releases/download/v1.1.1/MidwayOverlay-v1.1.1-Windows-x64.zip)　·　[所有版本](https://github.com/1119580168/dota2-midway-overlay/releases)　·　[使用说明](使用说明.md)

完整解压后进入 `MidwayOverlay` 文件夹，双击 `MidwayOverlay.exe`。首次启动可先试用离线演示。

在 Dota 2 迷乱奇境里，给想合成的装备加星。商店刷新时，金框标出关注的成品，青绿色框标出合成路线里仍缺的配件。即使配件藏在其他商品的下一级，也能提醒你去哪里补。

![以黑皇杖和散华为例查找缺少的配件](docs/watch.png)

## 下载与首次启动

1. 在 [Releases](https://github.com/1119580168/dota2-midway-overlay/releases/latest) 里下载 [`MidwayOverlay-v1.1.1-Windows-x64.zip`](https://github.com/1119580168/dota2-midway-overlay/releases/download/v1.1.1/MidwayOverlay-v1.1.1-Windows-x64.zip)，完整解压后运行 `MidwayOverlay.exe`。免安装版已包含 Python 和依赖。
2. 首次打开会显示作者页和三步引导。可以跳过，也可以在最后一步试用离线演示。以后只在主动点击齿轮 →「查看引导」时显示。
3. 需要同步游戏时，在引导或设置中点击「安装 GSI 配置」。在 Steam → Dota 2 → 属性 → 通用 → 启动选项中追加 `-gamestateintegration`，保留已有参数，再重启游戏。
4. 选择无边框或窗口化模式。进入活动后，面板随英雄切换，也可以在未连接时选头像预览。

## 本版古董池

新增极、秘术师铠甲、朱红长袍、正义之斧。极在全部 31 位活动英雄的古董池中，另外三件按英雄分配。选择英雄后打开「古董」，点星标可追踪成品和缺件。极可用臂甲搭配掠夺者之斧、神秘法杖或鹰歌弓，臂甲也可继续展开。

## 4K 缩放与副屏

点标题栏的**显示器图标**，或从齿轮打开「显示与位置」。面板和实战小窗可以分开调整，默认跟随分辨率和 Windows 缩放。4K 全屏游戏通常会自动使用 200%，也可手选 75% 至 250%。

- **副屏常驻**　拖动左上角标题到副屏，或点击「移到下一屏」。默认勾选「面板和游戏分屏时，保留大面板」，切回游戏也能继续看完整物品池。
- **移动实战小窗**　点「拖动定位」，把提示条拖到想放的位置。松开即保存并恢复鼠标穿透。点「靠左」或「靠右」可重新跟随游戏。
- **找回窗口**　拔掉副屏后面板会回到主屏。缩放和位置随当前用户保存，升级时保留星标。

<img src="docs/display.png" alt="显示与位置设置，可分别缩放面板和实战小窗，或将面板移到副屏" width="424">

## 常用操作

| 想做什么 | 操作 |
| --- | --- |
| 查物品池 | 查看常规装备、古董、纪念品、镶嵌强化及限时特惠 |
| 看缺件 | 给装备加星，打开「只看关注」，按分支展开或合并为散件 |
| 校正估算 | 在「局内数据」补充关卡、总运气、栏位数或背包，在「商店记录」登记跳过和固定 |
| 手动识别 | Dota 2 在前台时按 **Ctrl + Alt + F8** |
| 切换面板和小窗 | **Ctrl + Alt + F9**，实战小窗支持点击穿透 |
| 隐藏或恢复 | **Ctrl + Alt + F10** |
| 在 OBS 中录制 | 添加浏览器源，勾选本地文件，选择解压目录的 `obs.html`，分辨率与基础画布一致，放在游戏采集上方 |

## 数据来源与限制

- GSI 只在本机 `127.0.0.1:27616` 接收英雄、金币、背包等数据。商店使用可见图标匹配，关卡使用 Windows OCR。切出游戏、遮挡和分辨率差异可能影响识别。可以通过设置校准或手动补录。
- 程序在本机结合金币、背包、关卡和本关商店记录，估算下一批商品中目标至少出现一次的概率。服务端完整候选与权重不可见，结果仅供参考。运气不会直接乘到单件装备的概率上。
- 透明浏览器源用独立的本机只读端口 `27617`。程序不保存实时截图或原始 GSI 报文。星标、偏好和随机令牌保存在 `%LOCALAPPDATA%\MidwayOverlay\settings.json`。请勿上传个人配置。
- 此版本提供客户端 7022 的装备和配方快照，以及 7004 的镶嵌词条资料。游戏更新后可能存在差异。资料与图标已随仓库提供，运行和打包不需要提取游戏文件。

更多说明见 [使用说明](使用说明.md) 和 [版本说明](RELEASE_NOTES.md)。

## 从源码运行和打包

在 Windows x64 上使用带 Tk 的 CPython 3.12，打开仓库目录中的 PowerShell。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe main.py --demo
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "check_*.py"
.\.venv\Scripts\python.exe build_release.py
```

只运行源码时，安装 `requirements.txt` 即可。打包结果在 `release/v1.1.1/`，包含 Windows 版、源码包和 SHA-256 校验值。已有输出时可用 `--output` 指定新的空目录。图标的矢量源文件在 `branding/midway.svg`，ICO 和 PNG 已生成。需要更新图标时，在可用 Node.js 和 sharp 的环境里运行 `node branding/build-icon.cjs`。

## 说明

本项目由玩家制作，与 Valve 官方无隶属关系。游戏名称、文本、图标和画面归各自权利人所有。详见 [第三方说明](packaging/第三方说明.txt)。
