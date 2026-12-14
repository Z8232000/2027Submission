set -eo pipefail

# 环境设置
env_name=plugin
python_version=3.11
cd "$(dirname "$0")"

# 为当前仓库创建独立环境
eval "$(conda shell.bash hook)"
if ! conda env list | awk '{print $1}' | grep -Fx "$env_name"; then
    conda create -y -n "$env_name" "python=$python_version" pip
fi
conda activate "$env_name"
unset PYTHONPATH
python="$CONDA_PREFIX/bin/python"

# 安装本仓库的 mini-SWE-agent 和实验依赖
"$python" -m pip install -e ./mini-swe-agent swebench==4.1.0 coverup==0.6.3 litellm==1.112.2
"$python" -m pip install termcolor python-frontmatter json-repair toml tornado PyPDF2 python-docx \
    python-pptx pylatexenc bashlex grep-ast==0.3.3 tree-sitter==0.21.3 uvicorn==0.30.6
"$python" -m pip download --no-deps --only-binary=:all: openhands-ai==0.9.8 -d test_generation/vendor/codeact
(
    cd test_generation/vendor/codeact
    unzip -qo openhands_ai-0.9.8-*.whl 'openhands/*' 'agenthub/codeact_agent/*' 'openhands_ai-*.dist-info/LICENSE'
    # 避免自动导入浏览器、E2B 和云存储。保留 CodeActAgent、提示词和动作解析器。
    : > agenthub/__init__.py
    : > openhands/runtime/__init__.py
    echo 'from openhands.storage.files import FileStore' > openhands/storage/__init__.py
)
if [[ ! -e .env ]]; then
    umask 077
    printf 'OPENAI_API_KEY=\nOPENAI_API_BASE=\n' > .env
fi

# 验证图片接口和测试生成框架
export MSWEA_GLOBAL_CONFIG_DIR="$PWD"
export LITELLM_LOCAL_MODEL_COST_MAP=True
"$python" -m tests.test_plugin_interface
"$python" -c 'from test_generation import run, coverup_adapter, openhands_adapter; import swebench'
echo "安装完成。运行 conda activate $env_name，在 .env 中填写模型配置。"
