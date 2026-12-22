# Tactics Ogre: Let Us Cling Together (USA / One Vision v1.11d) — 中文汉化合成补丁工具

将 PSP《皇家骑士团：命运之轮》**WGF 完整汉化版（日版底版 `ULJM-05753`）** 的字库、全剧情、菜单、装备/技能/职业、沃伦报告、塔罗牌问答、教学图与开场中文字幕视频，无损移植到**原版美版（`ULUS-10565`）** 或 **One Vision v1.11d 改版** 的开源合成工具。

> **配套中文资料库**：https://magnus1k.github.io/one-vision-cn/ （武器、防具、道具、技能、魔法、职业、角色招募、掉落表、塔罗牌问答、伤害计算器与金手指，术语与本汉化版 100% 逐字对齐）

> **免责声明与版权说明**：本仓库**不包含任何游戏镜像、版权资源、WGF 汉化原文本/字库或视频文件**，仅提供合成脚本、开源原创的 One Vision 增量译文（`ov_data/*.csv`）以及基于 **思源黑体（Noto Sans SC Medium，SIL OFL 1.1）** 预渲染的扩展点阵（`ov_data/ov_glyphs.bin`）。本项目的 One Vision 中文化工作已获原作者 **Raics** 许可，**严禁任何形式的商业售卖或牟利**，仅供玩家免费交流学习。使用者需自行合法准备对应美版/OV ISO 与 WGF 汉化版 ISO。感谢 Square Enix 原作团队、WGF 汉化组及 One Vision 作者 Raics。

---

## 特性一览

- **双版本一键支持（仅需 2 个 ISO）**：
  - **原版美版模式（Vanilla USA）**：100% 保留美版数值、职业、装备、技能与事件脚本。
  - **One Vision v1.11d 模式**：100% 保留 OV v1.11d 全部 41 张平衡/机制表、战斗配置与菜单结构，内置 **2,897 条 OV 专属中文译文**（装备、技能、职业含全部 33 条僵尸化分支、菜单、德尼布商店日程，0 英文回退）。
- **动态字库扩展 + 零显存开销优化（OV 模式）**：
  - 在 WGF 2,682 字库基础上动态扩展 **216 个新汉字**（共 `2,898 / 3,072`），使用开源思源黑体预渲染点阵（跨平台 Windows / macOS / Linux 像素一致，不依赖系统字体）。
  - 通过 EBOOT 补丁令 `slot 5`（`id=140`）共享 `slot 1`（`id=60`）纹理，总字体显存仅占 **790 KB**，新建角色、战斗、大地图教学、商店与转职界面全场景稳定显示。
- **零第三方依赖**：仅需 Python 3.10+ 标准库，直接从两个源 ISO 流式合成，无需预先解包。
- **完整中文显示与排版修复**：
  - 修复美版 `EBOOT.BIN` 英文分词折行函数（`RVA 0x220724`），解决说明弹窗每行仅显示 1 字的问题。
  - 合并 `id=20` 字体调色板（保留美版 17 行扩展色 + WGF 前 15 行线性曲线），解决剧情对话气泡发虚问题。
  - 修复沃伦报告统计表 `次`/`人` 与数字重叠、修正日历语序为 `第22日 火龙之月`、将文字内 `○`/`×` 按键提示对齐为美版 `×` 确认 / `○` 取消。
- **紧凑原位打包 + SHA-256 回读校验**：成品 ISO 约 1.56 GiB（符合 PSP UMD 1.8 GB 规格），合成结束自动对全部修改文件逐一做 SHA-256 回读验证。

---

## 使用前准备

1. **Python 3.10 或更高版本**（Windows / macOS / Linux 均可；或直接下载免安装 Windows 版）。
2. **目标美版 ISO**：
   - 原版美版模式：`Tactics Ogre - Let Us Cling Together (USA)`（`ULUS-10565`）；
   - One Vision 模式：已打好 **One Vision v1.11d** 补丁的美版 ISO（无需额外准备原版美版 ISO）。
3. **WGF 汉化版 ISO**：`WGF_HJQST_2016 -7.iso`（`ULJM-05753`）。
4. **解密版美版 `EBOOT.BIN`**（仅当源 ISO 为官方加密 `~PSP` 格式时需要）：
   - 打开 **PPSSPP** → `游戏设置` → `工具` → `开发者工具` → 勾选 **「转储解密后的 EBOOT.BIN」**。
   - 用 PPSSPP 启动一次美版/OV ISO，进入标题画面后关闭游戏。
   - 在 `PPSSPP\memstick\PSP\SYSTEM\DUMP\` 目录下找到 **`ULUS10565.BIN`**，将其复制到本工具同目录（或运行时选择/通过 `--eboot` 指定）。

---

## 快速开始

### 方式一：图形界面（推荐）

- **已安装 Python 3.10+**：直接双击 `run_patch.bat` 或运行 `python patch_gui.py`。
- **免安装 Windows 版**：从仓库右侧 **Releases** 页面下载 `TacticsOgre-USA-CN-Patcher-win64.zip`，解压后双击 `TacticsOgre-USA-CN-Patcher.exe` 运行即可（由 GitHub Actions 自动编译）。
- 在界面顶部选择 **「原版美版 (Vanilla USA)」** 或 **「One Vision v1.11d 改版」**，依次选中对应 ISO 与 WGF 汉化 ISO，点击 **「开始合成汉化 ISO」** 即可；完成后可直接点击 **「一键配置 PPSSPP compat.ini」** 自动完成模拟器字库兼容设置。

### 方式二：命令行

原版美版：

```bash
python patch_iso.py \
  --usa "2522 - Tactics Ogre - Let Us Cling Together (USA).iso" \
  --wgf "WGF_HJQST_2016 -7.iso" \
  --eboot "ULUS10565.BIN" \
  -o "Tactics_Ogre_USA_CN.iso"
