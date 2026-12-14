"""生成完整测试文件，然后在独立容器中评测。"""

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

# 实验设置。TASKS 为空时跑整个 split，独立实验使用不同的 RUN_ID。
ROOT = Path(__file__).resolve().parents[1]
RUN_ID = "testgen-01"
SPLIT = "dev"
TASKS = ["marshmallow-code__marshmallow-1359-0"]
HOST = "coverup"  # coverup、openhands 或 mini
USE_GRAPHS = True
MODEL = "openai/gpt-6.2-sol"
MAX_SEGMENTS = 3  # CoverUp 冒烟设置，全文件实验改为 None
MAX_ATTEMPTS = 3
CONFIG = ROOT if (ROOT / ".env").exists() else Path("/data/zcx/DynamicPlugin/mini-swe-agent")

sys.path[:0] = [str(ROOT), str(ROOT / "mini-swe-agent/src")]
os.environ["MSWEA_GLOBAL_CONFIG_DIR"] = str(CONFIG)
os.environ["LITELLM_MODEL_REGISTRY_PATH"] = str(ROOT / "mini-swe-agent/model_registry.json")

from minisweagent.agents.default import DefaultAgent
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.models.litellm_model import LitellmModel
from repair.mini_swe_adapter import GraphDockerEnvironment, GraphModel
from test_generation.benchmark import LIMITS, evaluate, image, load_tasks


def prepare(env, row):
    """在一次性容器里重建可见快照，保留原安装路径，移除参考测试与历史。"""
    for name in (row["code_file"], row["test_file"]):
        path = Path(name)
        if path.is_absolute() or set(path.parts) & {"..", ".git"}:
            raise ValueError(name)
    setup = r"""
set -eo pipefail
repo="${REPO_DIR:-${TESTBED:?}}"
test -d "$repo/.git"
mkdir /tmp/snapshot
git -C "$repo" archive "$1" | tar -xf - -C /tmp/snapshot
cd /tmp/snapshot
rm -f -- "$2"
cat > "$3"
git init -q
git add -A
mv "$repo" /tmp/old-checkout
mv /tmp/snapshot "$repo"
rm -rf /tmp/old-checkout
ln -s "$repo" /tmp/testbed
if [ "${IMAGE_TYPE:-conda}" = conda ]; then
    echo 'source activate "$TESTBED_NAME"' > /tmp/activate
else
    touch /tmp/activate
fi
"""
    subprocess.run(["docker", "exec", "-i", env.container_id, "bash", "-c", setup,
                    "bash", row["base_commit"], row["test_file"], row["code_file"]],
                   input=row["code_src"], text=True, check=True, timeout=120)
    env.config.cwd = "/tmp/testbed"
    env.config.env["BASH_ENV"] = "/tmp/activate"


class TestAgent(DefaultAgent):
    """有图组在首轮展示概览，后续由 Agent 自选局部图。"""

    def step(self):
        if self.n_calls == 0 and USE_GRAPHS:
            request = {"target": ".", "view": "repository_overview"}
            result = self.env.execute({"repo_graph": json.dumps(request)})
            if result["returncode"]:
                raise RuntimeError(result["output"])
            self.add_messages(result["image_message"])
        return super().step()


def mini(env, row, out):
    """沿用现有工具接口，只收集目标测试文件。"""
    model = GraphModel if USE_GRAPHS else LitellmModel
    prompt = ("Write a complete pytest suite. Use bash to inspect the repository, write and run tests. "
              "Modify only the requested test file. Finish with a standalone command "
              "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT")
    if USE_GRAPHS:
        prompt += ("\nUse repo_graph as needed. Save dynamic traces in the current repository root "
                   "as .repo_graph_trace.json. The working directory is /tmp/testbed.")
    agent = TestAgent(model(model_name=MODEL, model_kwargs={"timeout": 90}), env,
                      system_template=prompt, instance_template="{{ task }}",
                      step_limit=30, cost_limit=1, wall_time_limit_seconds=600,
                      output_path=out / "agent.traj.json")
    info = agent.run(f"Test {row['code_file']} in {row['test_file']}.")
    if info["exit_status"] != "Submitted":
        raise RuntimeError(info["exit_status"])


def read_suite(env, row):
    """只读取目标文件，不提交容器中其他改动。"""
    result = env.execute({"command": "cat -- " + shlex.quote(row["test_file"])})
    if result["returncode"]:
        raise RuntimeError(result["output"])
    return result["output"]


def run(row):
    """生成和评测分开运行，只有生成的测试代码进入评测容器。"""
    out = ROOT / "runs" / RUN_ID / row["id"]
    out.mkdir(parents=True)
    settings = dict(host=HOST, model=MODEL, graphs=USE_GRAPHS, split=SPLIT,
                    code_file=row["code_file"], test_file=row["test_file"],
                    max_segments=MAX_SEGMENTS, max_attempts=MAX_ATTEMPTS)
    (out / "settings.json").write_text(json.dumps(settings, indent=2))
    start = time.monotonic()
    options = dict(image=image(row), cwd="/tmp", interpreter=["bash", "-c"],
                   run_args=["--rm", "--entrypoint=", *LIMITS], pull_timeout=600)
    if USE_GRAPHS:
        env = GraphDockerEnvironment(**options, graph_output_dir=out / "graphs", max_snapshot_bytes=16777216)
    else:
        env = DockerEnvironment(**options)
    try:
        prepare(env, row)
        if HOST == "coverup":
            from test_generation.coverup_adapter import generate
            suite = generate(env, row, out, MODEL, USE_GRAPHS, MAX_SEGMENTS, MAX_ATTEMPTS)
        elif HOST == "mini":
            mini(env, row, out)
            suite = read_suite(env, row)
        elif HOST == "openhands":
            from test_generation.openhands_adapter import generate
            generate(env, row, out, MODEL, USE_GRAPHS)
            suite = read_suite(env, row)
        else:
            raise ValueError(HOST)
    finally:
        env.cleanup()
    (out / "generated.py").write_text(suite)
    settings["generation_seconds"] = time.monotonic() - start
    (out / "settings.json").write_text(json.dumps(settings, indent=2))
    print(row["id"], evaluate(row, suite, out, HOST), flush=True)


if __name__ == "__main__":
    for task in load_tasks(SPLIT, TASKS):
        run(task)
