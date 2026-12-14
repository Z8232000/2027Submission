"""把 Retriever 返回的子图渲染成 PNG 软件工程图。"""

import json
import subprocess
from html import escape

if __package__:
    from .graph_retriever import Subgraph
else:
    from graph_retriever import Subgraph


# 设置：关系图和时序图共用字号和颜色，时序图按事件顺序向下排。
FONT = "DejaVu Sans"
INK = "#243445"
BLUE = "#245C89"
FILL = "#EAF2FA"
MUTED = "#66788A"
TIMELINE_GAP = 42
STATE_FIELD_LIMIT = 8
TITLES = {
    "repository_overview": "Repository structure",
    "module_imports": "Module dependencies",
    "static_calls": "Static calls",
    "class_diagram": "Class diagram",
    "dynamic_calls": "Execution sequence",
    "object_state": "Object state changes",
    "execution_coverage": "Execution coverage",
}


def render_graph(graph: Subgraph) -> bytes:
    """根据子图类型选择布局，返回 PNG 字节。"""
    if graph.view == "dynamic_calls":
        program, source = ["neato", "-n2"], _sequence_dot(graph)
    else:
        layouts = {
            "repository_overview": _repository_dot,
            "class_diagram": _class_dot,
            "object_state": _state_dot,
            "execution_coverage": _coverage_dot,
        }
        program, source = ["dot"], layouts.get(graph.view, _relation_dot)(graph)
    return subprocess.run(
        [*program, "-Tpng"], input=source.encode("utf-8"), capture_output=True, check=True, timeout=15
    ).stdout


def _header(graph: Subgraph, notes: tuple[str, ...] = ()) -> list[str]:
    """设置共同样式，并将必要的读图说明放在标题下。"""
    title = TITLES[graph.view]
    if graph.omitted_nodes:
        title += f" ({graph.omitted_nodes} more nodes)"
    label = _quote(title)
    if notes:
        explanation = "<BR/>".join(escape(note) for note in notes)
        label = f'<{escape(title)}<BR/><FONT POINT-SIZE="10" COLOR="{MUTED}">{explanation}</FONT>>'
    return [
        "digraph {",
        f'graph [bgcolor="white", pad=0.25, labelloc=t, label={label}, fontname="{FONT}", fontsize=14];',
        f'node [fontname="{FONT}", fontsize=10, fontcolor="{INK}", color="{MUTED}"];',
        f'edge [fontname="{FONT}", fontsize=9, fontcolor="{INK}", color="{MUTED}", arrowsize=0.65];',
    ]


def _relation_dot(graph: Subgraph) -> str:
    """绘制模块或函数节点，保留边的真实方向和调用点行号。"""
    notes = ()
    if graph.view == "module_imports":
        notes = (
            "Blue box = queried module   |   Box text = module and source location",
            "Arrow points to the imported module   |   L# = import statement line",
        )
    lines = [*_header(graph, notes), "rankdir=LR; nodesep=0.35; ranksep=0.75;"]
    lines.append('node [shape=box, style="rounded,filled", fillcolor="white", margin="0.12,0.08"];')
    for node_id, node in graph.nodes.items():
        label = _clip(node.label, 110)
        attributes = []
        if node.kind == "unresolved_call":
            label += "\nUnresolved"
            attributes.append('style="rounded,dashed"')
        elif node.kind == "external_module":
            label += "\nExternal"
            attributes.append('style="rounded,dashed"')
        elif node.kind in {"builtin_call", "builtin_method"}:
            label += "\nPython built-in"
        if node.location:
            label += f"\n{node.location.file}:{node.location.line}"
        if node_id in graph.roots:
            attributes.extend([f'fillcolor="{FILL}"', f'color="{BLUE}"', "penwidth=1.5"])
        lines.append(f"{_quote(node_id)} [{', '.join([f'label={_quote(label)}', *attributes])}];")

    # 同一对节点共用一条箭头，标出查询结果里的各个源码行。
    sites = {}
    for edge in graph.edges:
        rows = sites.setdefault((edge.source, edge.target), set())
        if edge.location:
            rows.add(edge.location.line)
    for (source, target), rows in sites.items():
        label = ", ".join(f"L{line}" for line in sorted(rows))
        style = "dashed" if graph.nodes[target].kind == "unresolved_call" else "solid"
        lines.append(f"{_quote(source)} -> {_quote(target)} [label={_quote(label)}, style={style}];")
    return "\n".join([*lines, "}"])


