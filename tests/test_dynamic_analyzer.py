"""运行 python -m tests.test_dynamic_analyzer 验证动态采集。"""

import json
import sys
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

from repair.dynamic_analyzer import DynamicAnalyzer


def test_dynamic_analyzer() -> None:
    """用小商店测试检查调用链、实参、状态变化和覆盖行。"""
    repo = Path(__file__).resolve().parents[1] / "repair" / "examples" / "shop_demo"
    analyzer = DynamicAnalyzer(repo)
    sys.path.insert(0, str(repo))
    try:
        with analyzer:
            run_path(str(repo / "tests/test_checkout.py"), run_name="tests.test_checkout")["test_checkout"]()
    finally:
        sys.path.pop(0)

    reservations = [call for call in analyzer.calls if call.symbol == "shop.inventory.Inventory.reserve"]
    assert [call.return_value for call in reservations] == [True, False]
    assert reservations[0].arguments["sku"] == "book"
    assert reservations[0].arguments["quantity"] == 2
    assert reservations[0].state_before["fields"]["stock"] == {"book": 3}
    assert reservations[0].state_after["fields"]["stock"] == {"book": 1}
    parent = analyzer.calls[reservations[0].parent_id - 1]
    assert parent.symbol == "shop.checkout.CheckoutService.checkout"
    assert reservations[0].caller_line == 9
    assert analyzer.line_hits["shop/inventory.py"][6] == 2
    assert analyzer.line_hits["shop/inventory.py"][7] == 1
    assert json.loads(json.dumps(analyzer.as_dict()))["calls"]


def test_return_and_exception() -> None:
    """区分正常返回 None、yield、捕获过的异常和实际抛出的异常。"""
    source = """\
def values():
    try:
        raise ValueError("handled")
    except ValueError:
        yield None
    return 7

def fail():
    try:
        raise ValueError("missing")
    finally:
        pass

class Example:
    @classmethod
    def build(cls):
        return cls()

def run():
    Example.build()
    generator = values()
    next(generator)
    try:
        next(generator)
    except StopIteration:
        pass
    try:
        fail()
    except ValueError:
        return
"""
    with TemporaryDirectory() as directory:
        script = Path(directory) / "sample.py"
        script.write_text(source, encoding="utf-8")
        analyzer = DynamicAnalyzer(directory)
        old_trace = sys.gettrace()
        with analyzer:
            run_path(str(script), run_name="sample")["run"]()
        assert sys.gettrace() is old_trace

    calls = {call.symbol: call for call in analyzer.calls}
    assert len([call for call in analyzer.calls if call.symbol == "sample.values"]) == 1
    assert calls["sample.values"].yields == [None]
    assert calls["sample.values"].return_value == 7
    assert calls["sample.fail"].status == "raised"
    assert calls["sample.fail"].exception["type"] == "ValueError"
    assert calls["sample.run"].status == "returned"
    assert calls["sample.run"].return_value is None
    build = next(call for call in calls.values() if call.symbol.endswith(".build"))
    assert build.arguments["cls"] == {"class": "sample.Example"}


if __name__ == "__main__":
    test_dynamic_analyzer()
    test_return_and_exception()
    print("Dynamic call tracing, state snapshots, and line coverage passed.")
