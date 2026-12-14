"""Query repository diagrams as PNG bytes."""

from collections.abc import Iterable, Mapping
from pathlib import Path

if __package__:
    from .graph_retriever import VIEWS
    from .plugin_interface import GraphPlugin, GraphQuery
else:
    from graph_retriever import VIEWS
    from plugin_interface import GraphPlugin, GraphQuery


# Settings
MAX_CALLS = 16
DEMO_REPOSITORY = Path(__file__).resolve().parents[1] / "mini-swe-agent"
DEMO_FILE = "src/minisweagent/agents/default.py"
DEMO_SYMBOL = "DefaultAgent.step"
DEMO_OUTPUT = Path(__file__).with_name("call_graph.png")


def query_image(
    repository: str | Path,
    *,
    file: str,
    symbol: str | int | None = None,
    view: str = "static_calls",
    visible_files: Iterable[str | Path] | None = None,
    visible_sources: Mapping[str | Path, str] | None = None,
    trace: Mapping | None = None,
) -> bytes:
    """按文件、符号或事件查询图片。动态图使用同一快照的轨迹。"""
    if view not in VIEWS:
        raise ValueError(f"Unsupported view: {view}. Available views: {', '.join(VIEWS)}.")

    plugin = GraphPlugin(repository, visible_files=visible_files, visible_sources=visible_sources, trace=trace)
    analysis = plugin.retriever.static
    file = (Path(repository) / file).resolve().relative_to(Path(repository).resolve()).as_posix()
    if file not in analysis.files:
        raise ValueError(analysis.errors.get(file, f"{file} is outside the indexed snapshot."))
    if view == "module_imports" or (symbol is None and view in {"class_diagram", "execution_coverage"}):
        query = GraphQuery(file, view=view, direction="outgoing")
    else:
        if symbol is None:
            raise ValueError(f"Select a symbol or event for {view}.")
        query = GraphQuery(symbol, view=view, file=file, direction="outgoing", max_nodes=MAX_CALLS + 1)
    return plugin.query(query).png


if __name__ == "__main__":
    png = query_image(DEMO_REPOSITORY, file=DEMO_FILE, symbol=DEMO_SYMBOL)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    DEMO_OUTPUT.write_bytes(png)
    print(DEMO_OUTPUT)