def _repository_dot(graph: Subgraph) -> str:
    """用嵌套方框表达目录归属，同时保留可直接查询的完整相对路径。"""
    children = {path: [] for path in graph.nodes}
    for edge in graph.edges:
        children[edge.source].append(edge.target)

    def box(path: str) -> str:
        subdirs = children[path]
        is_root = path == graph.roots[0]
        if is_root:
            subdirs = sorted(subdirs, key=lambda child: (-graph.nodes[child].module_count, child))
        columns = min(2 if is_root else 3, len(subdirs)) or 1
        name = ".  (repository root)" if path == "." else path + "/"
        color = "white" if subdirs else FILL
        count = graph.nodes[path].module_count
        module_label = f"{count} Python module" + ("" if count == 1 else "s")
        lines = [
            f'<TABLE BORDER="1" CELLBORDER="0" CELLSPACING="5" CELLPADDING="6" COLOR="{MUTED}" BGCOLOR="{color}">',
            f'<TR><TD ALIGN="LEFT" WIDTH="152" COLSPAN="{columns}"><B>{escape(name)}</B><BR ALIGN="LEFT"/>'
            f'<FONT POINT-SIZE="9" COLOR="{MUTED}">{module_label}</FONT></TD></TR>',
        ]
        for start in range(0, len(subdirs), columns):
            row = subdirs[start:start + columns]
            cells = [f'<TD VALIGN="TOP">{box(child)}</TD>' for child in row]
            cells.extend(["<TD></TD>"] * (columns - len(row)))
            lines.append(f'<TR>{"".join(cells)}</TR>')
        return "".join([*lines, "</TABLE>"])

    notes = ("Counts include subdirectories   |   Query a displayed path to expand it",)
    return "\n".join([*_header(graph, notes), f'overview [shape=plain, label=<{box(graph.roots[0])}>];', "}"])


def _class_dot(graph: Subgraph) -> str:
    """用不同的箭头表示继承、实现、组合和关联。"""
    edge_notes = {
        "inherits": "Hollow triangle with solid line = inheritance",
        "implements": "Hollow triangle with dashed line = protocol implementation",
        "composition": "Filled diamond at owner = inferred composition",
        "association": "Open arrow = typed association",
    }
    kinds = {edge.kind for edge in graph.edges}
    notes = (
        "Blue box = selected class   |   Box text = class name, methods, file:line",
        *(note for kind, note in edge_notes.items() if kind in kinds),
    )
    lines = [*_header(graph, notes), 'rankdir=LR; nodesep=0.35; ranksep=0.85;']
    lines.append('node [shape=box, style="rounded,filled", fillcolor="white", margin="0.12,0.08"];')
    styles = {
        "inherits": "arrowhead=empty",
        "implements": "arrowhead=empty, style=dashed",
        "composition": "dir=both, arrowtail=diamond, arrowhead=none",
        "association": "arrowhead=vee",
    }
    for node in graph.nodes.values():
        label = [_clip(node.label, 95), *node.members[:8]]
        if len(node.members) > 8:
            label.append(f"+{len(node.members) - 8} methods")
        if node.location:
            label.append(f"{node.location.file}:{node.location.line}")
        text = _quote("\n".join(label))
        fill = FILL if node.id in graph.roots else "white"
        style = "rounded,dashed,filled" if node.kind == "external_class" else "rounded,filled"
        lines.append(f'{_quote(node.id)} [label={text}, fillcolor="{fill}", style="{style}"];')
    for edge in graph.edges:
        label = f"{edge.kind}: {edge.expression}" if edge.expression else edge.kind
        lines.append(
            f"{_quote(edge.source)} -> {_quote(edge.target)} [label={_quote(label)}, {styles[edge.kind]}];"
        )
    return "\n".join([*lines, "}"])


