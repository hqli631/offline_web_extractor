# 每簇独立适配：最终交付

打开 [结果展示页](index.html) 或 [中文总报告](FINAL_REPORT.md)。四模型汇总见 [comparison.csv](comparison.csv)，逐簇结果见 [per_cluster.csv](per_cluster.csv)。

共65簇、1492页；650页适配、195页选择、647页留出评测。每簇独立从同一Qwen3-8B开始，三种训练方案共195份LoRA adapter。每个adapter只针对对应簇，不是一个通用共享Actor。

模型和完整轨迹保存在 ../../outputs/realweb_training.v15/downloaded/run15，各簇下 sft/adapter、grpo/adapter、opd/adapter。绝对路径和SHA256见 model_index.json。部署需同时加载原固定revision的Qwen3-8B基础模型、对应adapter及本项目受限候选动作工具；adapter不是独立完整基础模型，也不直接生成网页正文。模型加载与真实行为复现代码见 ../../tools/realweb15_verify.py。

原始网页、代表页及适配/选择/评测划分见 artifact_locations.json 中的tasks。API Teacher参考是silver，不保证等同人工金标。本轮留出页没有参与本轮更新，但属于历史已用数据，不是全新独立holdout。

训练日志和模型重载日志路径见 artifact_locations.json。完整产物哈希与秘密扫描结果见 delivery_audit.json；发布文件清单见 release_hashes.json。全部失败结果保留在 failure_cases.json。

本轮训练已结束，不再追加API或GPU训练。历史共享Actor的 results/latest 保留，未被本轮交付覆盖。
