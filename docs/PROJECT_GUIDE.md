# 当前结构与复现

训练42簇965页；开发23个可评分簇527页。另4个固定开发簇缺可靠参考，未纳入均分。网页HTML位于项目外web_corpus_10k_v1，任务清单保留于outputs/realweb_training.v11/tasks.json。站点、页面哈希分离。

Qwen3-8B revision：b968826d9c46dd6066d109eabc6255188de91218。SFT选v9 step-100，GRPO选v10 group-4，OPD选v9 round-3。v12与最近v13效率训练均未改善，未替换OPD。v13完整覆盖250状态、63次更新，质量90.61、平均8.70步，触发质量护栏停止。权重本地保留，Git仅提供哈希和训练记录。

## 主要入口

- src/webextractor/extractor.py、content_blocks.py：正文和结构块。
- dom_similarity.py、dom_lsh.py、cluster_release.py：布局聚簇与共享规则验证。
- rule_registry.py、cpu_batch.py：版本、发布、回滚、缓存、CPU执行。
- cluster_episode.py：簇级工具轨迹。
- tools/realweb5_common.py、realweb5_worker.py：动作菜单、prompt与策略评分。
- tools/realweb8_protocol.py：当前原始评分。
- tools/realweb10_protocol.py：代表页反馈及最好已执行规则保留。
- tools/realweb9_runtime.py、realweb9_training.py：SFT和OPD。
- tools/realweb10_runtime.py、realweb10_train.py：GRPO及同工具评测。
- tools/realweb12_runtime.py、realweb12_exploration.py：上一轮修复专项训练。
- tools/realweb13_protocol.py、realweb13_prepare.py、realweb13_runtime.py：失败记忆、同状态短路线监督和完整数据覆盖训练。
- results/latest/opd_memory：最近训练的结果、行为检查、逐簇轨迹和核验。
- tools/realweb14_protocol.py、realweb14_prepare.py、realweb14_runtime.py：同状态短长路线对照及修复分支训练；results/latest/opd_repair保留最新小试结果，未通过质量门槛，不替换原OPD。

早期共享模块作为依赖保留，不表示所有历史入口仍受支持。GPU训练需要本地模型、语料和配置，clone不会自动启动付费调用。

## 复现

python -m tools.current_results 导出results/latest并核对质量拆分，不调用API。python -m unittest discover -s tests 运行离线测试。完整任务测试需要本地任务清单，Git携带的结果由test_current_results检查。

开发结果不能称为独立最终测试或任意网页准确率。Teacher silver可能有边界错误，质量分与严格通过率不同。

## 整理记录

2026-12-05：旧迭代移到D:/codex project/offline_web_extractor_archive/cleanup-20261205。凭据、虚拟环境和外部语料保留；权重和outputs忽略上传。当前展示名统一为OPD。
