"""从静态索引和运行轨迹中检索局部子图。"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, get_args

if __package__:
    from .static_analyzer import Location, RepositoryAnalysis, Symbol
else:
    from static_analyzer import Location, RepositoryAnalysis, Symbol

if TYPE_CHECKING:
    from .unified_repository import LinkedCall, UnifiedRepository


# 设置：限制单次查询返回的节点数，使局部图可读。
DEFAULT_MAX_NODES = 40
View = Literal[
    "repository_overview", "module_imports", "static_calls", "class_diagram",
    "dynamic_calls", "object_state", "execution_coverage",
]
VIEWS = get_args(View)
DYNAMIC_VIEWS = {"dynamic_calls", "object_state", "execution_coverage"}
Direction = Literal["incoming", "outgoing", "both"]


@dataclass(frozen=True)
class GraphNode:
    """符号、未解析的引用，或一次独立的实际调用。"""

    id: str
    label: str
    kind: str
    location: Location | None = None
    symbol_id: str | None = None
    call: LinkedCall | None = None
    members: tuple[str, ...] = ()
    hits: int | None = None
    module_count: int | None = None


@dataclass(frozen=True)
class GraphEdge:
    """导入边或调用边。位置指向产生这条边的源码。"""

    source: str
    target: str
    kind: Literal[
        "imports", "calls", "executed_call", "inherits", "implements",
        "composition", "association", "covered_path", "uncovered_path", "contains",
    ]
    location: Location | None = None
    expression: str | None = None


@dataclass(frozen=True)
class Subgraph:
    """一次查询的起始节点、邻接节点和关系边。"""

    view: View
    roots: list[str]
    nodes: dict[str, GraphNode]
    edges: list[GraphEdge]
    omitted_nodes: int
    has_line_arcs: bool = False

    def as_dict(self) -> dict:
        """转换成可以保存为 JSON 的数据。"""
        return asdict(self)


@dataclass
class _Graph:
    """为两个方向的查询分别保留邻接表。"""

    nodes: dict[str, GraphNode]
    incoming: dict[str, list[GraphEdge]] = field(default_factory=lambda: defaultdict(list))
    outgoing: dict[str, list[GraphEdge]] = field(default_factory=lambda: defaultdict(list))

    def add(self, edge: GraphEdge) -> None:
        """按边的原始方向建立邻接索引。"""
        self.outgoing[edge.source].append(edge)
        self.incoming[edge.target].append(edge)


class GraphRetriever:
    """从静态索引和动态轨迹查询程序关系。"""

    def __init__(self, repository: RepositoryAnalysis | UnifiedRepository) -> None:
        """静态结果可独立查询，传入统一表示后还可查询动态调用。"""
        self._unified = None if isinstance(repository, RepositoryAnalysis) else repository
        self.static = repository if isinstance(repository, RepositoryAnalysis) else repository.static
        self._graphs = {
            "module_imports": self._module_graph(),
            "static_calls": self._static_graph(),
            "class_diagram": self._class_graph(),
        }
        if self._unified:
            self._graphs["dynamic_calls"] = self._dynamic_graph(self._unified)
            self._graphs["object_state"] = self._graphs["dynamic_calls"]

    def find_symbols(self, target: str, *, file: str | None = None) -> list[Symbol]:
        """找程序实体。依次按全限定名、文件内的名字和短名称匹配。"""
        symbols = self.static.symbols.values()
        if file is not None:
            scope = self.static.files[Path(file).as_posix()]
            symbols = scope.symbols.values()
        return (
            [symbol for symbol in symbols if symbol.id == target]
            or [symbol for symbol in symbols if symbol.name == target]
            or [symbol for symbol in symbols if symbol.name.rsplit(".", 1)[-1] == target]
        )

    def query(
        self,
        target: str | int,
        *,
        view: View = "static_calls",
        file: str | None = None,
        direction: Direction = "both",
        depth: int = 1,
        max_nodes: int = DEFAULT_MAX_NODES,
    ) -> Subgraph:
        """从程序实体或动态事件 ID 出发，按方向和跳数检索关系。"""
        if depth < 0 or max_nodes < 1:
            raise ValueError("depth must be non-negative and max_nodes must be positive.")
        if direction not in {"incoming", "outgoing", "both"}:
            raise ValueError(f"Unknown direction: {direction}")
        if view == "repository_overview":
            return self._repository_overview(target, max_nodes)
        if view == "execution_coverage" and self._unified:
            return self._coverage_graph(target, file, max_nodes)
        if view not in self._graphs:
            raise ValueError(f"Unavailable view: {view}")

        graph = self._graphs[view]
        roots = self._roots(target, view, file)
        # 用广度优先搜索，优先保留离查询目标近的节点。
        frontier = roots[:max_nodes]
        selected = dict.fromkeys(frontier)
        omitted = set(roots[max_nodes:])
        edges = {}
        for _ in range(depth):
            next_frontier = []
            for node in frontier:
                neighbors = []
                if direction != "incoming":
                    neighbors.extend((edge.target, edge) for edge in graph.outgoing.get(node, ()))
                if direction != "outgoing":
                    neighbors.extend((edge.source, edge) for edge in graph.incoming.get(node, ()))
                for neighbor, edge in neighbors:
                    if neighbor not in selected:
                        if len(selected) == max_nodes:
                            omitted.add(neighbor)
                            continue
                        selected[neighbor] = None
                        next_frontier.append(neighbor)
                    edges[edge] = None
            frontier = next_frontier
            if not frontier:
                break

        nodes = {node: graph.nodes[node] for node in selected}
        relations = list(edges)
        if view in DYNAMIC_VIEWS:
            # 动态节点是事件，不把同一个方法的多次调用合并。
            nodes = dict(sorted(nodes.items(), key=lambda item: item[1].call.event.id))
            relations.sort(key=lambda edge: nodes[edge.target].call.event.id)
        return Subgraph(view, roots[:max_nodes], nodes, relations, len(omitted))

    def _roots(self, target: str | int, view: View, file: str | None) -> list[str]:
        """把文件、名字或事件编号转换成查询的起始节点。"""
        graph = self._graphs[view]
        if isinstance(target, int):
            event = f"event:{target}"
            if view in DYNAMIC_VIEWS and event in graph.nodes:
                return [event]
            raise ValueError(f"Unknown event: {target}")

        if view == "module_imports":
            source = self.static.files.get(Path(target).as_posix())
            if source:
                return [source.module]
        if view == "class_diagram":
            source = self.static.files.get(Path(target).as_posix())
            module = self.static.symbols.get(target)
            if module and module.kind == "module":
                source = self.static.files[module.location.file]
            if source:
                return [symbol.id for symbol in source.symbols.values() if symbol.kind == "class"]
        if file is None and target in graph.nodes:
            return [target]

        symbols = self.find_symbols(target, file=file)
        if view == "static_calls" and len(symbols) == 1 and symbols[0].kind == "class":
            methods = [
                edge.symbol for edge in self.static.defines
                if edge.owner == symbols[0].id and edge.symbol in graph.nodes
            ]
            if methods:
                return methods
            raise ValueError(f"Class {target!r} has no indexed methods. Try view 'class_diagram'.")
        kinds = {
            "module_imports": {"module"},
            "class_diagram": {"class"},
        }.get(view, {"function", "method"})
        matches = [symbol.id for symbol in symbols if symbol.kind in kinds]
        if len(matches) != 1:
            raise ValueError(f"Unknown or ambiguous target {target!r}: {', '.join(matches)}")
        if view in DYNAMIC_VIEWS:
            return [f"event:{event}" for event in self._unified.calls_by_symbol.get(matches[0], ())]
        return matches

    def _repository_overview(self, target: str | int, max_nodes: int) -> Subgraph:
        """按真实目录组织可见 Python 模块，优先展示入口和分叉。"""
        if not isinstance(target, str):
            raise ValueError("Select a repository-relative directory for the overview.")
        root = Path(target).as_posix()
        counts = Counter({".": 0})
        children = defaultdict(set)
        for file in self.static.files:
            for path in Path(file).parents:
                counts[path.as_posix()] += 1
                if path != Path("."):
                    children[path.parent.as_posix()].add(path.as_posix())
        if root not in counts:
            raise ValueError(f"Unknown directory: {target!r}")

        nodes = {}
        edges = []
        pending = deque([(root, None, 2)])
        while pending and len(nodes) < max_nodes:
            path, parent, levels = pending.popleft()
            nodes[path] = GraphNode(path, path, "directory", module_count=counts[path])
            if parent is not None:
                edges.append(GraphEdge(parent, path, "contains"))
            if levels:
                # 单目录包装层（如 src）不消耗分叉层级。
                subdirs = sorted(children[path])
                remaining = levels - (len(subdirs) > 1)
                pending.extend((child, path, remaining) for child in subdirs)
        return Subgraph("repository_overview", [root], nodes, edges, len(pending))

    def _module_graph(self) -> _Graph:
        """用导入记录建立模块图，保留依赖的外部模块。"""
        nodes = {
            symbol.id: _symbol_node(symbol)
            for symbol in self.static.symbols.values()
            if symbol.kind == "module"
        }
        graph = _Graph(nodes)
        for edge in self.static.module_dependencies:
            if edge.target not in nodes:
                nodes[edge.target] = GraphNode(edge.target, edge.target, "external_module")
            graph.add(GraphEdge(edge.source, edge.target, "imports", edge.location, edge.imported_name))
        return graph

    def _static_graph(self) -> _Graph:
        """用候选调用关系建立静态图，目标不明时保留原调用点。"""
        nodes = {
            symbol.id: _symbol_node(symbol)
            for symbol in self.static.symbols.values()
            if symbol.kind in {"function", "method"}
        }
        graph = _Graph(nodes)
        for call in self.static.function_calls:
            target = call.callee
            if target is None:
                location = call.location
                target = f"unresolved:{location.file}:{location.line}:{location.column}:{call.expression}"
                nodes[target] = GraphNode(target, call.expression, "unresolved_call", location)
            elif target not in nodes:
                name = target.removeprefix("builtins.")
                kind = "builtin_method" if "." in name else "builtin_call"
                nodes[target] = GraphNode(target, name, kind)
            graph.add(GraphEdge(call.caller, target, "calls", call.location, call.expression))
        return graph

    def _class_graph(self) -> _Graph:
        """把类、它的方法和四种类关系放入同一个子图索引。"""
        methods = defaultdict(list)
        for edge in self.static.defines:
            symbol = self.static.symbols[edge.symbol]
            if symbol.kind == "method":
                methods[edge.owner].append(symbol.name.rsplit(".", 1)[-1] + "()")
        nodes = {
            symbol.id: GraphNode(
                symbol.id, symbol.id, "class", symbol.location, symbol.id, members=tuple(methods[symbol.id])
            )
            for symbol in self.static.symbols.values() if symbol.kind == "class"
        }
        graph = _Graph(nodes)
        for edge in self.static.class_relationships:
            target = edge.target
            if target not in nodes:
                target = f"class_ref:{target}"
                nodes[target] = GraphNode(target, edge.target, "external_class")
            graph.add(GraphEdge(edge.source, target, edge.kind, edge.location, edge.attribute))
        return graph

    def _coverage_graph(self, target: str | int, file: str | None, max_nodes: int) -> Subgraph:
        """按文件或符号范围取执行行和已知的分支路径。"""
        if not isinstance(target, str):
            raise ValueError("Select a repository file or symbol for execution_coverage.")
        source = self.static.files.get(Path(target).as_posix())
        start, end = 1, None
        if source is None:
            matches = self.find_symbols(target, file=file)
            if len(matches) != 1:
                raise ValueError(f"Unknown or ambiguous coverage target: {target}")
            symbol = matches[0]
            source = self.static.files[symbol.location.file]
            start, end = symbol.location.line, symbol.end_line

        record = self._unified.coverage.get(source.file)
        hits = record.line_hits if record else {}
        lines = sorted(
            line for line in set(source.executable_lines) | hits.keys()
            if line >= start and (end is None or line <= end)
        )
        selected = lines[:max_nodes]
        nodes = {
            str(line): GraphNode(
                str(line), f"L{line}", "covered" if line in hits else "uncovered",
                Location(source.file, line, 1), hits=hits.get(line, 0),
            )
            for line in selected
        }
        observed = set(record.line_arcs or ()) if record else set()
        possible = set(source.branch_arcs) if self._unified.has_line_arcs else set()
        edges = [
            GraphEdge(str(left), str(right), "covered_path" if (left, right) in observed else "uncovered_path")
            for left, right in sorted(observed | possible)
            if str(left) in nodes and str(right) in nodes
        ]
        return Subgraph(
            "execution_coverage", [str(line) for line in selected[:1]], nodes, edges,
            len(lines) - len(selected), self._unified.has_line_arcs,
        )

    @staticmethod
    def _dynamic_graph(repository: UnifiedRepository) -> _Graph:
        """每次实际调用单独建节点，按 parent_id 还原运行时调用边。"""
        graph = _Graph({})
        for call_id, call in repository.calls.items():
            event = call.event
            node_id = f"event:{call_id}"
            graph.nodes[node_id] = GraphNode(
                node_id, call.symbol_id or event.symbol, "call_event",
                Location(event.file, event.line, 1), call.symbol_id, call,
            )
            parent = repository.calls.get(event.parent_id)
            if parent:
                location = Location(parent.event.file, event.caller_line, 1) if event.caller_line else None
                graph.add(GraphEdge(f"event:{event.parent_id}", node_id, "executed_call", location))
        return graph


def _symbol_node(symbol: Symbol) -> GraphNode:
    """把静态符号放进统一的图节点格式。"""
    return GraphNode(symbol.id, symbol.id, symbol.kind, symbol.location, symbol.id)
