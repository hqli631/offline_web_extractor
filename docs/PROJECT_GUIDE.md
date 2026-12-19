# 项目结构与运行指南

本项目围绕工具调用 Agent 的多步决策开展后训练实验。网页提取作为可执行任务，提供候选配置、动作反馈和质量验证；训练主体是模型在当前状态下选择工具动作的能力。

## Agent 与工具交互

1. **状态观测：**输入任务信息、候选配置、执行历史与已获得的工具反馈。页面分析使用 DOM 特征相似度选取结构相近的网页，并确定代表页。
2. **动作选择：**模型在合法动作集合内选择配置、修订操作、执行或终止动作，由程序解析并分发到工具。
3. **工具执行：**调用 Python、lxml 与 XPath 完成 HTML 解析、内容提取和结果检查，批量执行经验证的配置。
4. **反馈更新：**记录动作和工具输出，更新下一轮观测，由模型继续调整或结束任务。

候选配置由程序工具提供，模型负责选择、调整与验证。逐页参考和质量评价由固定工具流程提供；参数更新发生在策略模型上。

## 核心代码

| 能力 | 入口 |
|---|---|
| 正文提取与结构块处理 | `src/webextractor/extractor.py`、`content_blocks.py` |
| DOM 特征相似度检索与配置验证 | `dom_similarity.py`、`dom_lsh.py`、`cluster_release.py` |
| 配置版本、发布、回滚与 CPU 批量执行 | `rule_registry.py`、`cpu_batch.py` |
| 多步工具交互与任务轨迹 | `cluster_episode.py` |
| 合法动作、状态输入与动作概率计算 | `tools/realweb5_common.py`、`realweb5_worker.py` |
| 质量评价与执行反馈 | `tools/realweb8_protocol.py`、`realweb10_protocol.py` |
| LoRA SFT 与 OPD | `tools/realweb9_runtime.py`、`realweb9_training.py` |
| GRPO 训练与同工具评测 | `tools/realweb10_runtime.py`、`realweb10_train.py` |
| 奖励修订、校准与连续 GRPO | [实验源码说明](../examples/rubrics_rsi/README.md) |
| 当前结果导出与离线核验 | `tools/current_results.py` |

## 数据与模型记录

主实验使用 42 个训练任务、965 页，以及 23 个可评分开发任务、527 页。另 4 个固定开发任务缺可靠参考，未纳入均分。站点与页面哈希用于检查数据划分。网页 HTML 和完整任务清单保存在本地；仓库提供精简结果与核验材料。

复现实验基础模型为 Qwen3-8B，revision 为 `b968826d9c46dd6066d109eabc6255188de91218`。SFT 采用 v9 step-100，GRPO 采用 v10 group-4，OPD 采用 v9 round-3；各方案在相同工具协议下比较。追加效率训练未通过质量门槛，原 OPD 主结果保留。补充实验的实际状态见[实验索引](EXPERIMENT_STATUS.md)。

文档、展示标签使用统一技术表述；代码路径、机器字段和冻结训练快照保留原始标识，用于关联实现与历史证据。

## 运行与复现

```powershell
python -m pip install -r requirements-dev.txt
python run.py extract --show-candidates
python run.py test
python -m tools.current_results
python examples/rubrics_rsi/verify_results.py
```

`tools.current_results` 核验已发布的质量拆分与文件哈希；本地存在完整实验目录时可重新导出结果。分区检查使用本地任务清单，或仓库中的精简页面 ID 清单。以上离线入口不启动 GPU、SSH 或付费 API 调用。

完整训练还需要兼容的 PyTorch、Transformers、PEFT、safetensors、bitsandbytes，以及本地模型、语料和配置。早期模块保留为依赖，具体运行条件以各实验文档为准。凭据、权重、虚拟环境和本地输出目录通过 `.gitignore` 排除。

开发集已用于调参与模型选择，逐页 silver 参考可能存在边界错误；结果不能解释为独立人工评测或任意网页上的泛化能力。
