# 项目三：网页簇共享规则与 Agent 训练

先按布局聚簇，为每簇生成、验证并发布共享XPath，由CPU批量提取。异常页面进入受限Agent修复。Actor采用Qwen3-8B，对比基础模型、SFT、SFT＋GRPO和OPD。

## 当前结果

相同23个开发簇527页；逐页Qwen3.8-max输出作为silver参考；开发集已用于选模型，不是独立测试。

| 模型 | 质量分 | 平均搜索步数 | 页面均分的簇平均 | 第十分位的簇平均 |
|---|---:|---:|---:|---:|
| Qwen3-8B 基础模型 | 87.38 | 7.57 | 88.5434 | 82.7042 |
| SFT | 87.57 | 5.65 | 88.5703 | 83.5778 |
| SFT＋GRPO | 88.15 | 6.00 | 89.0731 | 84.4796 |
| OPD | 92.14 | 8.52 | 93.0413 | 88.5416 |

质量分：完整性35%、纯净度30%、结构20%、标题7.5%、格式7.5%；每簇80%页面均分＋20%第十分位，再对簇平均。质量分不是准确率。

- [当前结果](results/latest/index.html)
- [质量拆分](results/latest/quality_components.json)
- [最新训练规划](docs/TRAINING_PLAN.md)
- [项目结构与复现](docs/PROJECT_GUIDE.md)
- [最新修复方向训练](results/latest/opd_repair/index.html)：20次小试更新，留出首选命中15.8%→23.7%；完整质量91.58、平均8.48步，未过质量护栏，保留原OPD。
- [上一轮效率训练](results/latest/opd_memory/index.html)：250状态、63次更新，质量90.61、平均8.70步。

## 目录

| 目录 | 内容 |
|---|---|
| src/webextractor | 提取、聚簇、规则注册、CPU执行和Rubrics |
| tools | 当前训练、结果导出及必要共享依赖 |
| tests | 保留功能的离线测试 |
| samples | 小型测试样本；正常浏览使用原站链接 |
| docs | 当前说明、协议和近期训练规划 |
| results/latest | 可提交的结果、逐簇轨迹及训练摘要 |
| outputs | 本地任务数据、选中adapter和最近证据；不上传Git |

旧实验移到项目外本地归档。凭据、权重、网页语料及虚拟环境不进入Git。

## 使用

Python3.10+，安装requirements.txt。Windows使用run.cmd。

    python -m pip install -r requirements.txt
    ./run.cmd extract --show-candidates
    ./run.cmd test
    python -m tools.current_results

GPU依赖见训练规划。仅Actor更新参数，Reference和Critic为固定工具流程。策略选择受限候选动作，不是任意XPath生成。API Key仅从本机环境变量读取。
