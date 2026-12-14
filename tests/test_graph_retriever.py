"""运行 python -m tests.test_graph_retriever 验证局部子图查询。"""

import json
import sys
from pathlib import Path
from runpy import run_path

from repair.dynamic_analyzer import DynamicAnalyzer
from repair.graph_retriever import GraphRetriever
from repair.static_analyzer import analyze_repository
from repair.unified_repository import build_representation


def test_graph_retriever() -> None:
    """用小商店仓库验证方向、跳数、内置方法和独立的运行事件。"""
    repo = Path(__file__).resolve().parents[1] / "repair" / "examples" / "shop_demo"
    static = analyze_repository(repo)
    retriever = GraphRetriever(static)
    reserve = "shop.inventory.Inventory.reserve"
    checkout = "shop.checkout.CheckoutService.checkout"
    assert [symbol.id for symbol in retriever.find_symbols("Inventory", file="shop/inventory.py")] == [
        "shop.inventory.Inventory",
    ]

    modules = retriever.query("shop/inventory.py", view="module_imports", direction="incoming", depth=2)
    assert modules.roots == ["shop.inventory"]
    assert [(edge.source, edge.target) for edge in modules.edges] == [
        ("shop.checkout", "shop.inventory"),
        ("tests.test_checkout", "shop.checkout"),
    ]
    limited = retriever.query("shop.inventory", view="module_imports", direction="incoming", max_nodes=1)
    assert list(limited.nodes) == ["shop.inventory"]
    assert limited.edges == []
    assert limited.omitted_nodes == 1

    callers = retriever.query("Inventory.reserve", direction="incoming")
    assert [(edge.source, edge.target, edge.location.line) for edge in callers.edges] == [(checkout, reserve, 9)]
    outgoing = retriever.query(reserve, direction="outgoing")
    edge, = outgoing.edges
    assert (edge.target, edge.location.file, edge.location.line) == ("builtins.dict.get", "shop/inventory.py", 6)
    builtin = outgoing.nodes[edge.target]
    assert (builtin.kind, builtin.label, builtin.location) == ("builtin_method", "dict.get", None)
    class_calls = retriever.query("Inventory", direction="outgoing")
    assert class_calls.roots == ["shop.inventory.Inventory.__init__", reserve]
    assert edge in class_calls.edges

    sys.path.insert(0, str(repo))
    try:
        with DynamicAnalyzer(repo) as analyzer:
            run_path(str(repo / "tests/test_checkout.py"), run_name="tests.test_checkout")["test_checkout"]()
    finally:
        sys.path.pop(0)

    retriever = GraphRetriever(build_representation(static, analyzer.as_dict()))
    events = retriever.query(reserve, view="dynamic_calls", direction="incoming")
    assert len(events.roots) == 2
    assert [events.nodes[root].call.event.return_value for root in events.roots] == [True, False]
    assert all(events.nodes[edge.source].symbol_id == checkout for edge in events.edges)
    assert len({edge.source for edge in events.edges}) == 2
    event_id = events.nodes[events.roots[1]].call.event.id
    single = retriever.query(event_id, view="dynamic_calls", depth=0)
    assert single.roots == [events.roots[1]]
    assert single.edges == []
    assert json.loads(json.dumps(events.as_dict()))["roots"] == events.roots


if __name__ == "__main__":
    test_graph_retriever()
    print("Module dependencies, static calls, and dynamic subgraphs passed.")
