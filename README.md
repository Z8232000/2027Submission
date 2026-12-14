# 单 Agent 仓库图插件

在本机运行 `bash /data/zcx/Plugin/run.sh`。脚本顶部设置 run_id、题目、模型和并发数。每次独立实验换一个 run_id。

默认使用 dynamicplugin Conda 环境和本目录下的 SWE-bench Lite 数据。需要 Docker、Graphviz 和模型配置。优先读取本目录 .env，否则读取 /data/zcx/DynamicPlugin/mini-swe-agent/.env。密钥、数据集和运行结果不提交 Git。

runner.py 在首轮提供仓库结构图。默认 hint 模式额外提示查图场景，由同一个 Agent 决定是否调用 repo_graph。工具定义在 repair/mini_swe_adapter.py，任务模板在 mini-swe-agent/src/minisweagent/config/benchmarks/swebench.yaml。

支持模块依赖图、静态调用图、类图、动态时序图、对象状态图、执行覆盖图。后三种需要先在任务容器中用 /opt/dynamic_analyzer.py 采集轨迹，保存到 /testbed/.repo_graph_trace.json。

结果位于 runs/<run_id>/，agent/ 保存轨迹和预测，graphs/ 保存图片，evaluation.log 和 logs/ 保存官方评测记录。

从仓库根目录运行本地测试

```bash
conda activate dynamicplugin
export PYTHONPATH="$PWD:$PWD/mini-swe-agent/src"
for file in tests/test_*.py; do python -m tests.$(basename "$file" .py) || break; done
```
