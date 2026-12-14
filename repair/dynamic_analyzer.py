"""跟踪当前线程实际执行的 Python 调用和源码行。"""

from __future__ import annotations

import dis
import inspect
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from itertools import islice
from pathlib import Path
from types import FrameType, GetSetDescriptorType


# 设置：限制单个值的快照大小，避免一个大对象撑满轨迹。
SNAPSHOT_DEPTH = 4
SNAPSHOT_ITEMS = 20
SNAPSHOT_STRING_LENGTH = 500


@dataclass
class Call:
    """一次实际调用。parent_id 指向上一层有记录的调用。"""

    id: int
    parent_id: int | None
    caller_line: int | None
    symbol: str
    file: str
    line: int
    arguments: dict
    state_before: dict | None
    state_after: dict | None = None
    return_value: object = None
    yields: list = field(default_factory=list)
    exception: dict | None = None
    status: str = "running"
    start_order: int | None = None
    end_order: int | None = None


class DynamicAnalyzer:
    """用 with 包住一次运行，结束后读取调用记录和覆盖行。"""

    def __init__(self, repository: str | Path) -> None:
        """指定要跟踪的仓库根目录。仓库之外的 Python 代码不收录。"""
        self.repository = Path(repository).resolve(strict=True)
        self.calls: list[Call] = []
        self.line_hits: dict[str, Counter[int]] = defaultdict(Counter)
        self.line_arcs: dict[str, set[tuple[int, int]]] = defaultdict(set)
        self._files: dict[str, str | None] = {}
        self._active: dict[FrameType, Call] = {}
        self._exceptions: dict[FrameType, tuple[int, dict]] = {}
        self._last_line: dict[FrameType, int] = {}

    def __enter__(self) -> DynamicAnalyzer:
        """启动一次跟踪并记住本线程原有的跟踪器。"""
        self.calls.clear()
        self.line_hits.clear()
        self.line_arcs.clear()
        self._order = 0
        self._previous_trace = sys.gettrace()
        sys.settrace(self._trace)
        return self

    def __exit__(self, *exc: object) -> None:
        """恢复原跟踪器，释放仍处于挂起状态的调用帧。"""
        sys.settrace(self._previous_trace)
        self._active.clear()
        self._exceptions.clear()
        self._last_line.clear()

    def as_dict(self) -> dict:
        """返回可直接写成 JSON 的调用记录和逐行执行次数。"""
        return {
            "calls": [asdict(call) for call in self.calls],
            "line_hits": {file: dict(sorted(hits.items())) for file, hits in sorted(self.line_hits.items())},
            "line_arcs": {file: sorted(arcs) for file, arcs in sorted(self.line_arcs.items())},
        }

    def _source_file(self, filename: str) -> str | None:
        """把执行文件映射到仓库相对路径，缓存判断结果。"""
        if filename not in self._files:
            path = Path(filename).resolve()
            self._files[filename] = (
                path.relative_to(self.repository).as_posix()
                if path.suffix == ".py" and self.repository in path.parents
                else None
            )
        return self._files[filename]

    def _trace(self, frame: FrameType, event: str, value: object):
        """接收 Python 的调用、行执行、异常和返回事件。"""
        file = self._source_file(frame.f_code.co_filename)
        if file is None:
            return None

        if event == "line":
            line = frame.f_lineno
            self.line_hits[file][line] += 1
            # 相邻执行行只在同一个调用帧里连边，避免串到被调函数。
            previous = self._last_line.get(frame)
            if previous is not None and previous != line:
                self.line_arcs[file].add((previous, line))
            self._last_line[frame] = line
        elif event == "call" and frame.f_code.co_flags & inspect.CO_OPTIMIZED:
            self._start_call(frame, file)
        elif event == "exception" and frame in self._active:
            error_type, error, _ = value
            self._exceptions[frame] = (
                frame.f_lasti,
                {"type": error_type.__name__, "arguments": _snapshot(error.args)},
            )
        elif event == "return":
            self._last_line.pop(frame, None)
            if frame in self._active:
                self._finish_call(frame, value)
        return self._trace

    def _start_call(self, frame: FrameType, file: str) -> None:
        """记录实参、调用前的对象状态和上层调用。"""
        if frame in self._active:
            # 生成器或协程恢复时仍是同一次调用。
            self._active[frame].status = "running"
            self._exceptions.pop(frame, None)
            return

        parent = frame.f_back
        while parent is not None and parent not in self._active:
            parent = parent.f_back
        arg_info = inspect.getargvalues(frame)
        names = arg_info.args + [name for name in (arg_info.varargs, arg_info.keywords) if name]
        self._order += 1
        call = Call(
            id=len(self.calls) + 1,
            parent_id=self._active[parent].id if parent else None,
            caller_line=parent.f_lineno if parent else None,
            symbol=_symbol(frame),
            file=file,
            line=frame.f_code.co_firstlineno,
            arguments={name: _snapshot(arg_info.locals[name]) for name in names},
            state_before=_receiver_state(frame),
            start_order=self._order,
        )
        self.calls.append(call)
        self._active[frame] = call

    def _finish_call(self, frame: FrameType, value: object) -> None:
        """记录返回值、未捕获异常或 yield，并保存当前对象状态。"""
        call = self._active[frame]
        call.state_after = _receiver_state(frame)
        # 跟踪器在 yield 和异常退出时也会收到 return 事件，用指令区分它们。
        opcode = dis.opname[frame.f_code.co_code[frame.f_lasti]]
        offset, exception = self._exceptions.pop(frame, (None, None))
        if opcode in {"YIELD_VALUE", "YIELD_FROM"} and offset != frame.f_lasti:
            call.status = "suspended"
            call.yields.append(_snapshot(value))
            return

        if opcode.startswith("RETURN_"):
            call.status = "returned"
            call.return_value = _snapshot(value)
        else:
            call.status = "raised"
            call.exception = exception
        # 入口和退出共用一个顺序号，让时序图还原实际先后。
        self._order += 1
        call.end_order = self._order
        del self._active[frame]