def _state_dot(graph: Subgraph) -> str:
    """比较每次实际调用前后的对象字段，展示记录到的副作用。"""
    notes = (
        "# = call ID   |   Before / After = object snapshots",
        "Only changed fields are listed   |   returned = normal completion",
    )
    lines = _header(graph, notes)
    snapshots = sorted(
        (node.call.event for node in graph.nodes.values()
         if node.call.event.state_before is not None or node.call.event.state_after is not None),
        key=lambda event: event.id,
    )
    if not snapshots:
        lines.append('empty [shape=plaintext, label="No receiver state recorded"];')
        return "\n".join([*lines, "}"])

    # 用一个表固定调用顺序，每行显示一次调用的前后状态。
    lines.append('states [shape=plain, label=<<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="5" CELLPADDING="8">')
    for event in snapshots:
        before = _state_fields(event.state_before)
        after = _state_fields(event.state_after)
        changed = sorted(field for field in before.keys() | after.keys() if before.get(field) != after.get(field)
                         or (field in before) != (field in after))
        title = escape(f"#{event.id} {event.symbol}")
        lines.append(f'<TR><TD COLSPAN="3" ALIGN="LEFT"><B>{title}</B></TD></TR>')
        lines.append("<TR>")
        for name, state, fields in (("before", event.state_before, before), ("after", event.state_after, after)):
            label = [name.capitalize()]
            if state is None:
                label.append("Snapshot not recorded")
            elif not changed:
                label.append("No recorded field changes")
            else:
                label.extend(
                    f"{_clip(key, 48)} = {_brief(fields[key]) if key in fields else '(not recorded)'}"
                    for key in changed[:STATE_FIELD_LIMIT]
                )
                if len(changed) > STATE_FIELD_LIMIT:
                    label.append(f"+{len(changed) - STATE_FIELD_LIMIT} fields")
            text = '<BR ALIGN="LEFT"/>'.join(escape(line) for line in label)
            fill = "#F6F7F9" if name == "before" else FILL
            lines.append(f'<TD BGCOLOR="{fill}" ALIGN="LEFT">{text}</TD>')
            if name == "before":
                lines.append(f'<TD>{escape(event.status)} &#8594;</TD>')
        lines.append("</TR>")
    lines.append("</TABLE>>];")
    return "\n".join([*lines, "}"])


def _state_fields(snapshot: dict | None) -> dict:
    """展开嵌套字段，使库存等内层对象的变化也能直接看到。"""
    fields = {}

    def visit(items: dict, prefix: str) -> None:
        for key, value in items.items():
            name = f"{prefix}{key}"
            if isinstance(value, dict) and value:
                if "fields" in value and "id" in value:
                    fields[f"{name} (object)"] = value["id"]
                    visit(value["fields"], f"{name}.")
                else:
                    visit(value, f"{name}.")
            else:
                fields[name] = value

    if snapshot:
        visit(snapshot.get("fields", {}), "")
    return fields


def _coverage_dot(graph: Subgraph) -> str:
    """区分执行行、未覆盖行，以及有证据的已执行或未执行分支。"""
    lines = [*_header(graph), 'rankdir=TB; nodesep=0.25; ranksep=0.35;']
    lines.append('node [shape=box, style="rounded,filled", margin="0.10,0.06"];')
    file = next((node.location.file for node in graph.nodes.values()), "")
    legend = f"{file}\nExecuted path (solid) | Uncovered branch (dashed)" if graph.has_line_arcs else (
        f"{file}\nLine hits only (transitions not recorded)"
    )
    lines.append(f'legend [shape=plaintext, style=solid, label={_quote(legend)}];')
    previous = "legend"
    for node_id, node in graph.nodes.items():
        fill = "#E7F4EA" if node.hits else "#F4F4F4"
        label = f"{node.label}  |  {node.hits} hits"
        lines.append(f'{_quote(node_id)} [label={_quote(label)}, fillcolor="{fill}"];')
        lines.append(f"{_quote(previous)} -> {_quote(node_id)} [style=invis];")
        previous = node_id
    for edge in graph.edges:
        color, style = ("#26744D", "solid") if edge.kind == "covered_path" else ("#9A4A39", "dashed")
        lines.append(f'{_quote(edge.source)} -> {_quote(edge.target)} [color="{color}", style={style}, constraint=false];')
    return "\n".join([*lines, "}"])


