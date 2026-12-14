"""把 OpenHands CodeActAgent 的命令和图查询交给任务容器。"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "vendor/codeact"))
from agenthub.codeact_agent import CodeActAgent
from openhands.controller.state.state import State
from openhands.core.config import AgentConfig, LLMConfig
from openhands.events.action import AgentFinishAction, CmdRunAction, MessageAction
from openhands.events.event import EventSource
from openhands.events.observation import CmdOutputObservation
from openhands.events.stream import EventStream
from openhands.llm.llm import LLM
from openhands.storage.local import LocalFileStore

from repair.mini_swe_adapter import GRAPH_TOOL


def generate(env, row, out, model, graphs):
    """保留 CodeAct 的提示、历史和动作解析，在隔离的 Bash 中执行操作。"""
    llm = LLM(LLMConfig(model=model, base_url=os.getenv("OPENAI_API_BASE"),
                        api_key=os.getenv("OPENAI_API_KEY"), timeout=90, drop_params=True,
                        max_output_tokens=4096, num_retries=2))
    agent = CodeActAgent(llm, AgentConfig())
    state = State(max_iterations=30)
    events = EventStream("testgen", LocalFileStore(str(out)))
    state.history.set_event_stream(events)

    def show_graph(request):
        """把 PNG 作为用户图片消息写进下一轮历史。"""
        result = env.execute({"repo_graph": request})
        urls = []
        if result["returncode"] == 0:
            urls.append(result["image_message"]["content"][1]["image_url"]["url"])
        events.add_event(MessageAction(result["output"], images_urls=urls), EventSource.USER)

    task = (f"Write and run a full pytest suite for {row['code_file']} in {row['test_file']}. "
            "Only modify the test file. Use <execute_bash> commands in fresh shells in the repository. "
            "No browser or IPython is available. Submit with <finish></finish>.")
    if graphs:
        if not llm.vision_is_active():
            raise ValueError(f"OpenHands disabled image input for {model}")
        task += ('\nTo query diagrams, issue a single command like repo_graph {"target":".","view":"repository_overview"}. '
                 'Use raw JSON without shell quotes. Tool schema: ' + json.dumps(GRAPH_TOOL["function"]))
    events.add_event(MessageAction(task), EventSource.USER)
    if graphs:
        show_graph('{"target":".","view":"repository_overview"}')
    for state.iteration in range(state.max_iterations):
        action = agent.step(state)
        events.add_event(action, EventSource.AGENT)
        if isinstance(action, AgentFinishAction):
            (out / "metrics.json").write_text(json.dumps(llm.metrics.get(), indent=2))
            return
        if not isinstance(action, CmdRunAction):
            events.add_event(MessageAction("Use execute_bash or finish."), EventSource.USER)
            continue
        if graphs and action.command.startswith("repo_graph "):
            show_graph(action.command.removeprefix("repo_graph "))
            continue
        result = env.execute({"command": action.command})
        observation = CmdOutputObservation(result["output"], action.id, action.command, result["returncode"])
        events.add_event(observation, EventSource.AGENT)
    raise RuntimeError("OpenHands step limit reached")
