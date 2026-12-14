#!/usr/bin/env bash
set -euo pipefail

# 使用现有 Python 3.11 环境，只加载本地 CodeAct 所需模块。
cd "$(dirname "$0")"
python=/data/zcx/anaconda3/envs/dynamicplugin/bin/python
"$python" -m pip install termcolor python-frontmatter json-repair toml tornado PyPDF2 python-docx \
    python-pptx pylatexenc bashlex grep-ast==0.3.3 tree-sitter==0.21.3 uvicorn==0.30.6
"$python" -m pip download --no-deps --only-binary=:all: openhands-ai==0.9.8 -d vendor/codeact
cd vendor/codeact
unzip -qo openhands_ai-0.9.8-*.whl 'openhands/*' 'agenthub/codeact_agent/*' 'openhands_ai-*.dist-info/LICENSE'
# 避免自动导入浏览器、E2B 和云存储。保留 CodeActAgent、提示词和动作解析器。
: > agenthub/__init__.py
: > openhands/runtime/__init__.py
echo 'from openhands.storage.files import FileStore' > openhands/storage/__init__.py
