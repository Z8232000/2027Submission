"""解析当前可见的 Python 源码，生成符号索引、导入边和调用边。

先登记定义和导入，再用完整索引解析调用。整个过程只读源码。
"""

import ast
import builtins
import dis
import os
import tokenize
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from importlib.util import resolve_name
from pathlib import Path
from types import CodeType
from typing import Literal


# 默认先按 src 布局推导模块名，再按仓库根目录推导。
# 测试目录照常扫描，版本库、虚拟环境和依赖缓存跳过。
SOURCE_ROOTS = ("src", ".")
SKIP_DIRECTORIES = {".git", ".venv", ".tox", ".nox", "__pycache__", "venv", "node_modules"}

# 普通函数和 async 函数都建索引。类也开新作用域，用来登记方法归属。
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINITIONS = (*FUNCTIONS, ast.ClassDef)

# 容器和字符串的字面量语法直接给出内置类型。
LITERAL_TYPES = {
    ast.Dict: dict, ast.DictComp: dict,
    ast.List: list, ast.ListComp: list,
    ast.Set: set, ast.SetComp: set,
    ast.Tuple: tuple, ast.JoinedStr: str,
}


@dataclass(frozen=True)
class Location:
    """源码位置。文件名相对仓库根目录，行号和列号从 1 开始。"""

    file: str
    line: int
    column: int


@dataclass(frozen=True)
class Symbol:
    """一个有定义位置的模块、类、函数或方法。

    id 是仓库内用于连边的全限定名，例如 shop.inventory.Inventory.reserve。
    name 对函数或类省略模块前缀，方便在单个文件里查找。
    """

    id: str
    name: str
    kind: Literal["module", "class", "function", "method"]
    location: Location
    end_line: int | None = None


@dataclass(frozen=True)
class Defines:
    """定义归属边。owner 和 symbol 都是符号 ID，例如类到它定义的方法。"""

    owner: str
    symbol: str


@dataclass(frozen=True)
class ImportDependency:
    """一条模块导入边及其绑定信息。

    source 和 target 是导入方、被导入方的模块名。namespace 说明导入发生在哪个
    作用域，binding 是当前作用域使用的名字，imported_name 是实际导入的全名。
    """

    source: str
    target: str
    namespace: str
    binding: str | None
    imported_name: str
    location: Location


@dataclass(frozen=True)
class FunctionCall:
    """一处函数或方法调用，保留原始被调表达式和调用位置。

    callee 是候选符号 ID 或内置可调用对象的全名。解析不了时为 None。
    """

    caller: str
    expression: str
    location: Location
    callee: str | None


@dataclass(frozen=True)
class ClassRelationship:
    """依据类定义、构造赋值或类型标注提取的一条关系。"""

    source: str
    target: str
    kind: Literal["inherits", "implements", "composition", "association"]
    location: Location
    attribute: str | None = None


@dataclass(frozen=True)
class FileAnalysis:
    """单个文件里的定义和关系。调用目标仍可指向同一快照中的其他文件。"""

    file: str
    module: str
    symbols: dict[str, Symbol]
    module_dependencies: list[ImportDependency]
    function_calls: list[FunctionCall]
    defines: list[Defines]
    class_relationships: list[ClassRelationship] = field(default_factory=list)
    executable_lines: list[int] = field(default_factory=list)
    branch_arcs: list[tuple[int, int]] = field(default_factory=list)


@dataclass(frozen=True)
class RepositoryAnalysis:
    """整个可见快照的分析结果。

    files 按文件查记录，symbols 按全限定名查定义。关系边可以直接交给查询模块。
    errors 保存无法读取、解析或出现模块重名的文件。
    """

    files: dict[str, FileAnalysis]
    symbols: dict[str, Symbol]
    module_dependencies: list[ImportDependency]
    function_calls: list[FunctionCall]
    defines: list[Defines]
    errors: dict[str, str]
    class_relationships: list[ClassRelationship] = field(default_factory=list)


