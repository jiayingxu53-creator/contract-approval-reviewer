# `redline_plan.json` Schema 说明

`redline_plan.json` 是连接“语义/规则风控审查”与“Word 原生 OOXML 修订/批注回写引擎”的结构化契约文件。

## 顶层结构

```json
{
  "author": "法务审批助手",
  "initials": "LA",
  "items": [
    {
      "id": "R001",
      "severity": "P0",
      "category": "争议解决",
      "action": "replace",
      "paragraph_anchor": "P012",
      "target_text": "向甲方所在地仲裁委员会申请仲裁或向人民法院起诉",
      "replacement_text": "向甲方所在地有管辖权的人民法院提起诉讼",
      "comment": "[P0][争议解决] 原条款同时约定仲裁与诉讼，依据《仲裁法》司法解释第7条可能导致仲裁条款无效，建议仅保留法院诉讼。",
      "legal_basis": "《仲裁法》司法解释第7条",
      "negotiation_fallback": "若对方坚持仲裁，可改为明确唯一的仲裁机构名称。",
      "force_large_edit": false
    }
  ]
}
```

## 字段说明

| 字段 | 必填 | 说明 |
| :--- | :---: | :--- |
| `id` | 是 | 唯一编号，如 `R001` |
| `severity` | 是 | `P0`（否决红线）/ `P1`（必改项）/ `P2`（优化建议） |
| `category` | 是 | 风险类别，如 `价款与付款`、`违约责任`、`知识产权` |
| `action` | 是 | `replace`（删除+插入修订）、`delete`（仅删除修订）、`insert_after`（锚点后插入）、`comment_only`（仅添加批注） |
| `paragraph_anchor` | 否 | 段落锚点（如 `P008`）或表格单元格锚点（如 `T01-R02-C03`）；指定后优先精准定位该节点 |
| `target_text` | 是* | 原文待改/批注的**最小精准片段**（避免整段替换） |
| `replacement_text` | 条件 | `replace` / `insert_after` 必填 |
| `comment` | 否 | 写入 Word 批注栏的说明文字（含风险等级、依据与建议） |
| `legal_basis` | 否 | 法条或内部 Playbook 依据 |
| `negotiation_fallback` | 否 | 谈判退让/折中方案（写入意见书与审批台账） |
| `force_large_edit` | 否 | 默认 `false`；单次修订超过 120 字或占段落长度 >80% 时自动降级为批注 |

## 安全降级机制（Zero Silent Loss）
1. **超大修改降级**：`target_text` > 120 字或 > 段落总长 80%（且未显式 `force_large_edit: true`）→ 自动降级为 `comment_only`，记录 `REDLINE_DOWNGRADED_TO_COMMENT (OVERSIZED_EDIT)`。
2. **多处歧义降级**：未指定 `paragraph_anchor` 且 `target_text` 命中多于 1 处 → 自动降级为首批注，记录 `REDLINE_DOWNGRADED_TO_COMMENT (AMBIGUOUS_TARGET)`。
3. **跨异构样式 Run 降级**：待改片段跨越不同格式 run 且无法安全保持原格式拆分 → 自动降级为该段落批注并附完整建议改写，记录 `REDLINE_DOWNGRADED_TO_COMMENT (CROSS_RUN_SPAN)`。
4. **未命中记录**：`target_text` 未在文档中找到 → 记录 `REDLINE_TARGET_NOT_FOUND`，绝不静默吞掉。
