# 票整 InvoiceTidy

> 极简、离线、零杂文件的中国电子发票自动整理桌面软件 + 全平台 AI 兼容 Skill。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Agent Skill Compatible](https://img.shields.io/badge/Agent%20Skill-Antigravity%20%7C%20Codex%20%7C%20Claude%20Code-10B981.svg)](SKILL.md)

## 为什么做票整？

科研/实验室/日常采购报销时，常常要面对几十张全电发票 PDF：
- 需要逐张转成高清图片（方便贴验收单或与实物照成套配对）；
- 需要按 `<序号>-<价税合计>.png` 规范重命名；
- **最容易踩坑的场景**：同一批次买的东西，商家分好几天陆续开发票、分批放进 `第二次发票发送`、`第三次发票发送` 等子文件夹——如果简单按当前文件夹编号就会撞号，或者不小心把同一张发票重复报销。

**票整 InvoiceTidy** 采用类似「图压」的极简纯白桌面交互：**拖入 PDF 或文件夹即刻自动完成转换、校验、编号与查重**，同时输出目录 **100% 只有纯净的发票图片，零 `.json`/`.csv` 杂文件**。

---

## 核心特性

- **极简桌面端（类「图压」体验）**：直接拖入电子发票 PDF、发票照片/截图、文件夹或压缩包（`.zip` / `.rar` / `.7z` / `.tar.*`，支持嵌套压缩包与混合 PDF+照片，自动处理中文文件名且优先保留高清 PDF），即刻完成解压、转高清 PNG（`200 / 250 / 300 DPI`）、标准命名与查重，完成后可一键定位文件或打开目录。
- **双模式防撞号设计**：
  - **新批次（从 `1` 开始）**：新建采购批次文件夹，固定从 `1` 编号，可选自动在文件夹名末尾附带总金额。
  - **同批次追加（沿全局最大号）**：无论是直接选中某个子发送目录（如 `第三次发票发送`），还是选中项目根目录新建 `第N次发票发送`，引擎都会**向上溯源所属采购大项目，递归扫描全部子目录得出全局最大号 `max_seq`，严格从 `max_seq + 1` 续编**。
- **中文大写 + 小写金额交叉校验 & 扫描件/截图离线 OCR 兜底**：优先解析全电发票 PDF 文本层，将“价税合计（大写）”转为精确十进制数与“（小写）”交叉核验；若遇到**无文字层的扫描件 PDF** 或直接拖入的 **PNG/JPG 发票截图**，自动走离线 OCR 兜底（Windows 10/11 零依赖调用系统原生 `Windows.Media.Ocr`，亦兼容可选 `rapidocr`）。
- **跨子目录 20 位发票号全局查重**：重复发票自动隔离到 `重复发票/`，绝不消耗序号、绝不静默删原件。
- **输出目录零杂文件**：批次元数据集中保存在 `~/.invoicetidy/batches/`，明细 CSV 默认关闭（需要时可在界面勾选开启），确保报销文件夹干干净净。
- **单张体积智能上限（MB）**：支持设置 `0.5 / 1 / 2 / 3 / 5 MB` 体积上限，发票 PNG（自适应调色板高保真压缩）与实物 JPG（EXIF 自动纠偏 + 二分最高画质压缩）均自动控制在上限以内，并支持对已有文件夹一键瘦身。
- **实物照片可视化配对 + AI 一键自动配对**：
  - **纯离线可视化配对（支持一票多图）**：左侧展示待配对发票（序号、金额、物品名），右侧拖入手机实物照缩略图，点选或拖拽到对应发票上即刻按 `<序号>-<金额>-实物.jpg`（多张自动顺延 `-实物-2.jpg`、`-实物-3.jpg`）命名并压缩保存。
  - **可选 AI 视觉一键配对**：内置零依赖标准库 HTTP 客户端，支持主流厂商预设与任意 OpenAI 兼容视觉接口（Qwen-VL / Gemini / GPT / 本地 Ollama / 中转站根域名自动补全 `/v1/chat/completions`）；支持**自动拉取模型列表下拉选择 + 视觉模型置顶 + 真实测试图验证识图连通性**，给出配对预览与匹配理由，人工复核后一键落盘。
- **一核多端，全平台 AI 兼容**：桌面 GUI、命令行 CLI、Windows 拖拽脚本与 [SKILL.md](SKILL.md) 共用同一套 `scripts/invoice_kit.py` 引擎，可直接接入 Antigravity、Claude Code、Codex、Kimi、DeepSeek 等任意支持 Agent Skill 或终端调用的 AI。

---

## 环境依赖

1. **Python 3.10+**
2. **Poppler**（提供 `pdftoppm` 用于高清无损渲染 PDF）：
   - Windows：`winget install oschwartz10612.Poppler` 或下载 [poppler-windows](https://github.com/oschwartz10612/poppler-windows/releases) 并将 `Library\bin` 加入 `PATH`。
   - macOS：`brew install poppler`
   - Linux：`sudo apt install poppler-utils`
3. 安装 Python 依赖：
   ```bash
   pip install -r requirements.txt
   ```

---

## 快速开始

### 1. 启动桌面软件（推荐）

```bash
# Windows 无黑窗启动
pythonw -X utf8 app/gui.py

# 或直接运行（全平台）
python -X utf8 app/gui.py
```

### 2. 命令行 CLI 用法

```bash
# 新批次整理（从 1 开始）
python -X utf8 scripts/invoice_kit.py new-batch \
  --out-parent "./invoices" \
  --name "2026-12-采购验收" \
  --append-total-to-dir \
  --inputs ./raw/*.pdf

# 同批次追加（沿整个项目全局最大号续编，自动建 第N次发票发送）
python -X utf8 scripts/invoice_kit.py append \
  --batch-root "./invoices/2026-12-采购验收" \
  --auto-sub-dir \
  --append-total-to-dir \
  --inputs ./more/*.pdf

# 审计已有项目（检查全局最大号、张数、总金额与跳号）
python -X utf8 scripts/invoice_kit.py audit \
  --batch-root "./invoices/2026-12-采购验收" \
  --json
```

### 3. 作为跨 AI Agent Skill 接入

将本仓库克隆或软链接到跨 AI 共享技能目录（例如 `~/.agents/skills/invoice-organize`），Antigravity / Codex / Claude Code 即可自动识别 [SKILL.md](SKILL.md)。遇到微信截图或手机拍照发票时，AI 会先用视觉模型识别金额与发票号，再调用 `invoice_kit.py add-image` 与 PDF 共享同一套全局编号与查重账本。

---

## 项目结构

```text
InvoiceTidy/
├── app/
│   ├── gui.py                 # pywebview 桌面端主程序（原生文件拖放 + 状态记忆）
│   └── ui.html                # 纯白极简前端界面（零外部 CDN，全自包含）
├── scripts/
│   └── invoice_kit.py         # 独立核心引擎（GUI / CLI / AI Skill 三端共用）
├── desktop-shortcuts/         # Windows 命令行拖拽备选脚本（纯 ASCII + CRLF）
├── SKILL.md                   # 跨 AI 通用 Agent Skill 规范
├── requirements.txt           # Python 依赖清单
├── LICENSE                    # MIT 开源协议
└── README.md
```

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
