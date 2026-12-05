"""Bounded generation layout, independent of GTK and persistence."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from itertools import combinations

COLUMN_SPACING = 218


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
    solid: list = field(default_factory=list)
    siblings: list = field(default_factory=list)
    hidden: set = field(default_factory=set)


def layout(graph, center, width, height, page=0, earlier=frozenset(), spouses=frozenset()):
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
    for level, ids in sorted(levels.items()):
        for i, pid in enumerate(order_row(ids, spouses)):
            out.nodes[pid] = ((i - (len(ids) - 1) / 2) * COLUMN_SPACING, level * 156)
    route_connections(out, graph, spouses)
    return out


def order_row(ids, spouses):
    """Keep partners together, including a person with a partner on either side."""
    blocks = [[p] for p in ids]
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if tuple(sorted((a, b))) not in spouses:
                continue
            left = next((v for v in blocks if a in (v[0], v[-1])), None)
            right = next((v for v in blocks if b in (v[0], v[-1])), None)
            if left is None or right is None or left is right:
                continue
            if left[0] == a:
                left.reverse()
            if right[-1] == b:
                right.reverse()
            left.extend(right)
            blocks.remove(right)
    return [p for block in blocks for p in block]


def route_connections(scene, graph, spouses):
    nodes = scene.nodes
    junctions = {}
    parents = defaultdict(set)
    for pid, (x, y) in nodes.items():
        for other, delta in sorted(graph.get(pid, ())):
            if other not in nodes:
                scene.hidden.add(pid)
                continue
            if delta == -1:
                parents[pid].add(other)
            if delta or pid >= other:
                continue
            xx, yy = nodes[other]
            pair = (pid, other)
            if pair not in spouses:
                scene.siblings.append([(x, y - 38), (x, y - 48), (xx, yy - 48), (xx, yy - 38)])
                continue
            if y == yy and abs(x - xx) == COLUMN_SPACING:
                left, right = sorted((x, xx))
                scene.solid.append([(left + 90, y), (right - 90, y)])
                junctions[pair] = ((left + right) / 2, y)
            else:
                # A third partner or an uneven generation can preclude adjacent cards.
                rail = max(y, yy) + 46
                scene.solid.append(
                    [(x + 20, y + 38), (x + 20, rail), (xx + 20, rail), (xx + 20, yy + 38)]
                )
                junctions[pair] = ((x + xx) / 2 + 20, rail)

    families = defaultdict(list)
    for child, known in parents.items():
        paired = set()
        for pair in combinations(sorted(known), 2):
            if pair in junctions:
                families[pair].append(child)
                paired.update(pair)
        for parent in known - paired:
            families[(parent,)].append(child)

    # Disjoint families can share a height. Overlapping spans get separate horizontal rails.
    lanes = defaultdict(list)
    for family, children in sorted(families.items()):
        if len(family) == 2:
            x, y = junctions[family]
        else:
            x, y = nodes[family[0]]
            x -= 24  # Leave the central hidden-branch marker free.
            y += 38
        targets = [nodes[c] for c in children]
        low = min([x, *(cx for cx, _ in targets)])
        high = max([x, *(cx for cx, _ in targets)])
        row = max(nodes[p][1] for p in family)
        tracks = lanes[row]
        for lane, spans in enumerate(tracks):
            if all(high + 4 < left or right + 4 < low for left, right in spans):
                break
        else:
            lane = len(tracks)
            tracks.append([])
        tracks[lane].append((low, high))
        bus = row + 68 + 38 * lane / (lane + 3)
        scene.solid.append([(x, y), (x, bus)])
        if low != high:
            scene.solid.append([(low, bus), (high, bus)])
        for cx, cy in targets:
            scene.solid.append([(cx, bus), (cx, cy - 38)])
