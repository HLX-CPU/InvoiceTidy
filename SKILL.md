---
name: invoice-organize
description: 发票自动整理与归档工作流：将电子发票 PDF 或发票截图/拍照转换为标准高清 PNG（200/250/300 DPI），按 `<序号>-<价税合计>.png` 命名、按 20 位发票号跨目录全局查重。支持“新采购批次从 1 开始”与“同批次分批补交沿项目全局最大号续编”双模式。当用户拖入发票 PDF/截图、要求整理发票、转图片、按标准命名或归档到第 N 次发票发送时触发。
---

# InvoiceTidy / Invoice Organize（跨 AI 发票整理技能）

本技能通过独立本地脚本 `<SKILL_DIR>/scripts/invoice_kit.py` 执行所有确定性文件操作，兼容 Antigravity、Claude Code、Codex、Kimi、DeepSeek 及离线桌面软件。

## 核心规则

1. **双模式编号规则（严禁撞号）**：
   - **新采购批次（`new-batch`）**：全新采购项目或全新月份验收，新建批次目录，**固定从 `1` 开始编号**。
   - **同批次补交（`append`）**：同一批采购物资分多次陆续上传发票（例如在同一个采购项目下新建 `第二次发票发送`、`第三次发票发送`），以**整个采购项目根目录**为 `--batch-root`，**严格沿着该项目全部子目录中的全局最大号 `max_seq + 1` 续编**，绝不在新子目录里重新从 `1` 开始。
2. **输出目录零杂文件**：
   - 批次元数据集中保存在 `~/.invoicetidy/batches/`，绝不在用户发票目录中生成 `.json` 或 `.csv` 杂文件（除非显式需要）。
3. **命名与压缩标准**：
   - 单页发票：`<序号>-<价税合计两位小数>.png`（如 `1-97.74.png`、`37-18.00.png`）。
   - 多页发票：`<序号>-<价税合计两位小数>-01.png`、`-02.png`。
   - 实物照片：`<序号>-<价税合计>-实物.jpg`；支持**一票多图**，同一张发票有多张实物照时自动顺延为 `<序号>-<价税合计>-实物-2.jpg`、`-实物-3.jpg`（扫描最大号与统计张数时自动归并到同号发票，绝不重复加号）。
   - 单张体积上限：支持通过 `max_mb` 控制发票 PNG 与实物 JPG 单张体积上限，并支持对已有目录一键压缩。
4. **查重、OCR 兜底与安全底线**：
   - 跨整个 `--batch-root` 检查 20 位发票号码与文件 SHA-256。
   - 发现重复发票时**绝不编新号、绝不静默删除原件**；移入 `重复发票/` 或向用户报告重复来源等待确认。
   - 遇到无文字层的扫描件 PDF 或直接拖入的发票截图时，引擎会自动走离线 OCR 兜底（Windows 零依赖原生 `Windows.Media.Ocr` / 可选 `rapidocr`）；如 OCR 无法交叉核验，AI 应先用视觉能力准确读取**价税合计（大小写交叉核验）**、**20 位发票号码**、**开票日期**与**项目摘要**，再调用 `add-image` 统一入库。

## 标准调用命令

Python 入口：`python -X utf8 <SKILL_DIR>/scripts/invoice_kit.py`

### 1. 新批次整理（从 1 开始）
```bash
python -X utf8 scripts/invoice_kit.py new-batch \
  --out-parent "./invoices" \
  --name "2026-12-采购验收" \
  --append-total-to-dir \
  --inputs "./raw/a.pdf" "./raw/b.pdf" \
  --json
```

### 2. 同批次追加（沿整个项目全局最大号续编）
```bash
python -X utf8 scripts/invoice_kit.py append \
  --batch-root "./invoices/2026-11-采购验收" \
  --sub-dir "第四次发票发送" \
  --append-total-to-dir \
  --inputs "./raw/c.pdf" \
  --json
```
- 如需自动按 `第N次发票发送` 递增新建子目录，将 `--sub-dir "..."` 替换为 `--auto-sub-dir`。

### 3. 视觉识别截图/拍照后统一入库
```bash
python -X utf8 scripts/invoice_kit.py add-image \
  --batch-root "./invoices/2026-11-采购验收" \
  --sub-dir "第三次发票发送" \
  --file "./screenshot.png" \
  --amount "15.50" \
  --invoice-no "26442000013853507551" \
  --date "2026-12-01" \
  --item "内牙销" \
  --json
```

### 4. 审计已有项目
```bash
python -X utf8 scripts/invoice_kit.py audit \
  --batch-root "./invoices/2026-11-采购验收" \
  --json
```
