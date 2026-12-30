# contract-approval-reviewer（合同审批与风险审查助手）

面向**中国法通用商事合同**（采购、销售、技术服务、NDA）的企业级合同审批与风险审查 Antigravity Plugin / Skill。

## 核心特性
- **100% 商用宽松协议**：全部直接与可选依赖均为 MIT / BSD-3-Clause / Apache-2.0 / PSF-2.0，零 GPL/AGPL/LGPL 导入，可安全用于企业内部与闭源商用场景。
- **本地离线运行**：合同原文无需上传任何外部云端服务，保护涉密商业条款与价格信息。
- **确定性规则核验**：
  - 人民币**大小写金额一致性**验算（支持 `万元`、`角`、`分`、`整`）
  - 分期付款**比例合计 = 100%** 校验
  - 含税/不含税/增值税率（`13%/9%/6%/3%/1%`）验算
  - 按合同类型核查必备要素与签章页
  - 立场感知型法律红线扫描（双重无效争议条款、无限连带责任、高额违约金、单方解约/变更、背景 IP 归属、自动续期等）
  - YAML 可配置**企业分级审批权限矩阵路由**
- **模板与多版本逐条 Diff**：自动高亮涉及数字、百分比、期限、主体与免责/连带关键词的高敏感改动。
- **Word / WPS 原生 OOXML 修订与批注引擎**：直接写入 `w:ins`、`w:del` 修订痕迹与 `word/comments.xml` 批注；遇跨异构样式 run、过大修改或歧义命中自动降级为批注，杜绝静默错改；交付前自动执行 XML 与 `python-docx` 双重 QA 校验。
- **同步交付四件套 + 审计清单**：
  1. `01_审批签报.md`（一页纸决策结论、审批链与红黄绿风险雷达）
  2. `02_逐条审查与修改意见书.md`（锚点、依据、改写方案与谈判话术）
  3. `03_<合同名>_redlined.docx`（原生修订批注版合同，针对 `.docx` 输入）
  4. `04_审批台账.csv`（UTF-8-SIG 防乱码）与 `04_审批台账.xlsx`（多工作表审批台账）
  5. `_AUDIT_MANIFEST.md`（SHA256 指纹、风险标记与 QA 校验记录）

## 安装

```powershell
# 核心依赖（纯 CPU，无 OCR）
powershell -ExecutionPolicy Bypass -File .\install-commercial.ps1

# 含离线扫描件 PDF OCR 依赖
powershell -ExecutionPolicy Bypass -File .\install-commercial.ps1 -WithOCR
```

或直接使用 `pip`：

```powershell
python -m pip install -r requirements-commercial.txt
```

## 快速使用

在插件根目录或任意目录下调用 CLI：

```powershell
# 一键全流程（提取 → 规则核验 → 审批路由 → Word修订批注 → QA校验 → 四件套报告）
python skills/contract-approval-reviewer/scripts/contract_cli.py pipeline "path/to/contract.docx" `
  --stance party_a `
  --type procurement `
  --out-dir "path/to/output"

# 单独对比标准模板与对方回稿
python skills/contract-approval-reviewer/scripts/contract_cli.py diff "template_v1.docx" "counterparty_v2.docx" `
  -o diff.json --md diff.md

# 应用自定义 redline_plan.json 并运行 QA 校验
python skills/contract-approval-reviewer/scripts/contract_cli.py redline "source.docx" --plan "redline_plan.json" -o "out_redlined.docx"
python skills/contract-approval-reviewer/scripts/contract_cli.py qa "out_redlined.docx" --original "source.docx"
```

## 运行单元测试

```powershell
python -m unittest discover -s skills/contract-approval-reviewer/scripts/tests -v
```

## 目录结构
- `skills/contract-approval-reviewer/SKILL.md`：Agent 审批 SOP、立场硬闸门与交付规范
- `skills/contract-approval-reviewer/playbooks/`：中国法通用商事规则库与企业审批权限矩阵示例
- `skills/contract-approval-reviewer/references/`：审查维度清单与 `redline_plan.json` Schema
- `skills/contract-approval-reviewer/scripts/`：模块化解析、规则、Diff、OOXML 修订、QA 与报告引擎

## 免责声明
本工具输出为辅助审批与风控参考意见，**不构成正式法律意见**。涉及重大金额、核心知识产权、跨境合规或 P0 级红线条款的合同，最终签署前须经执业律师或企业法务负责人复核签批。

## 协议
本项目源码基于 [MIT License](LICENSE) 开源；第三方依赖合规声明见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)。