def _symbol(frame: FrameType) -> str:
    """生成可与静态索引关联的名称，另保留源码位置供后续匹配。"""
    code = frame.f_code
    name = getattr(code, "co_qualname", None)
    if name is None:
        name = code.co_name
        if "self" in frame.f_locals:
            name = f"{type(frame.f_locals['self']).__qualname__}.{name}"
    module = frame.f_globals.get("__name__", "__main__")
    return f"{module}.{name.replace('.<locals>.', '.')}"


def _receiver_state(frame: FrameType) -> dict | None:
    """采集实例方法中 self 的字段。普通函数没有接收者状态。"""
    return _object_snapshot(frame.f_locals["self"], SNAPSHOT_DEPTH) if "self" in frame.f_locals else None


def _snapshot(value: object, depth: int = SNAPSHOT_DEPTH) -> object:
    """复制可读的值，后续代码修改对象时不会污染之前的记录。"""
    kind = type(value)
    if value is None or kind in {bool, int, float}:
        return value
    if kind is str:
        return value[:SNAPSHOT_STRING_LENGTH]
    if isinstance(value, type):
        # 类方法的 cls 只记录类名，跳过实例字段描述符。
        module = type.__getattribute__(value, "__module__")
        name = type.__getattribute__(value, "__qualname__")
        return {"class": f"{module}.{name}"}
    if depth == 0:
        return {"type": kind.__name__}
    if kind in {list, tuple}:
        return [_snapshot(item, depth - 1) for item in islice(value, SNAPSHOT_ITEMS)]
    if kind is dict:
        entries = list(islice(value.items(), SNAPSHOT_ITEMS))
        if all(type(key) is str for key, _ in entries):
            return {key: _snapshot(item, depth - 1) for key, item in entries}
        return {"items": [[_snapshot(key, depth - 1), _snapshot(item, depth - 1)] for key, item in entries]}
    return _object_snapshot(value, depth)


def _object_snapshot(value: object, depth: int) -> dict:
    """只读普通实例字段，不执行对象自定义的 repr 或属性访问。"""
    kind = type(value)
    state = {"type": f"{kind.__module__}.{kind.__qualname__}", "id": id(value)}
    # ponytail: 先采集实例字典；需要 slots 对象时再加入成员描述符。
    descriptor = inspect.getattr_static(value, "__dict__", None)
    if isinstance(descriptor, GetSetDescriptorType):
        fields = descriptor.__get__(value, kind)
        state["fields"] = {
            name: _snapshot(item, depth - 1)
            for name, item in islice(fields.items(), SNAPSHOT_ITEMS)
        }
    return state