```

One Vision v1.11d（加上 `--ov` 参数）：

```bash
python patch_iso.py --ov \
  --usa "Tactics_Ogre_USA_OneVision_v1.11d.iso" \
  --wgf "WGF_HJQST_2016 -7.iso" \
  --eboot "ULUS10565.BIN" \
  -o "Tactics_Ogre_USA_OneVision_v1.11d_CN.iso"
```

> 如果 `ULUS10565.BIN` 已放在当前目录或源 ISO 同目录，可省略 `--eboot`。

---

## PPSSPP 必做配置（重要！）

游戏使用 PSP GE 同尺寸多级 Mipmap 存放 3 页中文字库。实机 PSP 原生支持，但 **PPSSPP 官方默认仅对日版 `ULJM05753` 开启了 `FakeMipmapChange`，未对美版 `ULUS10565` 开启**。

如果不开启该选项，第 2/3 页汉字会出现错位或黑块。请将本仓库提供的 [`compat.ini`](compat.ini) 中的以下内容添加到你的 PPSSPP 配置中：
- 推荐位置：`PPSSPP\memstick\PSP\SYSTEM\compat.ini`（若文件不存在可新建，升级 PPSSPP 不会覆盖）
- 或 `PPSSPP\assets\compat.ini` 的 `[FakeMipmapChange]` 段下

```ini
[FakeMipmapChange]
ULUS10565 = true
```

修改保存后**完全重启 PPSSPP** 即可生效。

---

## 迁移内容明细

| 文件 | 迁移说明 |
| :--- | :--- |
| `SYSDIR/EBOOT.BIN` | CJK 自动折行（`0x220724`）+ 字体纹理池 1 MB → 1.5 MB；OV 模式额外打入 `slot 5` 共享 `slot 1` 补丁（总显存 790 KB） |
| `USRDIR/0258.BIN` | WGF 2,682 字库 + 合并 `id=20` 调色板；OV 模式动态扩展至 2,898 字（512×512 Page 2） |
| `USRDIR/0000.BIN` | 同步预载包（`600:5` 字库、`500:10241` 菜单、`900:10`、`900:20`） |
| `USRDIR/03E8.BIN` | 6 张战斗/装备/技能/职业文本表（OV 模式合并 2,897 条专属译文与全部 33 条僵尸化描述）；41 张数值表 100% 保留 |
| `USRDIR/01F4.BIN` | 20 张菜单文本表（含日历修正、`○`/`×` 图标对齐、OV 菜单改动）+ 347 张章节/横幅图（`fid 50000+`） |
| `USRDIR/02BC.BIN` | 10 张沃伦报告文本表（含 OV 德尼布商店日程）+ 523 张沃伦报告汉化插图/横幅 |
| `USRDIR/0384–038D.BIN` | 全部 1,606 段章节 `EMES` 对话块 + 256 名说话人（8B→12B）+ 152 条撤退台词（保留所有原版/OV 战斗配置） |
| `USRDIR/00C8.BIN` | 260 个汉化 `EFX0` 动画特效（含塔罗牌问答、标题 Logo 与章节横幅） |
| `USRDIR/0352.BIN` | 46 组塔罗牌/章节标题图 |
| `USRDIR/07D0.BIN` | 2 段中文字幕开场/序章 `PSMF` 视频 |
| `USRDIR/0A28.BIN` | 原版美版模式迁移 12 组中文教学图；OV 模式保留 OV 原有教学图 |
| `USRDIR/0A8C.BIN` | 序章滚动旁白（`fid 1`）；通关制作人员名单（`fid 0`）保留美版 |
| `USRDIR/FILETABLE.BIN` | 同步更新变更文件的偏移与字节大小 |

---

## 后记与致谢

这个项目我想做很久了，直到最近才借着几个契机真正完成：

- 首先感谢 **PPSSPP 2.0** 对 Debugger 的大幅改进。之前的版本在我的 Mac 上只要下断点就会直接死机，直到最近才终于能够顺畅地进行实机调试。
- 其次感谢 **Gemini Neon**。这个项目之前先后尝试过 Deepseek v4 flash 和 ChatGPT 6.1 sol，推进得都相当艰难，最终是 Gemini Neon 出色的工程能力拯救了这个项目。
- 感谢我的好友 **小龙**，在百忙之中抽空帮我审校了 One Vision Mod 的翻译文本，找出了好几个我自己绝对发现不了的问题。
- 最后，感谢 **WGF 汉化组** 当年倾力完成的经典汉化，感谢 **Raics** 打造了 One Vision 这一神级改版，也感谢 **Square Enix** 带来了如此优秀的游戏。

---

## License

- 补丁工具脚本与 OV 中文增量译文：Apache License 2.0. See [LICENSE](LICENSE).
- `ov_data/ov_glyphs.bin` 中 `id=60` 扩展字形点阵渲染自 **Noto Sans SC Medium**（SIL Open Font License 1.1）。