@dataclass
class _Scope:
    """分析期间使用的作用域记录。

    owner 指向外一层作用域，nodes 留给第二遍找调用。local_names 记录参数和
    赋值名，避免把被遮蔽的名字连到外层；imports 保存别名可能对应的全名。
    """

    symbol: Symbol
    owner: str | None
    nodes: list[ast.AST]
    local_names: set[str]
    imports: dict[str, set[str]]
    definition: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def analyze_repository(
    repository: str | Path,
    *,
    visible_files: Iterable[str | Path] | None = None,
    visible_sources: Mapping[str | Path, str] | None = None,
) -> RepositoryAnalysis:
    """返回可见快照的符号和关系。

    默认扫描仓库内的 Python 文件。visible_files 限定可读取的文件，
    visible_sources 直接提供可见文本，适用于只展示了部分源码的任务。
    """
    root = Path(repository).resolve(strict=True)
    if visible_sources is not None and visible_files is not None:
        raise ValueError("Pass visible_files or visible_sources.")

    # 传入可见文本时直接解析文本，不从磁盘补齐被截掉的代码。
    sources = (
        {_python_path(root, file): text for file, text in visible_sources.items() if Path(file).suffix == ".py"}
        if visible_sources is not None
        else None
    )
    if sources is not None:
        paths = sorted(sources)
    elif visible_files is not None:
        paths = sorted({_python_path(root, file) for file in visible_files if Path(file).suffix == ".py"})
    else:
        paths = list(_python_files(root))

    # 先解析所有可见文件。一个文件有语法错误时，保留错误并继续分析其余文件。
    modules = {}
    errors = {}
    visible = set(paths)
    for file in paths:
        module, package = _module_name(root, file, visible)
        try:
            if sources is None:
                with tokenize.open(root / file) as source:
                    tree = ast.parse(source.read(), filename=file)
            else:
                tree = ast.parse(sources[file], filename=file)
        except (OSError, SyntaxError, UnicodeError) as error:
            errors[file] = str(error)
            continue
        if module in modules:
            errors[file] = f"Module {module!r} also defined by {modules[module][0]}."
            continue
        modules[module] = (file, package, tree)

    # 第一遍：登记模块、类、函数和导入别名。
    files = {}
    scopes = {}
    for module, (file, package, tree) in modules.items():
        lines = _executable_lines(tree, file)
        analysis = FileAnalysis(
            file, module, {}, [], [], [], executable_lines=lines, branch_arcs=_branch_arcs(tree, set(lines))
        )
        files[file] = analysis
        _index_file(analysis, package, tree, modules.keys(), scopes)

    # 第二遍：定义都齐了，再找每个调用点可能指向谁。
    receivers = _receiver_types(scopes)
    _resolve_calls(files, scopes, receivers)
    _index_class_relationships(files, scopes, receivers)
    # 保留按文件分组的结果，同时汇总成仓库级索引和关系边。
    return RepositoryAnalysis(
        files,
        {symbol_id: scope.symbol for symbol_id, scope in scopes.items()},
        [edge for analysis in files.values() for edge in analysis.module_dependencies],
        [edge for analysis in files.values() for edge in analysis.function_calls],
        [edge for analysis in files.values() for edge in analysis.defines],
        errors,
        [edge for analysis in files.values() for edge in analysis.class_relationships],
    )


def analyze_file(
    repository: str | Path,
    file: str | Path,
    *,
    visible_files: Iterable[str | Path] | None = None,
    visible_sources: Mapping[str | Path, str] | None = None,
) -> FileAnalysis:
    """从仓库分析结果取出指定文件，保留跨文件调用解析能力。"""
    root = Path(repository).resolve(strict=True)
    file = _python_path(root, file)
    result = analyze_repository(root, visible_files=visible_files, visible_sources=visible_sources)
    if file not in result.files:
        raise ValueError(result.errors.get(file, f"{file} is outside the indexed snapshot."))
    return result.files[file]


