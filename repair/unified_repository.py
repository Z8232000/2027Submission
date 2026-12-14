"""用静态符号 ID 关联运行时调用和源码覆盖。"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Literal

from .dynamic_analyzer import Call
from .static_analyzer import RepositoryAnalysis, Symbol


CALLABLE_KINDS = {"function", "method"}


@dataclass(frozen=True)
class LinkedCall:
    """原始调用及其静态关联。无法匹配的调用仍保留在轨迹里。"""

    event: Call
    symbol_id: str | None
    caller_symbol_id: str | None
    matched_by: Literal["qualified_name", "file_line"] | None


@dataclass(frozen=True)
class FileCoverage:
    """实际执行过的行及次数。文件没有进入静态索引时，module_id 为空。"""

    module_id: str | None
    line_hits: dict[int, int]
    line_arcs: list[tuple[int, int]] | None = None


@dataclass(frozen=True)
class UnifiedRepository:
    """一轮运行对应的静态关系、动态调用和行覆盖。"""

    static: RepositoryAnalysis
    calls: dict[int, LinkedCall]
    calls_by_symbol: dict[str, list[int]]
    coverage: dict[str, FileCoverage]
    has_line_arcs: bool = False

    def as_dict(self) -> dict:
        """返回可用 json.dump 保存的结果。"""
        return asdict(self)


def build_representation(static: RepositoryAnalysis, trace: Mapping) -> UnifiedRepository:
    """关联同一快照的静态索引和动态轨迹。trace 可以从 JSON 读回。"""
    locations = defaultdict(list)
    for symbol in static.symbols.values():
        if symbol.kind in CALLABLE_KINDS:
            locations[symbol.location.file, symbol.location.line].append(symbol)

    # 先匹配所有调用，后面再按 parent_id 找调用者。
    events = [Call(**record) for record in trace["calls"]]
    matches = {event.id: _match_symbol(static.symbols, locations, event) for event in events}
    calls = {}
    calls_by_symbol = defaultdict(list)
    for event in events:
        symbol_id, matched_by = matches[event.id]
        caller_id, _ = matches.get(event.parent_id, (None, None))
        calls[event.id] = LinkedCall(event, symbol_id, caller_id, matched_by)
        if symbol_id is not None:
            calls_by_symbol[symbol_id].append(event.id)

    coverage = {}
    line_arcs = trace.get("line_arcs")
    for file, hits in trace["line_hits"].items():
        source = static.files.get(file)
        # JSON 对象的键会变成字符串，恢复为源码行号。
        coverage[file] = FileCoverage(
            source.module if source else None,
            {int(line): count for line, count in hits.items()},
            [tuple(arc) for arc in line_arcs.get(file, ())] if line_arcs is not None else None,
        )
    return UnifiedRepository(static, calls, dict(calls_by_symbol), coverage, line_arcs is not None)


def _match_symbol(
    symbols: dict[str, Symbol], locations: Mapping[tuple[str, int], list[Symbol]], event: Call
) -> tuple[str | None, Literal["qualified_name", "file_line"] | None]:
    """先按全限定名和文件匹配，再按文件、定义行和短名称匹配。"""
    symbol = symbols.get(event.symbol)
    if symbol and symbol.kind in CALLABLE_KINDS and symbol.location.file == event.file:
        return symbol.id, "qualified_name"

    # pytest 或脚本入口可能给同一个文件换了模块名。
    short_name = event.symbol.rsplit(".", 1)[-1]
    candidates = [
        candidate
        for candidate in locations.get((event.file, event.line), [])
        if candidate.name.rsplit(".", 1)[-1] == short_name
    ]
    if len(candidates) == 1:
        return candidates[0].id, "file_line"
    return None, None
