"""运行 python -m tests.test_plugin_interface 验证两种请求适配。"""

from base64 import b64decode
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from repair.agentless_adapter import graph_chat_config
from repair.mini_swe_adapter import GraphModel
from repair.plugin_interface import GraphPlugin, GraphQuery


def test_plugin_interface() -> None:
    """同一查询同时产出子图、PNG 和两种框架可用的消息。"""
    repo = Path(__file__).resolve().parents[1] / "repair" / "examples" / "shop_demo"
    plugin = GraphPlugin(repo)
    query = GraphQuery("CheckoutService.checkout", direction="outgoing")

    def create_config(message, **options):
        """复现 Agentless 配置构造器接收消息列表的接口。"""
        return {"messages": message, **options}

    config, result = graph_chat_config(create_config, plugin, query, "Look at checkout.", max_tokens=200)
    assert config["messages"][0]["content"] == "Look at checkout."
    assert config["max_tokens"] == 200
    assert any(edge.target == "shop.inventory.Inventory.reserve" for edge in result.graph.edges)
    image = config["messages"][1]["content"][1]["image_url"]["url"]
    assert b64decode(image.split(",", 1)[1]) == result.png

    model = GraphModel(model_name="openai/gpt-6.2-sol")
    assert [tool["function"]["name"] for tool in model._tools()] == ["bash", "repo_graph"]
    assert set(model._tools()[1]["function"]["parameters"]["properties"]["view"]["enum"]) == {
        "repository_overview",
        "module_imports", "static_calls", "class_diagram", "dynamic_calls", "object_state", "execution_coverage",
    }
    tools = [
        SimpleNamespace(id="graph-1", function=SimpleNamespace(name="repo_graph", arguments='{"target":"checkout"}')),
        SimpleNamespace(id="bash-1", function=SimpleNamespace(name="bash", arguments='{"command":"pwd"}')),
    ]
    response = SimpleNamespace(choices=[SimpleNamespace(finish_reason="tool_calls", message=SimpleNamespace(tool_calls=tools))])
    actions = model._parse_actions(response)
    assert [action["tool_call_id"] for action in actions] == ["graph-1", "bash-1"]
    assert actions[1]["command"] == "pwd"
    messages = model.format_observation_messages({"extra": {"actions": actions}}, [
        {"output": "Attached PNG.", "returncode": 0, "exception_info": "", "image_message": result.image_message()},
        {"output": "/testbed", "returncode": 0, "exception_info": ""},
    ])
    assert [message["role"] for message in messages] == ["tool", "tool", "user"]
    assert messages[2] == config["messages"][1]


def test_saved_images() -> None:
    """同一查询重复执行时，分别保存两份与返回内容一致的 PNG。"""
    repo = Path(__file__).resolve().parents[1] / "repair" / "examples" / "shop_demo"
    with TemporaryDirectory() as directory:
        plugin = GraphPlugin(repo, output_dir=Path(directory) / "graphs")
        query = GraphQuery("CheckoutService.checkout", direction="outgoing")
        first = plugin.query(query)
        second = plugin.query(query)
        assert first.image_path != second.image_path
        assert first.image_path.read_bytes() == first.png
        assert second.image_path.read_bytes() == second.png


if __name__ == "__main__":
    test_plugin_interface()
    test_saved_images()
    print("Unified queries, message adapters, and PNG storage passed.")
