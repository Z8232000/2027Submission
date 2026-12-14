"""供不同框架共用的查图入口。"""

from base64 import b64encode
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .graph_retriever import DEFAULT_MAX_NODES, Direction, GraphRetriever, Subgraph, View
    from .static_analyzer import analyze_repository
    from .visual_renderer import render_graph
else:
    from graph_retriever import DEFAULT_MAX_NODES, Direction, GraphRetriever, Subgraph, View
    from static_analyzer import analyze_repository
    from visual_renderer import render_graph


@dataclass(frozen=True)
class GraphQuery:
    """定义查询目标、视图和局部子图范围。"""

    target: str | int
    view: View = "static_calls"
    file: str | None = None
    direction: Direction = "both"
    depth: int = 1
    max_nodes: int = DEFAULT_MAX_NODES


@dataclass(frozen=True)
class GraphResult:
    """同一次查询的结构化子图和 PNG。"""

    graph: Subgraph
    png: bytes
    image_path: Path | None = None

    def image_message(self) -> dict:
        """生成 OpenAI Chat Completions 支持的用户图片消息。"""
        image = b64encode(self.png).decode("ascii")
        return {
            "role": "user",
            "content": [
                {"type": "text", "text": f"Repository graph ({self.graph.view}): {', '.join(self.graph.roots)}"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
            ],
        }


class GraphPlugin:
    """对一个可见快照做分析，供框架重复查询。"""

    def __init__(
        self,
        repository: str | Path,
        *,
        visible_files: Iterable[str | Path] | None = None,
        visible_sources: Mapping[str | Path, str] | None = None,
        trace: Mapping | None = None,
        output_dir: str | Path | None = None,
    ) -> None:
        """从源码建立索引。提供同一快照的轨迹时也能查询动态视图。"""
        analysis = analyze_repository(repository, visible_files=visible_files, visible_sources=visible_sources)
        if trace is not None:
            from repair.unified_repository import build_representation

            analysis = build_representation(analysis, trace)
        self.retriever = GraphRetriever(analysis)
        self.output_dir = Path(output_dir).resolve() if output_dir is not None else None

    def query(self, request: GraphQuery) -> GraphResult:
        """取局部子图并渲染图片。指定输出目录时，同时保存独立 PNG。"""
        graph = self.retriever.query(**asdict(request))
        png = render_graph(graph)
        image_path = None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            # 独占创建文件，避免重复查图或并行任务覆盖已有图片。
            with NamedTemporaryFile(
                dir=self.output_dir, prefix=f"{graph.view}-", suffix=".png", delete=False
            ) as image:
                image.write(png)
                image_path = Path(image.name)
        return GraphResult(graph, png, image_path)