def _python_path(root: Path, file: str | Path) -> str:
    """把仓库内的 Python 路径转换成统一的相对路径。

    拒绝跨出仓库的路径和需要跟随符号链接的路径，保证读取范围与快照一致。
    """
    path = root / file
    resolved = path.resolve()
    if path != resolved or not resolved.is_relative_to(root) or resolved.suffix != ".py":
        raise ValueError(f"Select a regular Python file inside the repository: {file}")
    return resolved.relative_to(root).as_posix()


def _python_files(root: Path) -> Iterator[str]:
    """按固定顺序列出源码和测试文件，跳过指定目录和符号链接。"""
    for directory, subdirectories, filenames in os.walk(root):
        subdirectories[:] = sorted(name for name in subdirectories if name not in SKIP_DIRECTORIES)
        for filename in sorted(filenames):
            path = Path(directory) / filename
            if path.suffix == ".py" and not path.is_symlink():
                yield path.relative_to(root).as_posix()


def _module_name(root: Path, file: str, visible: set[str]) -> tuple[str, str]:
    """从文件路径推导模块名和所属包，后者用于解析相对导入。"""
    path = Path(file)
    source_root = next(Path(name) for name in SOURCE_ROOTS if path.is_relative_to(name))
    source_file = path.relative_to(source_root)
    is_package = source_file.name == "__init__.py"
    # shop/__init__.py 对应 shop，shop/checkout.py 对应 shop.checkout。
    parts = source_file.parts[:-1] if is_package else source_file.with_suffix("").parts
    if (source_root / "__init__.py").as_posix() in visible:
        parts = (source_root.name or root.name, *parts)
    module = ".".join(parts)
    return module, module if is_package else module.rpartition(".")[0]


def _scope_nodes(body: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """遍历当前作用域的 AST。遇到内层定义时，只返回定义节点，不进入它的主体。"""
    for node in body:
        yield node
        if not isinstance(node, (*DEFINITIONS, ast.Lambda)):
            yield from _scope_nodes(ast.iter_child_nodes(node))


def _location(file: str, node: ast.AST) -> Location:
    """把 AST 的 UTF-8 字节偏移转换成从 1 开始的列号。"""
    return Location(file, node.lineno, node.col_offset + 1)


def _index_file(
    analysis: FileAnalysis,
    package: str,
    tree: ast.Module,
    modules: Iterable[str],
    scopes: dict[str, _Scope],
) -> None:
    """为单个文件收集定义、导入和作用域，并加入仓库索引。"""
    module = analysis.module
    file = analysis.file

    def visit(
        symbol: Symbol,
        owner: str | None,
        node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> None:
        """登记当前作用域，再递归登记它定义的函数、类和方法。"""
        nodes = list(_scope_nodes(node.body))
        # 参数和赋值名字可能遮蔽外层同名函数或导入，查名字时优先检查它们。
        local_names = {item.id for item in nodes if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store)}
        if isinstance(node, FUNCTIONS):
            local_names.update(arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg))
        # 同名定义只记一条归属边，同时保留各处收集到的导入候选。
        imports = defaultdict(set)
        if symbol.id in scopes:
            imports = scopes[symbol.id].imports
        elif owner is not None:
            analysis.defines.append(Defines(owner, symbol.id))
        scopes[symbol.id] = _Scope(symbol, owner, nodes, local_names, imports, node)
        analysis.symbols[symbol.id] = symbol

        # 导入边连模块，导入绑定用于后续查名字。类和函数各自进入一个子作用域。
        for item in nodes:
            if isinstance(item, (ast.Import, ast.ImportFrom)):
                for target, binding, imported, bound_name in _imports(item, package, modules):
                    analysis.module_dependencies.append(
                        ImportDependency(module, target, symbol.id, binding, imported, _location(file, item))
                    )
                    if binding is not None:
                        imports[binding].add(bound_name)
            elif isinstance(item, DEFINITIONS):
                name = f"{symbol.id}.{item.name}"
                if isinstance(item, ast.ClassDef):
                    kind = "class"
                else:
                    kind = "method" if symbol.kind == "class" else "function"
                child = Symbol(name, name.removeprefix(f"{module}."), kind, _location(file, item), item.end_lineno)
                visit(child, symbol.id, item)

    visit(Symbol(module, module, "module", Location(file, 1, 1)), None, tree)
    analysis.module_dependencies.sort(key=lambda edge: (edge.location.line, edge.location.column))


