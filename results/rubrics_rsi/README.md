# 奖励校准结果与证据

正式选定权重：**质量90.98，平均6.39步**。训练末权重：**质量91.86，平均7.48步**，仅作训练终点诊断。二者不混用。

| 文件 | 内容 |
|---|---|
| [summary.json](summary.json) | 原模型及奖励校准对比、三个菜单、留出任务、训练状态 |
| [cluster_results.json](cluster_results.json) | SFT/选定权重/训练末权重的九组逐任务结果；可重算质量、覆盖率、缺陷率和步数 |
| [calibration.json](calibration.json) | 两轮候选检验与误罚统计，来自原校准报告 |
| [R1_decision.json](R1_decision.json)、[R2_decision.json](R2_decision.json) | 首轮试训代码遗漏项，次轮保留 |
| [revision_boundary_before.json](revision_boundary_before.json)、[revision_boundary_after.json](revision_boundary_after.json) | 奖励复核边界策略模型和优化器hash一致 |
| [penalty_audit.json](penalty_audit.json) | 38组152条路线的奖励重算审计 |
| [page_examples.json](page_examples.json) | SFT对选定权重的网页输出、silver参考、规则和SHA；同时包括回归页 |
| [source_receipt.json](source_receipt.json) | 完整本地来源文件hash与导出范围 |
| [manifest.json](manifest.json) | 公开结果包的文件hash |

在仓库根目录运行python examples/rubrics_rsi/verify_results.py进行标准库离线核验。冻结silver评测不是人工准确率；网页案例事后选取，缺少匹配训练配置与更新预算的普通 GRPO 消融。详见[方法与结果](../../docs/RUBRICS_RSI.md)。
