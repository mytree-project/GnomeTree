"""Bounded generation layout, independent of GTK and persistence."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from itertools import combinations, zip_longest

COLUMN_SPACING = 218


@dataclass
class Navigation:
    center: int | None
    detail: int | None = None
    page: int = 0
    earlier: frozenset = frozenset()
    collapsed: frozenset = frozenset()

    def inspect(self, pid):
        self.detail = pid

    def focus(self, pid, more=False, visible=()):
        self.page = self.page + 1 if more and self.center == pid else 0
        self.center = pid
        self.earlier = frozenset(visible) if more else frozenset()

    def toggle_branch(self, pid):
        self.collapsed = self.collapsed ^ {pid}


@dataclass
class Layout:
    nodes: dict = field(default_factory=dict)
    solid: list = field(default_factory=list)
    siblings: list = field(default_factory=list)
    hidden: set = field(default_factory=set)
    collapsed: set = field(default_factory=set)


def lineal_relatives(graph, pid):
    relatives = set()
    for direction in (-1, 1):
        seen = {pid}
        pending = [pid]
        while pending:
            for other, delta in graph.get(pending.pop(), ()):
                if delta == direction and other not in seen:
                    seen.add(other)
                    pending.append(other)
        relatives.update(seen - {pid})
    return relatives


def layout(
    graph, center, width, height, page=0, earlier=frozenset(), spouses=frozenset(), *,
    sexes=None, names=None, births=None, collapsed=frozenset(),
):
    out = Layout()
    if center is None:
        return out
    concealed = set()
    active = set()
    if collapsed:
        protected = lineal_relatives(graph, center) | {center}
        for pid in collapsed:
            relatives = lineal_relatives(graph, pid) - protected
            if relatives:
                active.add(pid)
                concealed.update(relatives)
    sexes = sexes or {}
    names = names or {}
    births = births or {}
    columns = max(2, min(7, int(width // 193)))
    depth = max(1, min(4, int(height // 215)))

    def person_key(pid):
        return names.get(pid, ("", "")), pid

    def sex_key(pid):
        return {"male": 0, "female": 2}.get(sexes.get(pid), 1)

    def neighbors(pid, delta):
        options = sorted(
            (p for p, step in graph.get(pid, ()) if step == delta and p not in concealed),
            key=person_key,
        )
        if pid == center and options:
            stride = 1 if delta == 0 else columns - 1
            offset = page * stride % len(options)
            options = options[offset:] + options[:offset]
            # A new center can share children with the old one. Reveal its hidden neighbors first.
            options.sort(key=earlier.__contains__)
        return options

    peers = neighbors(center, 0)
    # While paging a two-card row, a sibling must be able to take the partner's slot.
    if columns == 2 and (page or earlier):
        peers = peers[:1]
    partner = next((p for p in peers if tuple(sorted((center, p))) in spouses), None)
    central = [center]
    if partner is not None:
        central.append(partner)
        central.sort(key=lambda pid: (sex_key(pid), person_key(pid)))

    levels = defaultdict(list, {0: central.copy()})
    generation = dict.fromkeys(central, 0)
    discovered_by = {}
    branch = {pid: i for i, pid in enumerate(central)}
    queue = deque([center] if partner is None else [center, partner])

    def discover(other, pid, level):
        generation[other] = level
        levels[level].append(other)
        discovered_by[other] = pid
        branch[other] = branch[pid]
        queue.append(other)

    if partner is not None:
        # Give both sides space for their parents when the row can only fit a few cards.
        for parents in zip_longest(*(neighbors(pid, -1) for pid in central)):
            for parent, child in zip(parents, central):
                if parent is not None and parent not in generation and len(levels[-1]) < columns:
                    discover(parent, child, -1)

    while queue:
        pid = queue.popleft()
        for delta in (-1, 1, 0):
            level = generation[pid] + delta
            if abs(level) > depth:
                continue
            for other in neighbors(pid, delta):
                if len(levels[level]) >= columns:
                    break
                if other not in generation:
                    discover(other, pid, level)

    parents_in_graph = {
        pid: {other for other, delta in graph.get(pid, ()) if delta == -1}
        for pid in generation
    }
    # A child's two parents also form a pair for positioning their siblings.
    # Marriage lines still use only recorded spouses.
    layout_pairs = set(spouses)
    for parents in parents_in_graph.values():
        if len(parents) == 2:
            layout_pairs.add(tuple(sorted(parents)))

    def family_blocks(ids):
        blocks = []
        for pid in sorted(ids, key=person_key):
            joined = [
                block for block in blocks if any(tuple(sorted((pid, p))) in layout_pairs for p in block)
            ]
            for block in joined:
                blocks.remove(block)
            members = [pid, *(p for block in joined for p in block)]
            blocks.append(sorted(members, key=lambda p: (sex_key(p), person_key(p))))
        return blocks

    def is_sibling(person, other):
        return (
            not parents_in_graph[person].isdisjoint(parents_in_graph[other])
            or ((other, 0) in graph.get(person, ()) and tuple(sorted((person, other))) not in spouses)
        )

    def order_sibling_blocks(blocks):
        predecessors = [set() for _ in blocks]
        age_predecessors = [set() for _ in blocks]
        for index, block in enumerate(blocks):
            couples = [
                (left, right) for left, right in combinations(block, 2)
                if tuple(sorted((left, right))) in layout_pairs
            ]
            for left, right in couples:
                left_blocks, right_blocks = {}, {}
                for other_index, others in enumerate(blocks):
                    if other_index == index:
                        continue
                    left_siblings = [person for person in others if is_sibling(left, person)]
                    right_siblings = [person for person in others if is_sibling(right, person)]
                    if left_siblings and not right_siblings:
                        predecessors[index].add(other_index)
                        left_blocks[other_index] = max(births.get(person, 0) for person in left_siblings)
                    if right_siblings and not left_siblings:
                        predecessors[other_index].add(index)
                        right_blocks[other_index] = max(births.get(person, 0) for person in right_siblings)
                for siblings in (left_blocks, right_blocks):
                    # Equal or missing dates keep the existing order within their group.
                    ordered = sorted(siblings, key=lambda i: (-siblings[i], i))
                    for younger, older in zip(ordered, ordered[1:]):
                        age_predecessors[older].add(younger)

        pending = list(range(len(blocks)))
        ordered = []
        while pending:
            ready = [i for i in pending if predecessors[i].isdisjoint(pending)]
            # Keep the side constraints ahead of age when several families overlap.
            index = next(
                (i for i in ready if age_predecessors[i].isdisjoint(pending)),
                ready[0] if ready else pending[0],
            )
            pending.remove(index)
            ordered.append(blocks[index])
        return ordered

    # Keep the selected pair centered even when the visible branches differ in size.
    sides = [[], []]
    for block in family_blocks(set(levels[0]) - set(central)):
        side = branch[block[0]]
        for i, pid in enumerate(central):
            if any(tuple(sorted((pid, p))) in spouses for p in block):
                side = 1 - i if len(central) == 2 else int(sex_key(pid) != 2)
                break
        sides[side].append(block)
    blocks = order_sibling_blocks([*sides[0], central, *sides[1]])
    center_index = blocks.index(central)
    row = [pid for block in blocks for pid in block]
    origin = sum(map(len, blocks[:center_index])) + (len(central) - 1) / 2
    for i, pid in enumerate(row):
        out.nodes[pid] = ((i - origin) * COLUMN_SPACING, 0)

    for direction in (-1, 1):
        for distance in range(1, depth + 1):
            level = distance * direction

            def block_key(block):
                # Follow connections toward the center. A spouse or sibling with no direct
                # connection to that row can use the relative through whom it was reached.
                anchors = {
                    p for pid in block for p, _ in graph.get(pid, ())
                    if generation.get(p) == level - direction
                }
                if not anchors:
                    for pid in block:
                        while generation[pid] == level and pid in discovered_by:
                            pid = discovered_by[pid]
                        if generation[pid] == level - direction:
                            anchors.add(pid)
                x = (
                    sum(out.nodes[p][0] for p in anchors) / len(anchors)
                    if anchors else sum(out.nodes[central[branch[p]]][0] for p in block) / len(block)
                )
                return x, sex_key(block[0]) if direction == -1 else 0, person_key(block[0])

            blocks = [(block_key(block), block) for block in family_blocks(levels.get(level, ()))]
            blocks.sort()
            row = [pid for block in order_sibling_blocks([block for _, block in blocks]) for pid in block]
            origin = (len(row) - 1) / 2
            if direction == -1:
                # Reserve the space on either side of the central axis for the corresponding
                # family, including rows where only one side has recorded ancestors.
                left = sum(len(block) for (x, _, _), block in blocks if x < 0)
                shared = sum(len(block) for (x, _, _), block in blocks if x == 0)
                origin = left + (shared - 1) / 2
            for i, pid in enumerate(row):
                out.nodes[pid] = ((i - origin) * COLUMN_SPACING, level * 156)

    route_connections(out, graph, spouses, concealed)
    out.collapsed = active.intersection(out.nodes)
    return out


def route_connections(scene, graph, spouses, concealed=frozenset()):
    nodes = scene.nodes
    junctions = {}
    parents = {
        pid: {other for other, delta in graph.get(pid, ()) if delta == -1}
        for pid in nodes
    }
    for pid, (x, y) in nodes.items():
        for other, delta in sorted(graph.get(pid, ())):
            if other not in nodes:
                if other not in concealed:
                    scene.hidden.add(pid)
                continue
            if delta or pid >= other:
                continue
            xx, yy = nodes[other]
            pair = (pid, other)
            if pair not in spouses:
                if parents[pid].isdisjoint(parents[other]):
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
    for child, all_parents in parents.items():
        known = all_parents.intersection(nodes)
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
            x -= 24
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
