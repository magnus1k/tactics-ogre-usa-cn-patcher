# Tactics Ogre: Let Us Cling Together (USA) — 中文汉化移植补丁工具

将 PSP《皇家骑士团：命运之轮》**WGF 完整汉化版（日版底版 `ULJM-05753`）** 的字库、全剧情、菜单、装备/技能/职业、沃伦报告、塔罗牌问答、教学图与开场中文字幕视频，无损移植到**原版美版（`ULUS-10565`）** 的开源合成工具。

> **免责声明与版权说明**：本仓库**不包含任何游戏镜像、版权资源、汉化文本、字库或视频文件**，仅提供合成补丁脚本。使用者需自行合法准备原版美版 ISO 与 WGF 汉化版 ISO。感谢 Square Enix 原作团队与 WGF 汉化组。

---

## 特性一览

- **零第三方依赖**：仅需 Python 3.10+ 标准库，直接从两个源 ISO 流式合成，无需预先解包。
- **100% 保留美版数值与机制**：`03E8.BIN` 内 41 张数值/职业/装备/技能表、`03E9.BIN` 战斗配置与全部事件脚本逐字节保持原版美版，为后续兼容基于美版的 Mod（如 One Vision）打好纯净基线。
- **完整中文显示与排版修复**：
  - 完整迁入 WGF 2,682 字库（`id=50`/`id=60`/`id=140` 全部就位），并在 `EBOOT.BIN` 中将字体纹理池上限从 `1 MB` 放宽至 `1.5 MB`。
  - 修复美版 `EBOOT.BIN` 英文分词折行函数（`RVA 0x220724`），解决说明弹窗每行仅显示 1 字的问题。
  - 合并 `id=20` 字体调色板（保留美版 17 行扩展色 + WGF 前 15 行线性曲线），解决剧情对话气泡发虚问题。
  - 修复沃伦报告统计表 `次`/`人` 与数字重叠、修正日历语序为 `第22日 火龙之月`、将文字内 `○`/`×` 按键提示对齐为美版 `×` 确认 / `○` 取消。
- **紧凑原位打包 + SHA-256 回读校验**：成品 ISO 约 1.56 GiB（符合 PSP UMD 1.8 GB 规格），合成结束自动对全部 22 个修改文件逐一做 SHA-256 回读验证。

---

## 使用前准备

1. **Python 3.10 或更高版本**（Windows / macOS / Linux 均可）。
2. **美版原版 ISO**：`Tactics Ogre - Let Us Cling Together (USA)`（`ULUS-10565`）。
3. **WGF 汉化版 ISO**：`WGF_HJQST_2016 -7.iso`（`ULJM-05753`）。
4. **解密版美版 `EBOOT.BIN`**（仅当美版源 ISO 为官方加密 `~PSP` 格式时需要）：
   - 打开 **PPSSPP** → `游戏设置` → `工具` → `开发者工具` → 勾选 **「转储解密后的 EBOOT.BIN」**。
   - 用 PPSSPP 启动一次原版美版 ISO，进入标题画面后关闭游戏。
   - 在 `PPSSPP\memstick\PSP\SYSTEM\DUMP\` 目录下找到 **`ULUS10565.BIN`**，将其复制到本工具同目录（或运行时用 `--eboot` 指定）。

---

## 快速开始

### 方式一：图形界面（推荐）

- **已安装 Python 3.10+**：直接双击 `run_patch.bat` 或运行 `python patch_gui.py`。
- **免安装 Windows 版**：从仓库右侧 **Releases** 页面下载 `TacticsOgre-USA-CN-Patcher-win64.zip`，解压后双击 `TacticsOgre-USA-CN-Patcher.exe` 运行即可（由 GitHub Actions 自动编译）。
- 界面内依次选中**美版 ISO**、**WGF 汉化 ISO**（以及解密版 `ULUS10565.BIN`），点击 **「开始合成汉化 ISO」** 即可；完成后还可直接点击 **「一键配置 PPSSPP compat.ini」** 自动完成模拟器字库兼容设置。

### 方式二：命令行

```bash
python patch_iso.py \
  --usa "2522 - Tactics Ogre - Let Us Cling Together (USA).iso" \
  --wgf "WGF_HJQST_2016 -7.iso" \
  --eboot "ULUS10565.BIN" \
  -o "Tactics_Ogre_USA_CN.iso"
```

> 如果 `ULUS10565.BIN` 已放在当前目录或美版 ISO 同目录，可省略 `--eboot`。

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

## 迁移内容明细（共 22 个文件）

| 文件 | 迁移说明 |
| :--- | :--- |
| `SYSDIR/EBOOT.BIN` | 补丁 15 条 MIPS 指令：CJK 自动折行（`0x220724`）+ 字体纹理池 1 MB → 1.5 MB（`0x204910`/`0x205398`） |
| `USRDIR/0258.BIN` | WGF 2,682 字库（`id=50`/`60`/`140`）+ 合并 `id=20` 调色板 |
| `USRDIR/0000.BIN` | 同步预载包（`600:5` 字库、`500:10241` 菜单、`900:10`、`900:20`） |
| `USRDIR/03E8.BIN` | 6 张战斗/装备/技能/职业文本表（含 `#27` 第 2785 行重定位）；41 张美版数值表 100% 保留 |
| `USRDIR/01F4.BIN` | 20 张菜单文本表（含日历修正、`○`/`×` 图标对齐）+ 347 张章节/横幅图（`fid 50000+`） |
| `USRDIR/02BC.BIN` | 10 张沃伦报告文本表（消除统计表重叠）+ 523 张沃伦报告汉化插图/横幅 |
| `USRDIR/0384–038D.BIN` | 全部 1,606 段章节 `EMES` 对话块 + 256 名说话人（8B→12B）+ 152 条撤退台词（完整保留 `pakd` 资源 ID 表） |
| `USRDIR/00C8.BIN` | 260 个汉化 `EFX0` 动画特效（含塔罗牌问答、标题 Logo 与章节横幅） |
| `USRDIR/0352.BIN` | 46 组塔罗牌/章节标题图 |
| `USRDIR/07D0.BIN` | 2 段中文字幕开场/序章 `PSMF` 视频 |
| `USRDIR/0A28.BIN` | 12 组（24 张）中文教学/说明 PNG |
| `USRDIR/0A8C.BIN` | 序章滚动旁白（`fid 1`）；通关制作人员名单（`fid 0`）保留美版 |
| `USRDIR/FILETABLE.BIN` | 同步更新变更文件的偏移与字节大小 |

---

## License

MIT License. See [LICENSE](LICENSE).
