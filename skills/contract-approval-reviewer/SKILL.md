---
name: contract-approval-reviewer
description: >-
  Enterprise PRC commercial contract approval and risk review skill for
  procurement, sales, tech service, and NDA agreements. Enforces a stance hard
  gate, runs deterministic amount/payment-ratio/VAT checks and YAML approval
  routing matrices, compares templates vs counterparty drafts, writes native
  OOXML Word/WPS tracked changes (w:ins/w:del) and comments with automated QA
  verification, and delivers a synchronized 4-piece package (executive approval
  memo, clause-by-clause review guide, redlined .docx, Excel/CSV ledger) plus
  _AUDIT_MANIFEST.md. 100% permissive commercial-safe stack (MIT/BSD/Apache-2.0).
---

# Contract Approval Reviewer（合同审批与风险审查助手）

用于执行中国法通用商事合同（**采购 / 销售 / 技术服务 / NDA**）的本地离线审批、确定性算术/合规校验、版本 Diff、Word 原生红线批注交付与四件套归档。

> **免责声明**：本 Skill 输出为企业内部审批与风控辅助参考，**不构成正式法律意见**。涉及 P0 否决红线、重大金额或核心 IP 的合同，签署前须经执业律师或企业法务负责人复核签批。

---

## 强制前置硬闸门（Hard Gate）

在输出**最终审批结论、红线修订计划或 `*_redlined.docx`** 之前，必须确认以下 4 项审批上下文（若用户指令已明确给出则直接推进，若缺失必须先向用户确认）：
1. **审查立场（`--stance`）**：`party_a`（甲方）/ `party_b`（乙方）/ `neutral`（中立）
2. **合同类型（`--type`）**：`procurement`（采购）/ `sales`（销售）/ `tech_service`（技术服务）/ `nda`（保密协议）/ `general`（通用商事）
3. **是否我方标准模板（`--standard-template`）**：标准模板 / 对方来稿 / 历史回稿
4. **合同金额（可选 `--amount`）**：若合同正文金额提取有歧义，须确认人民币含税总额以匹配企业审批权限矩阵

---

## 标准 5 步执行流水线

所有脚本位于 `<SKILL_DIR>/scripts/contract_cli.py`（请根据当前 Skill 安装目录定位，禁止硬编码本机路径）。

### Step 1：安全提取与风险指纹扫描
```powershell
python "<SKILL_DIR>/scripts/contract_cli.py" extract "<CONTRACT_PATH>" -o "<WORK_DIR>/extract.json"
```
若为扫描件 PDF 且已安装可选 OCR 依赖，可追加 `--ocr`。  
核对返回的 `risk_flags`：若含 `EXISTING_TRACK_CHANGES`、`EXISTING_COMMENTS`、`ENCRYPTED_PDF`、`LOW_TEXT_DENSITY`、`ENCODING_FALLBACK` 或 `EMPTY_DOCUMENT`，必须在审批签报中显式披露。

### Step 2：确定性规则核验与审批流路由
```powershell
python "<SKILL_DIR>/scripts/contract_cli.py" check "<CONTRACT_PATH>" `
  --stance <party_a|party_b|neutral> `
  --type <procurement|sales|tech_service|nda|general> `
  --out "<WORK_DIR>/check.json"
```
可选参数：`--amount <RMB数字>`、`--standard-template`、`--playbook <custom.yaml>`、`--matrix <custom_matrix.yaml>`。  
（如存在标准模板或上一轮版本，同步运行 `diff` 子命令定位对方暗改条款。）

```powershell
python "<SKILL_DIR>/scripts/contract_cli.py" diff "<TEMPLATE_V1>" "<DRAFT_V2>" -o "<WORK_DIR>/diff.json" --md "<WORK_DIR>/diff.md"
```

### Step 3：结合 Playbook 深度语义审查并编写 `redline_plan.json`
- 对照 `<SKILL_DIR>/references/review-checklist-cn.md` 与 `<SKILL_DIR>/playbooks/default-cn-commercial.yaml`，在确定性规则发现的基础上补充语义级风控发现（商业对价失衡、隐性交付陷阱、背景/前景 IP 边界、违约救济对等性、数据安全等）。
- 按 `<SKILL_DIR>/references/redline-plan-schema.md` 编写 `<WORK_DIR>/redline_plan.json`：
  - `target_text` 必须取自原文**最小精确片段**；
  - 高风险/模糊/跨段修改优先使用 `comment_only`；
  - 每一条必须给出明确的 `legal_basis` 与 `negotiation_fallback`。

### Step 4：一键生成四件套 + Word 原生修订批注 + 自动 QA 校验
```powershell
python "<SKILL_DIR>/scripts/contract_cli.py" pipeline "<CONTRACT_PATH>" `
  --stance <party_a|party_b|neutral> `
  --type <procurement|sales|tech_service|nda|general> `
  --plan "<WORK_DIR>/redline_plan.json" `
  --out-dir "<OUTPUT_DIR>" `
  --author "法务审批助手"
```
（若不传 `--plan`，`pipeline` 会自动依据确定性规则命中的 P0/P1 条款生成基线修订/批注计划，适合离线批处理与回归测试。）

### Step 5：复核交付物与向用户汇报
确认 `<OUTPUT_DIR>` 已完整生成且 QA 状态为 `PASSED`（仅针对 `.docx` 源）：
1. `01_审批签报.md` — 审批结论、审批权限链、商业要素与红黄绿风险雷达
2. `02_逐条审查与修改意见书.md` — 原文锚点、风险依据、替代表述与谈判话术
3. `03_<合同名>_redlined.docx` — Word/WPS 原生修订痕迹与批注版（源为 PDF/TXT 时显式标记 `SOURCE_NOT_DOCX_NO_REDLINE`）
4. `04_审批台账.csv`（UTF-8-SIG Excel 兼容）与 `04_审批台账.xlsx`（多工作表）
5. `_AUDIT_MANIFEST.md` — 输入 SHA256、全部 `risk_flags`、修订降级/未命中明细与 QA 报告

---

## 核心工程原则
- **零静默丢失**：任何降级（如超大修改、多处歧义、跨异构样式 run、扫描件低置信度、非 `.docx` 无法直接回写红线）必须显式记录在 `risk_flags` 与 `_AUDIT_MANIFEST.md` 中。
- **绝不覆盖源文件**：所有修订稿与报告一律输出到独立目标目录，源文件 SHA256 前后保持不变。
- **100% 商用安全**：禁止引入 `fitz`（PyMuPDF）、`extract_msg`、`py7zr` 或任何 GPL/AGPL/LGPL/CC-BY-NC 依赖。
