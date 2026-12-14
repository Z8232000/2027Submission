#!/usr/bin/env bash
set -euo pipefail

# 实验设置
run_id=plugin-01
split=dev
tasks=(sqlfluff__sqlfluff-1625)
model=openai/gpt-6.2-sol
workers=1
python_env=/data/zcx/anaconda3/envs/dynamicplugin
config_dir=/data/zcx/DynamicPlugin/mini-swe-agent
export GRAPH_PILOT_MODE=hint

# 优先使用本仓库的框架和配置
cd "$(dirname "$0")"
project=$PWD
result="$project/runs/$run_id"
export PATH="$python_env/bin:$PATH"
export PYTHONPATH="$project:$project/mini-swe-agent/src"
export MSWEA_GLOBAL_CONFIG_DIR="$config_dir"
if [[ -f "$project/.env" ]]; then
    export MSWEA_GLOBAL_CONFIG_DIR="$project"
fi
export LITELLM_MODEL_REGISTRY_PATH="$project/mini-swe-agent/model_registry.json"
ids=$(IFS='|'; printf '%s' "${tasks[*]}")
mkdir -p "$result"
cd "$result"

# 首轮自动提供仓库概览，后续按需调用 repo_graph
python -u -B "$project/runner.py" \
    --subset "$project/SWE-bench_Lite" --split "$split" --filter "^($ids)$" \
    --workers "$workers" --output "$result/agent" --model "$model" \
    --model-class repair.mini_swe_adapter.GraphModel \
    --environment-class repair.mini_swe_adapter.GraphDockerEnvironment \
    -c swebench.yaml -c "environment.graph_output_dir=$result/graphs" \
    -c environment.max_snapshot_bytes=16777216 \
    -c 'environment.run_args=["--rm","--network","none"]' \
    -c agent.step_limit=30 -c agent.wall_time_limit_seconds=600 \
    -c agent.cost_limit=1.0 -c model.model_kwargs.timeout=90 2>&1 | tee -a agent.log

# 官方评测
python -u -B -m swebench.harness.run_evaluation \
    --dataset_name "$project/SWE-bench_Lite" --split "$split" --instance_ids "${tasks[@]}" \
    --predictions_path agent/preds.json --run_id "$run_id" --max_workers "$workers" \
    --timeout 600 2>&1 | tee -a evaluation.log
