"""运行 python -m tests.test_visual_renderer 验证三种图。"""

import sys
from pathlib import Path
from runpy import run_path

from repair.dynamic_analyzer import DynamicAnalyzer
from repair.graph_retriever import GraphRetriever
from repair.image_interface import query_image
from repair.plugin_interface import GraphPlugin, GraphQuery
from repair.static_analyzer import analyze_repository
from repair.unified_repository import build_representation
from repair.visual_renderer import _class_dot, _relation_dot, _sequence_dot, _state_dot, render_graph


PNG = b"\x89PNG\r\n\x1a\n"


def test_visual_renderer() -> None:
    """用小商店例子验证关系图、时序顺序和旧轨迹兼容性。"""
    repo = Path(__file__).resolve().parents[1] / "repair" / "examples" / "shop_demo"
    checkout = "shop/checkout.py"
    assert query_image(repo, file=checkout, view="module_imports").startswith(PNG)
    assert query_image(repo, file=checkout, symbol="CheckoutService.checkout").startswith(PNG)
    retriever = GraphRetriever(analyze_repository(repo))
    assert "L# = import statement line" in _relation_dot(retriever.query(checkout, view="module_imports"))
    assert "L# = import statement line" not in _relation_dot(retriever.query("CheckoutService.checkout"))
    calls = retriever.query("CheckoutService.checkout", depth=2, direction="outgoing")
    assert any(edge.target == "builtins.dict.get" and edge.location.line == 6 for edge in calls.edges)
    dot = _relation_dot(calls)
    assert "dict.get\\nPython built-in" in dot and "Unresolved" not in dot

    sys.path.insert(0, str(repo))
    try:
        with DynamicAnalyzer(repo) as analyzer:
            run_path(str(repo / "tests/test_checkout.py"), run_name="tests.test_checkout")["test_checkout"]()
    finally:
        sys.path.pop(0)
    static = analyze_repository(repo)
    trace = analyzer.as_dict()
    target = "tests.test_checkout.test_checkout"
    graph = GraphRetriever(build_representation(static, trace)).query(target, view="dynamic_calls", depth=3)
    dot = _sequence_dot(graph)
    assert "Top to bottom = execution order" in dot and "# = call ID" in dot
    assert dot.index("#5 return true") < dot.index("#7 reserve(") < dot.index("#7 return false")
    assert render_graph(graph).startswith(PNG)

    for call in trace["calls"]:
        call.pop("start_order")
        call.pop("end_order")
    old = GraphRetriever(build_representation(static, trace)).query(target, view="dynamic_calls", depth=3)
    assert "| return true" in _sequence_dot(old)
    assert render_graph(old).startswith(PNG)


def test_class_state_and_coverage() -> None:
    """用显式的类关系和真实库存变化验证另外三种图。"""
    repo = Path(__file__).resolve().parents[1] / "repair" / "examples" / "shop_demo"
    class_sources = {
        "inventory.py": """\
from typing import Protocol

class Store(Protocol):
    def reserve(self) -> None: ...

class Inventory(Store):
    def reserve(self) -> None: ...
""",
        "checkout.py": """\
from inventory import Inventory

class Base:
    pass

class Audit:
    pass

class Checkout(Base):
    def __init__(self, audit: Audit):
        self.inventory = Inventory()
        self.audit = audit
""",
    }
    classes = GraphPlugin(repo, visible_sources=class_sources).query(GraphQuery(
        "Checkout", view="class_diagram", direction="outgoing", depth=2
    ))
    assert {(edge.source, edge.target, edge.kind) for edge in classes.graph.edges} == {
        ("checkout.Checkout", "checkout.Base", "inherits"),
        ("checkout.Checkout", "inventory.Inventory", "composition"),
        ("checkout.Checkout", "checkout.Audit", "association"),
        ("inventory.Inventory", "inventory.Store", "implements"),
    }
    assert classes.png.startswith(PNG)
    assert "Filled diamond at owner = inferred composition" in _class_dot(classes.graph)
    isolated = GraphPlugin(repo, visible_sources=class_sources).query(GraphQuery("Base", view="class_diagram", depth=0))
    assert "Blue box = selected class" in _class_dot(isolated.graph)
    assert "Filled diamond" not in _class_dot(isolated.graph)

    sys.path.insert(0, str(repo))
    try:
        from shop.checkout import CheckoutService

        with DynamicAnalyzer(repo) as analyzer:
            assert CheckoutService().checkout("book", 2) is True
    finally:
        sys.path.pop(0)
    trace = analyzer.as_dict()
    plugin = GraphPlugin(repo, trace=trace)
    target = "shop.inventory.Inventory.reserve"
    state = plugin.query(GraphQuery(target, view="object_state", depth=0))
    dot = _state_dot(state.graph)
    assert "Before / After = object snapshots" in dot
    assert "stock.book = 3" in dot and "stock.book = 1" in dot
    assert state.png.startswith(PNG)

    coverage_query = GraphQuery(target, view="execution_coverage")
    coverage = plugin.query(coverage_query)
    paths = {(edge.source, edge.target): edge.kind for edge in coverage.graph.edges}
    assert paths["6", "7"] == "uncovered_path"
    assert paths["6", "8"] == "covered_path"
    assert coverage.graph.nodes["7"].hits == 0
    assert coverage.png.startswith(PNG)
    assert query_image(
        repo, file="shop/inventory.py", symbol="Inventory.reserve", view="execution_coverage", trace=trace
    ).startswith(PNG)

    trace.pop("line_arcs")
    old = GraphPlugin(repo, trace=trace).query(coverage_query)
    assert not old.graph.has_line_arcs and not old.graph.edges


if __name__ == "__main__":
    test_visual_renderer()
    test_class_state_and_coverage()
    print("All six software diagram views passed.")
