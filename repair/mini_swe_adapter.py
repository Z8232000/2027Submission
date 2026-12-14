"""把 repo_graph 工具接到 mini-SWE-agent 的 Docker 和模型接口。"""

import json
import shlex
import subprocess
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from minisweagent.environments.docker import DockerEnvironment
from minisweagent.models.litellm_model import LitellmModel
from minisweagent.models.utils.actions_toolcall import parse_toolcall_actions

from .graph_retriever import DYNAMIC_VIEWS, VIEWS
from .plugin_interface import GraphPlugin, GraphQuery


# 设置：动态轨迹路径相对任务仓库根目录，分析器以只读文件挂载。
TRACE_FILE = ".repo_graph_trace.json"
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
MAX_GRAPH_NODES = 40

GRAPH_TOOL = {
    "type": "function",
    "function": {
        "name": "repo_graph",
        "description": (
            "Look up a repository diagram. For repository_overview, use target '.' or a repository-relative directory. "
            "For static_calls, a class target starts from its methods. "
            "For other views, select a module/file, class, function, or runtime event ID "
            "as appropriate for the view. For dynamic_calls, object_state, and execution_coverage, "
            "first run the relevant workload with DynamicAnalyzer from "
            f"dynamic_analyzer.py in $ANALYZER_DIR and save analyzer.as_dict() to {TRACE_FILE} in the repository root."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": ["string", "integer"]},
                "view": {"type": "string", "enum": list(VIEWS)},
                "file": {"type": "string", "description": "Repository-relative file to disambiguate a symbol."},
                "direction": {"type": "string", "enum": ["incoming", "outgoing", "both"]},
                "depth": {"type": "integer", "minimum": 0, "maximum": 3},
                "max_nodes": {"type": "integer", "minimum": 1, "maximum": MAX_GRAPH_NODES},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
}

# 只读取容器工作树里的 Python 源码。宿主机接收文本做 AST 分析和渲染。
READ_SNAPSHOT = """
import json
import os
import subprocess
import sys
import tokenize
from pathlib import Path

root = Path.cwd()
names = subprocess.check_output(
    ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.py"]
)
sources = {}
remaining = int(sys.argv[2])
for name in dict.fromkeys(names.split(b"\\0")):
    if not name:
        continue
    file = os.fsdecode(name)
    path = root / file
    if path.resolve() != path or root not in path.parents or not path.is_file():
        continue
    remaining -= path.stat().st_size
    if remaining < 0:
        sys.exit("Repository graph snapshot exceeds its byte limit.")
    try:
        with tokenize.open(path) as source:
            sources[file] = source.read()
    except (SyntaxError, UnicodeError, OSError):
        continue

trace = None
if sys.argv[1] == "dynamic":
    path = root / sys.argv[3]
    if path.resolve() != path or not path.is_file():
        sys.exit(f"Run the workload and save DynamicAnalyzer.as_dict() to {sys.argv[3]} first.")
    if path.stat().st_size > remaining:
        sys.exit("Repository sources and trace exceed their byte limit.")
    trace = json.loads(path.read_text(encoding="utf-8"))
print(json.dumps({"sources": sources, "trace": trace}))
"""


class GraphModel(LitellmModel):
    """保留 bash 工具，额外注册结构化查询工具。"""

    def _tools(self) -> list[dict]:
        """向模型声明可用工具。"""
        return [*super()._tools(), GRAPH_TOOL]

    def get_template_vars(self, **kwargs) -> dict:
        """让任务模板知道查图工具可用。"""
        return {**super().get_template_vars(**kwargs), "repo_graph_enabled": True}

    def _parse_actions(self, response) -> list[dict]:
        """保留工具调用 ID，将查图参数交给环境适配层。"""
        choice = response.choices[0]
        calls = choice.message.tool_calls or []
        if not any(call.function.name == "repo_graph" for call in calls):
            return super()._parse_actions(response)
        actions = []
        for call in calls:
            if call.function.name == "repo_graph":
                actions.append({"repo_graph": call.function.arguments, "tool_call_id": call.id})
            else:
                actions.extend(parse_toolcall_actions(
                    [call],
                    format_error_template=self.config.format_error_template,
                    template_kwargs={"finish_reason": choice.finish_reason},
                ))
        return actions

    def format_observation_messages(self, message: dict, outputs: list[dict], template_vars: dict | None = None) -> list[dict]:
        """先返回所有工具的文本结果，再把图片作为独立消息附上。"""
        messages = super().format_observation_messages(message, outputs, template_vars)
        return [*messages, *(output["image_message"] for output in outputs if "image_message" in output)]


class GraphDockerEnvironment(DockerEnvironment):
    """从当前任务容器读取源码，在宿主机查询并画图。"""

    def __init__(
        self, *, graph_output_dir: str | Path | None = None, max_snapshot_bytes: int = MAX_SNAPSHOT_BYTES, **kwargs
    ) -> None:
        """只读挂载动态采集模块，供任务容器运行已有测试时使用。"""
        self.graph_output_dir = graph_output_dir
        self.max_snapshot_bytes = max_snapshot_bytes
        analyzer = Path(__file__).with_name("dynamic_analyzer.py").resolve()
        run_args = kwargs.pop("run_args", ["--rm"])
        # Docker 挂载时将容器内的相对目录转换为完整路径。
        directory = PurePosixPath("/") / "opt"
        mount = f"type=bind,src={analyzer},dst={directory / analyzer.name},readonly"
        run_args = [*run_args, "-e", f"ANALYZER_DIR={directory}"]
        super().__init__(run_args=[*run_args, "--mount", mount], **kwargs)

    def execute(self, action: dict, cwd: str = "", *, timeout: int | None = None) -> dict:
        """bash 照常执行，repo_graph 走共用查询接口。"""
        if "repo_graph" not in action:
            return super().execute(action, cwd, timeout=timeout)

        try:
            request = GraphQuery(**json.loads(action["repo_graph"]))
            if not 0 <= request.depth <= 3 or not 1 <= request.max_nodes <= MAX_GRAPH_NODES:
                raise ValueError("Use depth 0–3 and max_nodes 1–40.")
            mode = "dynamic" if request.view in DYNAMIC_VIEWS else "static"
            command = shlex.join(["python", "-c", READ_SNAPSHOT, mode, str(self.max_snapshot_bytes), TRACE_FILE])
            snapshot = super().execute({"command": command}, self.config.cwd, timeout=timeout)
            if snapshot["returncode"] != 0:
                return snapshot
            payload = json.loads(snapshot["output"])
            with TemporaryDirectory() as root:
                # 只分析容器交回的文本，这个空目录用于解释仓库相对路径。
                repository = Path(root) / Path(self.config.cwd).name
                repository.mkdir()
                plugin = GraphPlugin(
                    repository,
                    visible_sources=payload["sources"],
                    trace=payload["trace"],
                    output_dir=self.graph_output_dir,
                )
                result = plugin.query(request)
        except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as error:
            return {"output": f"repo_graph: {error}", "returncode": 1, "exception_info": ""}

        return {
            "output": (
                f"Attached {result.graph.view} PNG with {len(result.graph.nodes)} nodes "
                f"and {len(result.graph.edges)} edges."
            ),
            "returncode": 0,
            "exception_info": "",
            "image_message": result.image_message(),
            "extra": {"graph_image_path": str(result.image_path)} if result.image_path is not None else {},
        }