def _sequence_dot(graph: Subgraph) -> str:
    """绘制每个对象或模块的生命线，并按真实事件序号排调用和返回。"""
    notes = (
        "Top to bottom = execution order   |   Vertical dashed line = lifeline",
        "Solid arrow = call   |   Dashed arrow = return or exception   |   # = call ID",
    )
    lines = [*_header(graph, notes), "splines=line; outputorder=edgesfirst;"]
    if not graph.nodes:
        return "\n".join([*lines, 'empty [shape=plaintext, pos="0,0!", label="No recorded calls"];', "}"])

    lane_for = {node_id: node.label.rpartition(".")[0] or node.label for node_id, node in graph.nodes.items()}
    lanes = dict.fromkeys(lane_for.values())
    column_width = max(200, 7 * max(len(_clip(lane, 65)) for lane in lanes))
    x_by_lane = {lane: index * column_width for index, lane in enumerate(lanes)}
    parents = {edge.target: edge.source for edge in graph.edges}

    rows = []
    for node_id, node in graph.nodes.items():
        event = node.call.event
        method = node.label.rsplit(".", 1)[-1]
        args = ", ".join(f"{key}={_brief(value)}" for key, value in event.arguments.items() if key not in {"self", "cls"})
        label = f"#{event.id} {_clip(f'{method}({args})', 85)}"
        outcome = ""
        if event.status == "returned":
            outcome = f"return {_brief(event.return_value)}"
        elif event.status == "raised":
            outcome = f"raises {event.exception['type'] if event.exception else 'exception'}"
        if event.end_order is not None and outcome:
            rows.append((event.end_order, node_id, f"#{event.id} {outcome}", True))
        elif outcome:
            # 旧轨迹记录了结果，但没有返回事件的顺序。
            label += f" | {outcome}"
        rows.append((event.start_order or event.id, node_id, label, False))
    rows.sort(key=lambda row: row[0])

    for index, (lane, x) in enumerate(x_by_lane.items()):
        header = f"lane{index}"
        label = _quote(_clip(lane, 65))
        lines.append(
            f'{header} [shape=box, style="rounded,filled", fillcolor="{FILL}", pos="{x},24!", label={label}];'
        )
        lines.append(_point(f"end{index}", x, -len(rows) * TIMELINE_GAP - 16))
        lines.append(f'{header} -> end{index} [style=dashed, dir=none, color="#BAC6D2"];')

    for index, (_, node_id, label, returning) in enumerate(rows, 1):
        y = 10 - index * TIMELINE_GAP
        callee_x = x_by_lane[lane_for[node_id]]
        if node_id not in parents:
            lines.append(f'row{index} [shape=plaintext, pos="{callee_x},{y}!", label={_quote(label)}];')
            continue

        caller_x = x_by_lane[lane_for[parents[node_id]]]
        start_x, end_x = (callee_x, caller_x) if returning else (caller_x, callee_x)
        lines.extend(_message(index, start_x, end_x, y, label, returning))
    return "\n".join([*lines, "}"])


def _message(index: int, start: int, end: int, y: int, label: str, returning: bool) -> list[str]:
    """画调用箭头。调用发生在同一生命线时，用折线表示。"""
    tail, head = f"from{index}", f"to{index}"
    style = f'color="{MUTED if returning else BLUE}", style={"dashed" if returning else "solid"}'
    lines = [_point(tail, start, y)]
    if start == end:
        upper, lower = f"bend{index}a", f"bend{index}b"
        lines.extend([_point(upper, start + 28, y), _point(lower, end + 28, y - 12), _point(head, end, y - 12)])
        lines.append(f"{tail} -> {upper} -> {lower} [{style}, dir=none];")
        lines.append(f"{lower} -> {head} [{style}];")
        label_x = start + 28 + 3 * len(label)
    else:
        lines.extend([_point(head, end, y), f"{tail} -> {head} [{style}];"])
        label_x = (start + end) // 2
    lines.append(f'row{index} [shape=plaintext, pos="{label_x},{y + 12}!", label={_quote(label)}];')
    return lines


def _point(name: str, x: int, y: int) -> str:
    """为箭头提供一个不可见的固定端点。"""
    return f'{name} [shape=point, width=0.01, height=0.01, label="", style=invis, pos="{x},{y}!"];'


def _brief(value: object) -> str:
    """压缩图片里的值，完整参数和结果仍保存在子图数据里。"""
    return _clip(json.dumps(value, ensure_ascii=False), 35)


def _clip(text: str, limit: int) -> str:
    """缩短标签，防止一个很长的表达式拉宽整张图。"""
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _quote(text: str) -> str:
    """将源码中的文字作为 DOT 字符串，而不是绘图指令。"""
    return json.dumps(text, ensure_ascii=False)
