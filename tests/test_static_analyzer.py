"""Run with python -m tests.test_static_analyzer."""

from pathlib import Path
from tempfile import TemporaryDirectory

from repair.image_interface import query_image
from repair.static_analyzer import Defines, analyze_file, analyze_repository


SOURCES = {
    "src/shop/__init__.py": "",
    "src/shop/checkout.py": """\
from .inventory import Inventory as Stock, format_sku as normalize
from . import inventory

def audit():
    pass

class CheckoutService:
    def checkout(self, sku, handler, quantity):
        def nested():
            normalize(sku)
        audit()
        self.log()
        normalize(sku)
        inventory.format_sku(sku)
        handler.run()
        return self.inventory.reserve(sku, quantity)

    def __init__(self):
        self.inventory = Stock()

    def log(self):
        pass

def shadow_import(normalize):
    return normalize("sku")

class UncertainService:
    def __init__(self, inventory):
        self.inventory = Stock()
        self.inventory = inventory

    def reserve(self):
        return self.inventory.reserve("sku", 1)
""",
    "src/shop/inventory.py": """\
class Inventory:
    def reserve(self, sku, quantity):
        return sku, quantity

def format_sku(sku):
    return sku.strip()
""",
    "tests/test_checkout.py": """\
from shop.checkout import CheckoutService

def test_checkout(service, handler):
    return CheckoutService.checkout(service, "test", handler, 2)
""",
    "broken.py": "def incomplete(",
}


def test_static_analyzer() -> None:
    with TemporaryDirectory() as directory:
        repo = Path(directory)
        for file, source in SOURCES.items():
            path = repo / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")

        result = analyze_repository(repo)
        assert set(result.files) == set(SOURCES) - {"broken.py"}
        assert set(result.errors) == {"broken.py"}
        checkout_file = "src/shop/checkout.py"
        analysis = analyze_file(repo, checkout_file)
        assert analysis == result.files[checkout_file]
        assert [(d.source, d.target, d.binding, d.imported_name) for d in analysis.module_dependencies] == [
            ("shop.checkout", "shop.inventory", "Stock", "shop.inventory.Inventory"),
            ("shop.checkout", "shop.inventory", "normalize", "shop.inventory.format_sku"),
            ("shop.checkout", "shop.inventory", "inventory", "shop.inventory"),
        ]

        caller = "shop.checkout.CheckoutService.checkout"
        callee = "shop.inventory.Inventory.reserve"
        assert Defines("shop.inventory", "shop.inventory.Inventory") in result.defines
        assert Defines("shop.inventory.Inventory", callee) in result.defines
        assert result.symbols[callee].location.file == "src/shop/inventory.py"
        calls = {edge.expression: edge for edge in analysis.function_calls if edge.caller == caller}
        assert {expression: edge.callee for expression, edge in calls.items()} == {
            "audit": "shop.checkout.audit",
            "self.log": "shop.checkout.CheckoutService.log",
            "normalize": "shop.inventory.format_sku",
            "inventory.format_sku": "shop.inventory.format_sku",
            "handler.run": None,
            "self.inventory.reserve": callee,
        }
        assert calls["self.inventory.reserve"].location.file == checkout_file
        assert calls["self.inventory.reserve"].location.line == 16
        assert next(edge for edge in analysis.function_calls if edge.caller == "shop.checkout.shadow_import").callee is None
        assert next(
            edge for edge in analysis.function_calls if edge.caller == "shop.checkout.UncertainService.reserve"
        ).callee is None
        assert any(edge.caller == "tests.test_checkout.test_checkout" and edge.callee == caller for edge in result.function_calls)
        assert query_image(repo, file=checkout_file, symbol="CheckoutService.checkout").startswith(b"\x89PNG\r\n\x1a\n")

        visible = analyze_repository(repo, visible_files=[checkout_file])
        assert callee not in visible.symbols
        assert all(edge.callee != callee for edge in visible.function_calls)

        prefix = SOURCES[checkout_file].split("    def __init__", 1)[0]
        supplied = analyze_repository(repo, visible_sources={
            checkout_file: prefix,
            "src/shop/inventory.py": SOURCES["src/shop/inventory.py"],
        })
        assert "shop.checkout.CheckoutService.__init__" not in supplied.symbols
        site = next(edge for edge in supplied.function_calls if edge.expression == "self.inventory.reserve")
        assert site.callee is None


def test_builtins() -> None:
    """验证内置函数、内置类型方法及同名遮蔽。"""
    source = """\
def total(values):
    return sum(values) + len(values)

def shadowed(len):
    return len([])

class Example:
    def __init__(self):
        self.items = []
        self.words = set()

    def update(self, word):
        self.items.append(word)
        self.words.add(word)
        self.words.unknown()
        return ' book '.strip()
"""
    with TemporaryDirectory() as directory:
        analysis = analyze_repository(directory, visible_sources={"example.py": source})
    assert [(call.expression, call.callee) for call in analysis.function_calls] == [
        ("sum", "builtins.sum"),
        ("len", "builtins.len"),
        ("len", None),
        ("set", "builtins.set"),
        ("self.items.append", "builtins.list.append"),
        ("self.words.add", "builtins.set.add"),
        ("self.words.unknown", None),
        ("' book '.strip", "builtins.str.strip"),
    ]
    assert not analysis.class_relationships


def test_local_method_alias() -> None:
    source = """\
class Model:
    def fit(self, sparse):
        fit = self.sparse_fit if sparse else self.dense_fit
        return fit()

    def rebound(self, other):
        fit = self.sparse_fit
        fit = other
        return fit()

    def sparse_fit(self):
        pass

    def dense_fit(self):
        pass
"""
    with TemporaryDirectory() as directory:
        result = analyze_repository(directory, visible_sources={"example.py": source})
    assert [(call.caller, call.callee) for call in result.function_calls] == [
        ("example.Model.fit", "example.Model.sparse_fit"),
        ("example.Model.fit", "example.Model.dense_fit"),
        ("example.Model.rebound", None),
    ]


if __name__ == "__main__":
    test_static_analyzer()
    test_builtins()
    test_local_method_alias()
    print("Two-pass snapshot indexing, cross-file calls, and PNG rendering passed.")
