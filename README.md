# 网页簇共享规则与 Agent 训练

先按布局聚簇，为每簇生成、验证并发布共享XPath，由CPU批量提取。异常页面进入受限Agent修复。Actor采用Qwen3-8B，对比基础模型、SFT、SFT＋GRPO和OPD，并以条例驱动RSI检验Rubrics反馈对训练奖励的改进。

当前主方案采用共享Actor：每种方案维护一套模型参数，各网页簇使用自己的代表页、搜索状态与抽取规则。2026-12-05经用户确认，逐簇独立适配作为补充实验保留，不替换主方案。共享参数不代表所有簇共用同一条XPath。见[方案选择说明](docs/ACTOR_STRATEGY.md)。

## 当前结果

相同23个开发簇527页；逐页Qwen3.8-max输出作为silver参考；开发集已用于选模型，不是独立测试。

| 模型 | 质量分↑ | 达标页覆盖率↑ | 严重缺陷率↓ | 平均搜索步数↓ |
|---|---:|---:|---:|---:|
| Qwen3-8B 基础模型 | 87.38 | 52.14% | 13.04% | 7.57 |
| SFT | 87.57 | 49.48% | 12.85% | 5.65 |
| SFT＋GRPO | 88.15 | 51.18% | 13.04% | 6.00 |
| OPD | 92.14 | 59.94% | 10.40% | 8.52 |
| 条例 RSI＋GRPO（选定权重） | 90.98 | 53.88% | 9.45% | 6.39 |

质量分：完整性35%、纯净度30%、结构20%、标题7.5%、格式7.5%；每簇80%页面均分＋20%第十分位，再对簇平均。质量分不是准确率。

- [Rubrics反馈与条例RSI：方法、校准和结果](docs/RUBRICS_RSI.md)
- [RSI逐簇结果与网页证据](results/rubrics_rsi/README.md)
- [当前结果](results/latest/index.html)
- [质量拆分](results/latest/quality_components.json)
- [最新训练规划](docs/TRAINING_PLAN.md)
- [项目结构与复现](docs/PROJECT_GUIDE.md)
- [最新修复方向训练](results/latest/opd_repair/index.html)：20次小试更新，留出首选命中15.8%→23.7%；完整质量91.58、平均8.48步，未过质量护栏，保留原OPD。
- [上一轮效率训练](results/latest/opd_memory/index.html)：250状态、63次更新，质量90.61、平均8.70步。

## 基于 Rubrics 反馈的奖励修订

条例RSI选定权重质量分为 **90.98**：相对原GRPO的88.15提高 **2.82分**，严重缺陷率从13.04%降至9.45%；平均步数由6.00增至6.39。OPD保留为另一条训练路线，不与RSI混为同一实验。

训练仅在开头从原SFT初始化一次。每轮用当前Actor采样，根据输出、silver参考与网页源见证提出奖励补充项，经跨页/跨簇校准后进入GRPO；下一轮继续使用最新Actor与同一优化器状态。最终展示评分和推理动作口径保持冻结，奖励修订阶段API调用为0。第一轮启用代码遗漏项，第二轮复核后保留；未通过校准的候选不投入训练。

正式结果采用预设流程选出的第18次尝试检查点。连续训练末Actor的 **91.86分／7.48步** 单独保留为终点诊断。没有同起点普通GRPO消融，不能把全部差值独立归因于条例；自动采用列表为空，原主模型未被替换。完整方法、网页案例、候选排列敏感性和运行条件见[RSI说明](docs/RUBRICS_RSI.md)。

## 项目更新与补充实验

- [共享策略方案与模型选择](docs/ACTOR_STRATEGY.md)
- [近期实验索引](docs/EXPERIMENT_STATUS.md)：区分已完成实验、未通过门槛的尝试与未采用结果。
- [逐页面集合独立适配对照](results/per_cluster_adaptation.v15/README.md)：补充实验，不替换共享策略主方案。

## 目录

| 目录 | 内容 |
|---|---|
| src/webextractor | 提取、聚簇、规则注册、CPU执行和Rubrics |
| tools | 当前训练、结果导出及必要共享依赖 |
| tests | 保留功能的离线测试 |
| samples | 小型测试样本；正常浏览使用原站链接 |
| docs | 当前说明、协议和近期训练规划 |
| results/latest | 可提交的结果、逐簇轨迹及训练摘要 |
| examples/rubrics_rsi | 条例、奖励表达式、证据提取与连续GRPO的实验源码 |
| results/rubrics_rsi | 选定权重、末Actor、校准与网页对照证据 |
| outputs | 本地任务数据、选中adapter和最近证据；不上传Git |

旧实验移到项目外本地归档。凭据、权重、网页语料及虚拟环境不进入Git。

## 使用

Python3.10+，安装requirements.txt。Windows使用run.cmd。

    python -m pip install -r requirements.txt
    ./run.cmd extract --show-candidates
    ./run.cmd test
    python -m tools.current_results

运行完整离线回归测试前，安装开发依赖：`python -m pip install -r requirements-dev.txt`。测试包含SSH配置校验，但不会建立远程连接；依赖原始任务数据的分区检查可使用已发布的页面ID清单。未安装PyTorch时，相关张量测试会明确跳过。

GPU依赖见训练规划。仅Actor更新参数，Reference和Critic为固定工具流程。策略选择受限候选动作，不是任意XPath生成。API Key仅从本机环境变量读取。