def _imports(
    node: ast.Import | ast.ImportFrom, package: str, modules: Iterable[str]
) -> Iterator[tuple[str, str | None, str, str]]:
    """逐项给出依赖模块、本地绑定名、导入全名和绑定指向的全名。"""
    if isinstance(node, ast.Import):
        # import a.b 依赖 a.b，但作用域里绑定的是 a。带 as 时直接绑定到 a.b。
        for alias in node.names:
            head = alias.name.split(".", 1)[0]
            yield alias.name, alias.asname or head, alias.name, alias.name if alias.asname else head
        return

    # 例如在 shop.checkout 里，把 .inventory 展开成 shop.inventory。
    source = "." * node.level + (node.module or "")
    try:
        source = resolve_name(source, package)
    except ImportError:
        # 快照缺少足够的包信息时，保留源码里的相对模块名。
        pass
    for alias in node.names:
        separator = "" if source.endswith(".") else "."
        imported = f"{source}{separator}{alias.name}"
        # from shop import inventory 中，若 inventory 已索引为模块，就直接连到它。
        target = imported if imported in modules else source
        binding = None if alias.name == "*" else alias.asname or alias.name
        yield target, binding, imported, imported


def _lookup(
    scopes: dict[str, _Scope], scope: _Scope, expression: str, *,
    allow_external: bool = False, allow_builtin: bool = False,
) -> str | None:
    """从当前作用域向外找定义或导入绑定。目标缺失或有歧义时返回 None。"""
    head, _, tail = expression.partition(".")
    while True:
        # 方法可以用本地名字和模块导入；类成员通过 self 或 cls 查。
        if scope.symbol.kind != "class":
            if head in scope.local_names:
                return None
            local = f"{scope.symbol.id}.{expression}"
            aliases = scope.imports.get(head)
            if aliases:
                # 同一个名字指向多个导入目标，或与同作用域的定义冲突，先不连边。
                if len(aliases) != 1 or local in scopes:
                    return None
                original = next(iter(aliases))
                target = f"{original}.{tail}" if tail else original
                return target if target in scopes or allow_external else None
            if local in scopes:
                return local
        if scope.owner is None:
            # 只有当前名字未被仓库定义、导入或变量遮蔽，才查 Python 内置名称。
            if allow_builtin and not tail and callable(vars(builtins).get(head)):
                return f"builtins.{head}"
            return None
        scope = scopes[scope.owner]


def _expression_type(scopes: dict[str, _Scope], scope: _Scope, node: ast.AST) -> str | type | None:
    """从字面量或构造调用推断类型，仓库类用符号 ID 表示。"""
    if isinstance(node, ast.Constant):
        return type(node.value)
    if isinstance(node, ast.Call):
        target = _lookup(scopes, scope, ast.unparse(node.func), allow_builtin=True)
        if target in scopes and scopes[target].symbol.kind == "class":
            return target
        if target and target.startswith("builtins.") and target not in scopes:
            constructor = vars(builtins)[target.removeprefix("builtins.")]
            if isinstance(constructor, type):
                return constructor
    return LITERAL_TYPES.get(type(node))


def _receiver_types(scopes: dict[str, _Scope]) -> dict[tuple[str, str], set[str | type | None]]:
    """从 __init__ 的显式赋值提取属性的候选类型。

    例如 self.inventory = Stock() 给 self.inventory 提供类型线索。
    一项属性如果还被赋了无法解析的值，就保留 None，交给调用解析判断歧义。
    """
    receivers = defaultdict(set)
    for scope in scopes.values():
        if scope.symbol.kind != "method" or not scope.symbol.name.endswith(".__init__"):
            continue
        for node, attribute in _receiver_assignments(scope):
            if node.value is not None:
                candidate = _expression_type(scopes, scope, node.value)
                receivers[scope.owner, f"self.{attribute}"].add(candidate)
    return receivers


