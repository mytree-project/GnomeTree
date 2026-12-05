"""Bounded generation layout, independent of GTK and persistence."""

from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass
class Navigation:
    center: int | None
    detail: int | None = None
    page: int = 0
    earlier: frozenset = frozenset()

    def inspect(self, pid):
        self.detail = pid

    def focus(self, pid, more=False, visible=()):
        self.page = self.page + 1 if more and self.center == pid else 0
        self.center = pid
        self.earlier = frozenset(visible) if more else frozenset()


@dataclass
class Layout:
    nodes: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    hidden: set = field(default_factory=set)


def layout(graph, center, width, height, page=0, earlier=frozenset()):
    out = Layout()
    if center is None:
        return out
    columns = max(2, min(7, int(width // 193)))
    depth = max(1, min(4, int(height // 215)))
    levels = defaultdict(list)
    levels[0].append(center)
    generation = {center: 0}
    queue = deque([center])
    while queue:
        pid = queue.popleft()
        for delta in (-1, 1, 0):
            options = sorted(p for p, step in graph.get(pid, ()) if step == delta)
            if pid == center and options:
                offset = page * max(1, columns - 1) % len(options)
                options = options[offset:] + options[:offset]
                # A new center can share children with the old one. Reveal its hidden neighbors first.
                options.sort(key=earlier.__contains__)
            level = generation[pid] + delta
            if abs(level) > depth:
                continue
            for other in options:
                if len(levels[level]) >= columns:
                    break
                if other not in generation:
                    generation[other] = level
                    levels[level].append(other)
                    queue.append(other)
    for level, ids in levels.items():
        for i, pid in enumerate(ids):
            out.nodes[pid] = ((i - (len(ids) - 1) / 2) * 198, level * 134)
    for pid in out.nodes:
        for other, delta in graph.get(pid, ()):
            if other not in out.nodes:
                out.hidden.add(pid)
            elif pid < other:
                out.edges.append((pid, other, delta))
    return out
