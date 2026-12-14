"""TestGenEval-Lite 整文件生成和官方评测。"""

import json
import subprocess
import sys
from pathlib import Path

import pyarrow.parquet as pq

from download_datasets import TEST_GEN, download

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "test_generation/vendor"
LIMITS = ["--network=none", "--cpus=2", "--memory=8g"]

sys.path.insert(0, str(VENDOR))
from swebench_docker.constants import EVAL_HOME, IMAGE_ROOT, MAP_REPO_TO_TEST_FRAMEWORK, MAP_VERSION_TO_INSTALL, TASK_FILE
from swebench_docker.swebench_utils import get_eval_reports_for_dir, get_test_directives


def load_tasks(split, ids):
    """按数据集 id 选题，同一 issue 可以对应多个测试文件。"""
    rows = pq.read_table(download(TEST_GEN, split)).to_pylist()
    by_id = {row["id"]: row for row in rows}
    return [by_id[key] for key in ids] if ids else rows


def image(row):
    """选择官方仓库版本镜像或实例镜像。"""
    repo = row["repo"].replace("/", "_")
    spec = MAP_VERSION_TO_INSTALL[row["repo"]][row["version"]]
    tag = "instance:" + row["instance_id"] if spec.get("instance_image") else "testbed:" + row["version"]
    return f"kdjain/swe-bench-{repo}-{tag}"


def evaluate(row, suite, out, model):
    """只向新容器提交生成的测试，按官方 full 规则计算覆盖率和变异得分。"""
    pred = dict(id=row["id"], instance_id=row["instance_id"], model_name_or_path=model,
                preds={"full": [suite]})
    (out / "preds.jsonl").write_text(json.dumps(pred) + "\n")
    directives = get_test_directives(row)
    task = dict(row, **pred, test_directives=directives,
                test_cmd=f"{MAP_REPO_TO_TEST_FRAMEWORK[row['repo']]} {' '.join(directives)}")
    task_path = out / "task.json"
    task_path.write_text(json.dumps(task))
    task_path.chmod(0o644)
    results = IMAGE_ROOT / "tmp" / "results"
    cmd = ["docker", "create", *LIMITS, "-e", "SETTING=full", "-e", "TIMEOUT=600",
           "-e", f"LOG_DIR={results}", "-e", "SKIP_MUTATION=False",
           "-v", f"{task_path}:{TASK_FILE}:ro",
           "-v", f"{VENDOR}/swebench_docker:{EVAL_HOME}/swebench_docker:ro",
           "--entrypoint", "bash", image(row), "-c",
           'mkdir "$LOG_DIR" && python -m swebench_docker.evaluate_instance']
    cid = subprocess.check_output(cmd, text=True).strip()
    logs = out / "evaluation"
    try:
        with (out / "evaluation.log").open("w") as log:
            subprocess.run(["docker", "start", "-a", cid], stdout=log, stderr=subprocess.STDOUT,
                           timeout=5400, check=True)
        subprocess.run(["docker", "cp", f"{cid}:{results}", str(logs)], check=True)
    finally:
        subprocess.run(["docker", "rm", "-f", cid], stdout=subprocess.DEVNULL)
        task_path.unlink()
    report = get_eval_reports_for_dir(str(logs), {row["id"]: row}, model)[row["id"]]
    (out / "result.json").write_text(json.dumps(report, indent=2))
    return report