def _receiver_assignments(scope: _Scope) -> Iterator[tuple[ast.Assign | ast.AnnAssign, str]]:
    """列出方法体中对 self 的直接字段赋值。"""
    for node in scope.nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
                    yield node, target.attr


def _resolve_calls(
    files: dict[str, FileAnalysis], scopes: dict[str, _Scope],
    receivers: dict[tuple[str, str], set[str | type | None]],
) -> None:
    """遍历函数和方法体的调用，把解析结果写回各自的文件。"""
    for scope in scopes.values():
        symbol = scope.symbol
        if symbol.kind not in {"function", "method"}:
            continue
        file = symbol.location.file
        assignments = _local_callable_assignments(scope)
        for node in scope.nodes:
            if not isinstance(node, ast.Call):
                continue
            expression = ast.unparse(node.func)
            values = (node.func,)
            if isinstance(node.func, ast.Name) and (assignment := assignments.get(node.func.id)):
                if assignment.end_lineno < node.lineno:
                    value = assignment.value
                    values = (value.body, value.orelse) if isinstance(value, ast.IfExp) else (value,)
            candidates = dict.fromkeys(_call_target(scopes, scope, receivers, value) for value in values)
            for candidate in candidates:
                files[file].function_calls.append(FunctionCall(symbol.id, expression, _location(file, node), candidate))


def _local_callable_assignments(scope: _Scope) -> dict[str, ast.Assign]:
    """跟踪函数体顶层只赋值一次的调用别名，防止把重绑后的变量连到旧目标。"""
    # ponytail: 只跟踪单次赋值；跨分支重绑需要控制流分析。
    stores = Counter(
        node.id for node in scope.nodes
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))
    )
    return {
        target.id: statement
        for statement in scope.definition.body
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1
        and isinstance(target := statement.targets[0], ast.Name) and stores[target.id] == 1
        and target.id not in scope.imports
        and isinstance(statement.value, (ast.Name, ast.Attribute, ast.IfExp))
    }


def _call_target(
    scopes: dict[str, _Scope], scope: _Scope,
    receivers: dict[tuple[str, str], set[str | type | None]], node: ast.AST,
) -> str | None:
    """从直接调用或别名的右侧表达式解析可能的目标。"""
    expression = ast.unparse(node)
    owner = scope.owner if scope.symbol.kind == "method" else None
    receiver_class = None
    # self.method 查当前类；self.field.method 根据 field 的初始化线索查目标类。
    if owner and expression.startswith(("self.", "cls.")) and isinstance(node, ast.Attribute):
        receiver, _, method = expression.rpartition(".")
        candidate = f"{owner}.{method}"
        if receiver not in {"self", "cls"}:
            options = receivers.get((owner, receiver), ())
            receiver_class = next(iter(options)) if len(options) == 1 else None
            candidate = f"{receiver_class}.{method}" if isinstance(receiver_class, str) else None
    else:
        candidate = _lookup(scopes, scope, expression, allow_builtin=True)
        if isinstance(node, ast.Attribute):
            receiver_class = _expression_type(scopes, scope, node.value)
            method = node.attr

    if isinstance(receiver_class, type) and callable(getattr(receiver_class, method, None)):
        candidate = f"builtins.{receiver_class.__name__}.{method}"
    # 类构造调用指向有定义的 __init__，未知目标保留调用点。
    if candidate in scopes:
        if scopes[candidate].symbol.kind == "class":
            candidate = f"{candidate}.__init__"
        if candidate in scopes and scopes[candidate].symbol.kind in {"function", "method"}:
            return candidate
    elif candidate and candidate.startswith("builtins."):
        return candidate
    return None


