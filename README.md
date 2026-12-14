# 仓库可视化插件

插件为代码修复和测试生成提供仓库概览、模块依赖图、静态调用图、类图、动态时序图、对象状态图和执行覆盖图。

## 快速开始

准备好 Conda、Docker、Graphviz 和 unzip，在仓库根目录运行一次安装脚本。

```bash
bash setup.sh
```

脚本创建独立的 `plugin` 环境，安装本仓库的 mini-SWE-agent、SWE-bench、CoverUp 和 OpenHands CodeActAgent，并检查图片接口。

运行实验前执行 `conda activate plugin`。在根目录的 `.env` 中填写 `OPENAI_API_KEY`，使用自定义接口时填写 `OPENAI_API_BASE`。在对应任务脚本顶部选择模型。

## 数据集

首次运行任务时自动下载所选数据集的当前划分。也可以一次下载两个数据集的 dev 和 test，已有文件会跳过。

```bash
python download_datasets.py
```

| 数据集 | dev | test | 本地目录 |
| --- | ---: | ---: | --- |
| [SWE-bench Lite](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Lite) | 23 | 300 | `SWE-bench_Lite/data/` |
| [TestGenEval-Lite](https://huggingface.co/datasets/kjain14/testgenevallite) | 15 | 160 | `TestGenEval-Lite/data/` |

## 代码修复

```bash
bash run.sh
```

在 `run.sh` 顶部设置实验编号、题目、模型和并发数。实验使用 `SWE-bench_Lite/` 中的数据。

`runner.py` 在首轮提供仓库概览，后续由 Agent 按需调用 `repo_graph`。工具定义在 `repair/mini_swe_adapter.py`，任务模板在 `mini-swe-agent/src/minisweagent/config/benchmarks/swebench.yaml`。

结果保存在 `runs/<run_id>/`。`agent/` 保存轨迹和预测，`graphs/` 保存图片，`evaluation.log` 和 `logs/` 保存评测记录。

## 测试生成

```bash
python -m test_generation.run
```

在 `test_generation/run.py` 顶部选择 `coverup`、`openhands` 或 `mini`，用 `USE_GRAPHS` 开关图片。数据目录为 `TestGenEval-Lite/data/`，每道题的测试文件、图片和评测结果保存在 `runs/<run_id>/<id>/`。

## 本地测试

```bash
export MSWEA_GLOBAL_CONFIG_DIR=.
for file in tests/test_*.py; do python -m tests.$(basename "$file" .py) || break; done
```
