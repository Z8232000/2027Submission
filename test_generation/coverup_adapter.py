"""复用 CoverUp 的分段、提示词、工具调用和覆盖率反馈循环。"""

import ast
import asyncio
import json
import shlex
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from coverup import coverup as cu
from coverup.prompt.gpt_v2 import GptV2Prompter


def merge_tests(files):
    """将各段的导入与辅助定义前置，避免同名测试覆盖。"""
    preamble, tests = [], []
    for i, path in enumerate(files):
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name.startswith(("test", "Test")):
                node.name += f"_segment_{i}"
                tests.append(ast.unparse(node))
            else:
                preamble.append(ast.unparse(node))
    return "\n\n".join([*dict.fromkeys(preamble), *tests]) + "\n"


def generate(env, row, out, model, graphs, limit, attempts):
    """主机只解析源码，生成的 Python 测试只在任务容器内执行。"""
    source = row["code_file"]
    target = shlex.quote(row["test_file"])
    local = out / "source" / source
    local.parent.mkdir(parents=True)
    local.write_text(row["code_src"])
    parts = out / "parts"
    parts.mkdir()
    args = SimpleNamespace(src_base_dir=out / "source", tests_dir=parts, prefix="generated",
                           dry_run=False, max_attempts=attempts, repeat_tests=0, pytest_args="",
                           isolate_tests=False, branch_coverage=True, show_details=False,
                           save_coverage_to=None, install_missing_modules=False)

    def measure(test):
        """以空测试集为起点，用镜像内 coverage.py 统计目标文件的行和分支。"""
        script = """import coverage, sys
cov = coverage.Coverage(branch=True, config_file=False)
cov.start()
status = 0
if len(sys.argv) > 2:
    import pytest
    status = pytest.main(["-qq", "-x", "--disable-warnings", sys.argv[2]])
cov.stop()
if status:
    sys.exit(int(status))
cov.json_report(morfs=[sys.argv[1]], outfile=".git/target.json")
"""
        cmd = ["docker", "exec", "-i", "-w", env.config.cwd, "-e", f"BASH_ENV={env.config.env['BASH_ENV']}",
               env.container_id, "bash", "-ec"]
        run = "python -c " + shlex.quote(script) + " " + shlex.quote(source)
        if test is not None:
            run = f"cat > {target}\n{run} {target}"
        result = subprocess.run([*cmd, run], input=(test or "").encode(), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=90)
        result.check_returncode()
        data = json.loads(subprocess.check_output(["docker", "exec", "-w", env.config.cwd, env.container_id, "cat", ".git/target.json"]))
        return {"files": {str(local): next(iter(data["files"].values()))}}

    async def check_candidate(test, **kwargs):
        """把 pytest 的失败输出交回 CoverUp 继续修正。"""
        return measure(test)

    class Prompter(GptV2Prompter):
        """首轮查静态图，候选测试未增加覆盖时再提供实际执行图。"""

        def initial_prompt(self, segment):
            """优先查询当前方法或类，重名时用外层类限定。"""
            messages = super().initial_prompt(segment)
            if not graphs:
                return messages
            query = dict(target=self.symbol(segment), file=source, view="static_calls", max_nodes=12)
            result = env.execute({"repo_graph": json.dumps(query)})
            if result["returncode"]:
                query = dict(target=source, view="module_imports", max_nodes=12)
                result = env.execute({"repo_graph": json.dumps(query)})
            if result["returncode"]:
                raise RuntimeError(result["output"])
            messages.append(result["image_message"])
            return messages

        def symbol(self, segment):
            """由 CoverUp 的上下文行号定位所属类。"""
            names = [classes[end - 1] for _, end in segment.context]
            return ".".join([*names, segment.name])

        def missing_coverage_prompt(self, segment, missing_lines, missing_branches):
            """独立重放未增覆盖的测试，避免 sys.settrace 干扰 coverage.py。"""
            messages = super().missing_coverage_prompt(segment, missing_lines, missing_branches)
            if not graphs:
                return messages
            trace = """import json, os, pytest, sys
sys.path.insert(0, os.environ["ANALYZER_DIR"])
from dynamic_analyzer import DynamicAnalyzer
with DynamicAnalyzer(".") as analyzer:
    status = pytest.main(["-qq", sys.argv[1]])
with open(".repo_graph_trace.json", "w") as f:
    json.dump(analyzer.as_dict(), f)
sys.exit(int(status))
"""
            run = env.execute({"command": "python -c " + shlex.quote(trace) + " " + target}, timeout=90)
            if run["returncode"] == 0:
                query = dict(target=self.symbol(segment), file=source, view="execution_coverage")
                result = env.execute({"repo_graph": json.dumps(query)})
                if result["returncode"] == 0:
                    messages.append(result["image_message"])
            return messages

    classes = {node.lineno: node.name for node in ast.walk(ast.parse(row["code_src"]))
               if isinstance(node, ast.ClassDef)}
    initial = measure("def test_baseline():\n    pass\n")
    segments = sorted(cu.get_missing_coverage(initial), key=lambda s: s.missing_count(), reverse=True)
    prompter = Prompter(args)
    chatter = cu.llm.Chatter(model)
    chatter.set_extra_request_pars({"timeout": 90})
    for function in prompter.get_functions():
        chatter.add_function(function)

    async def work():
        """串行处理各段，避免在同一容器并发写入目标文件。"""
        for segment in segments[:limit]:
            print(segment.identify(), flush=True)
            await cu.improve_coverage(args, chatter, prompter, segment)

    # 依赖是否存在由容器内 pytest 判定，避免检查宿主机的 Python 包。
    with (out / "coverup.log").open("w") as log, patch.object(cu, "log_file", log), \
            patch.object(cu, "state", cu.State(initial), create=True), \
            patch.object(cu, "missing_imports", return_value=[]), \
            patch.object(cu, "measure_test_coverage", check_candidate):
        chatter.set_log_json(lambda seg, obj: cu.log_write(args, seg, json.dumps(obj)))
        chatter.set_log_msg(lambda seg, msg: cu.log_write(args, seg, msg))
        asyncio.run(work())
    return merge_tests(sorted(parts.glob("test_*.py")))