def _index_class_relationships(
    files: dict[str, FileAnalysis], scopes: dict[str, _Scope],
    receivers: dict[tuple[str, str], set[str | type | None]],
) -> None:
    """提取显式基类、协议实现、构造组合和类型标注关联。"""
    classes = {key: scope for key, scope in scopes.items() if isinstance(scope.definition, ast.ClassDef)}
    bases = {}
    for key, scope in classes.items():
        parent = scopes[scope.owner]
        entries = []
        for node in scope.definition.bases:
            name = ast.unparse(node.value if isinstance(node, ast.Subscript) else node)
            target = _lookup(scopes, parent, name, allow_external=True) or name
            entries.append((target, node))
        bases[key] = entries
    protocols = {
        key for key, entries in bases.items()
        if any(target in {"typing.Protocol", "typing_extensions.Protocol"} for target, _ in entries)
    }
    for key, scope in classes.items():
        file = scope.symbol.location.file
        edges = files[file].class_relationships
        for target, node in bases[key]:
            kind = "implements" if target in protocols and key not in protocols else "inherits"
            edges.append(ClassRelationship(key, target, kind, _location(file, node)))

        constructor = scopes.get(f"{key}.__init__")
        if constructor and constructor.symbol.kind != "method":
            constructor = None
        assignments = list(_receiver_assignments(constructor)) if constructor else []
        composed = set()
        for node, attribute in assignments:
            choices = receivers.get((key, f"self.{attribute}"), ())
            if attribute not in composed and len(choices) == 1 and (target := next(iter(choices))) in classes:
                composed.add(attribute)
                edges.append(ClassRelationship(key, target, "composition", _location(file, node), attribute))

        # 字段标注和注入参数描述关联。已经明确构造的字段由组合边表示。
        annotated = [
            (node, node.target.id, node.annotation) for node in scope.nodes
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
        ]
        if constructor:
            parameters = {
                arg.arg: arg.annotation for arg in ast.walk(constructor.definition.args)
                if isinstance(arg, ast.arg) and arg.annotation is not None
            }
            for node, attribute in assignments:
                if isinstance(node, ast.AnnAssign):
                    annotated.append((node, attribute, node.annotation))
                elif isinstance(node.value, ast.Name) and node.value.id in parameters:
                    annotated.append((node, attribute, parameters[node.value.id]))
        for node, attribute, annotation in annotated:
            target = _lookup(scopes, scope, ast.unparse(annotation))
            if target in classes and attribute not in composed:
                edges.append(ClassRelationship(key, target, "association", _location(file, node), attribute))


def _executable_lines(tree: ast.Module, file: str) -> list[int]:
    """从编译后的代码对象提取可执行行。编译不会运行仓库代码。"""
    try:
        pending = [compile(tree, file, "exec", dont_inherit=True)]
    except SyntaxError:
        return []
    lines = set()
    while pending:
        code = pending.pop()
        lines.update(line for _, line in dis.findlinestarts(code) if line > 0)
        pending.extend(value for value in code.co_consts if isinstance(value, CodeType))
    return sorted(lines)


def _branch_arcs(tree: ast.Module, executable: set[int]) -> list[tuple[int, int]]:
    """提取目标行明确的单行 if、for 和 while 分支。"""
    arcs = set()
    for parent in ast.walk(tree):
        for _, body in ast.iter_fields(parent):
            if not isinstance(body, list):
                continue
            for index, node in enumerate(body):
                if not isinstance(node, (ast.If, ast.For, ast.While)):
                    continue
                condition = node.iter if isinstance(node, ast.For) else node.test
                if condition.end_lineno != node.lineno:
                    continue
                successors = node.body[:1] + (node.orelse[:1] or body[index + 1:index + 2])
                for successor in successors:
                    if successor.lineno != node.lineno and successor.lineno in executable:
                        arcs.add((node.lineno, successor.lineno))
    return sorted(arcs)
