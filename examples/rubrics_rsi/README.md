# 奖励校准实验源码

此目录包含 2026-12-08 实际运行的奖励修订、校准与连续 GRPO 实现。`scripts/` 中的 7 个 Python 文件保留训练时的原始字节，来源 SHA256 见[source_provenance.json](source_provenance.json)。公开包提供实验实现与离线核验材料；完整重训还需要本地模型、语料与冻结快照。

| 文件 | 作用 |
|---|---|
| scripts/charter_revision.py | 根据原文证据与预设准则提出奖励补充项 |
| scripts/v3_rules.py | 输出差异特征、AST表达式校验、补充优势动作分配 |
| scripts/reward_core.py | 质量/发布/条件效率的组相对信用 |
| scripts/v3_data.py、scripts/v6_evidence.py | 页面原文证据、独立校准和惩罚计算 |
| scripts/v6_train.py | 从SFT初始化，延续策略与优化器状态进行训练、复核与终评 |
| scripts/baseline_precheck.py | 冻结输入快照校验与SFT复现前置检查 |
| configs/revision_charter_v6.json | 实际奖励修订准则；保留原实验元数据 |
| configs/rsi_v6.example.json | 训练超参数；模型和数据路径已替换为占位符 |
| verify_results.py | 标准库离线结果核验 |

## 无GPU核验

在仓库根目录运行：

    python examples/rubrics_rsi/verify_results.py

仅核验JSON、逐任务指标、连续性和源码哈希，不重新提取页面，也不重新推理。

## 重训所需条件

GPU环境需要兼容的torch、transformers、peft、safetensors、bitsandbytes以及Qwen3-8B基础权重和原SFT step100 adapter。源码从冻结snapshot/code导入原工具实现；需要原始HTML、silver、角色页面划分与snapshot_hashes.json。当前公开包未包含权重、网页语料和完整冻结快照，不能仅凭此目录精确重训。

独立运行目录应包含scripts/、configs/rsi_v6.json、configs/revision_charter_v6.json与wall_ledger.json；ledger包含start（Unix秒）和cap（秒），本次上限18000秒。配置中的prep指向冻结inputs，run目录须不存在。完整准备并校验后，训练入口为python scripts/v6_train.py。不要直接在仓库根目录执行这个GPU入口。

源码保留历史名称如train_arm、updates_per_arm，但本次仅调用一个CHAIN。修订发生在同一循环内；第二轮既不重置策略模型也不重建优化器。最终训练停止后才恢复选定权重用于单独终评。

配置中的status来自实验前候选库，不表示所有方法均已采用。实际采用与否以[校准结果](../../results/rubrics_rsi/calibration.json)、两轮decision及[结果摘要](../../results/rubrics_rsi/summary.json)为准。相同表达式的不同hash可能包含不同证据ID，不等于表达式发生改变。

详细说明见[Rubrics 奖励校准](../../docs/RUBRICS_RSI.md)。
