"""运行 python -m tests.test_unified_repository 检查静动态关联。"""

import json
import sys
from pathlib import Path
from runpy import run_path

from repair.dynamic_analyzer import DynamicAnalyzer
from repair.static_analyzer import analyze_repository
from repair.unified_repository import build_representation


def test_unified_repository() -> None:
    """实际运行小商店测试，检查调用归属、源码位置和覆盖。"""
    repo = Path(__file__).resolve().parents[1] / "repair" / "examples" / "shop_demo"
    sys.path.insert(0, str(repo))
    try:
        with DynamicAnalyzer(repo) as analyzer:
            run_path(str(repo / "tests/test_checkout.py"), run_name="test_checkout")["test_checkout"]()
    finally:
        sys.path.pop(0)

    # 模拟容器里的轨迹经 JSON 保存后再由宿主机加载。
    trace = json.loads(json.dumps(analyzer.as_dict()))
    static = analyze_repository(repo)
    unified = build_representation(static, trace)
    reserve_id = "shop.inventory.Inventory.reserve"
    checkout_id = "shop.checkout.CheckoutService.checkout"
    test_id = "tests.test_checkout.test_checkout"

    reservations = [unified.calls[call_id] for call_id in unified.calls_by_symbol[reserve_id]]
    assert [call.event.return_value for call in reservations] == [True, False]
    assert all(call.caller_symbol_id == checkout_id for call in reservations)
    assert all(call.matched_by == "qualified_name" for call in reservations)
    assert unified.static.symbols[reserve_id].location.file == "shop/inventory.py"
    assert unified.coverage["shop/inventory.py"].module_id == "shop.inventory"
    assert unified.coverage["shop/inventory.py"].line_hits[6] == 2

    test_call = unified.calls[unified.calls_by_symbol[test_id][0]]
    assert test_call.matched_by == "file_line"
    assert test_call.caller_symbol_id is None
    assert len(unified.calls) == len(trace["calls"])
    assert json.loads(json.dumps(unified.as_dict()))["calls_by_symbol"][reserve_id]

    # 静态快照缺文件时，轨迹和覆盖仍可查看，关联字段留空。
    visible = analyze_repository(repo, visible_files=["shop/checkout.py", "shop/inventory.py"])
    partial = build_representation(visible, trace)
    assert partial.calls[test_call.event.id].symbol_id is None
    assert partial.coverage["tests/test_checkout.py"].module_id is None
    checkout_call = partial.calls[partial.calls_by_symbol[checkout_id][0]]
    assert checkout_call.event.parent_id == test_call.event.id
    assert checkout_call.caller_symbol_id is None


if __name__ == "__main__":
    test_unified_repository()
    print("Static symbols, dynamic calls, and coverage linked successfully.")
