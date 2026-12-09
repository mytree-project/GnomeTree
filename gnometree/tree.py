"""Bounded generation layout, independent of GTK and persistence."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from itertools import combinations, pairwise, permutations, zip_longest

COLUMN_SPACING = 218
ROW_SPACING = 156
VISIBLE_GENERATIONS = 7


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

    def collect(first, last):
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
                if not first <= level <= last:
                    continue
                for other in neighbors(pid, delta):
                    if len(levels[level]) >= columns:
                        break
                    if other not in generation:
                        discover(other, pid, level)
        return levels, generation, discovered_by, branch

    radius = VISIBLE_GENERATIONS // 2
    levels, generation, discovered_by, branch = collect(-radius, radius)
    first, last = min(generation.values()), max(generation.values())
    # Lend unused rows to the other side when a branch reaches the edge of the view.
    if first == -radius and last < radius:
        levels, generation, discovered_by, branch = collect(last - VISIBLE_GENERATIONS + 1, last)
    elif last == radius and first > -radius:
        levels, generation, discovered_by, branch = collect(first, first + VISIBLE_GENERATIONS - 1)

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

    central_pair = tuple(sorted(central))

    def arrange_family(members):
        ordered = sorted(members, key=lambda p: (sex_key(p), person_key(p)))
        if len(ordered) <= 2:
            return ordered
        member_pairs = set(combinations(sorted(members), 2))
        marriages = spouses & member_pairs
        coparents = (layout_pairs & member_pairs) - marriages

        def score(order):
            adjacent = {tuple(sorted(pair)) for pair in pairwise(order)}
            return central_pair in adjacent, len(adjacent & marriages), len(adjacent & coparents)

        # A row contains at most seven people. Try the stable sex/name order first
        # and rearrange only if it can put more couples next to each other.
        return list(max(permutations(ordered), key=score))

    def family_blocks(ids):
        blocks = []
        for pid in sorted(ids, key=person_key):
            joined = [
                block for block in blocks if any(tuple(sorted((pid, p))) in layout_pairs for p in block)
            ]
            for block in joined:
                blocks.remove(block)
            members = [pid, *(p for block in joined for p in block)]
            blocks.append(members)
        return [arrange_family(block) for block in blocks]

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

    # Use the widest row as the target span. Extra space goes between families,
    # so a couple always uses the same spacing even in a sparse generation.
    span = (max(map(len, levels.values())) - 1) * COLUMN_SPACING
    center_blocks = family_blocks(levels[0])
    central_block = next(block for block in center_blocks if center in block)
    sides = [[], []]
    for block in center_blocks:
        if block is not central_block:
            sides[branch[block[0]]].append(block)
    blocks = order_sibling_blocks([*sides[0], central_block, *sides[1]])
    center_index = blocks.index(central_block)
    positions = row_positions(blocks)
    origin = sum(positions[pid] for pid in central) / len(central)
    left_gap = spread_gap(span / 2 - origin, center_index)
    right_gap = spread_gap(
        span / 2 - (positions[blocks[-1][-1]] - origin), len(blocks) - center_index - 1,
    )
    for index, block in enumerate(blocks):
        extra = (index - center_index) * (left_gap if index < center_index else right_gap)
        for pid in block:
            out.nodes[pid] = (positions[pid] - origin + extra, 0)

    for direction in (-1, 1):
        for level in sorted((level for level in levels if level * direction > 0), key=abs):
            if not levels[level]:
                continue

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

            blocks = family_blocks(levels[level])
            anchors = {block[0]: block_key(block) for block in blocks}
            blocks = order_sibling_blocks(sorted(blocks, key=lambda block: anchors[block[0]]))
            compact_span = (len(levels[level]) - 1) * COLUMN_SPACING
            positions = row_positions(blocks, spread_gap(span - compact_span, len(blocks) - 1))
            origin = positions[blocks[-1][-1]] / 2
            if len(blocks) == 1:
                # Align an isolated family with its relative in the next row.
                room = (span - compact_span) / 2
                origin -= max(-room, min(room, anchors[blocks[0][0]][0]))
            elif direction == -1:
                # Keep both ancestral sides near their own half without pushing
                # an unbalanced row far away from the rest of the tree.
                left = [positions[block[-1]] for block in blocks if anchors[block[0]][0] < 0]
                right = [positions[block[0]] for block in blocks if anchors[block[0]][0] > 0]
                if left and right and max(left) < min(right):
                    divide = (max(left) + min(right)) / 2
                    origin += max(-COLUMN_SPACING, min(COLUMN_SPACING, divide - origin))
            for pid, x in positions.items():
                out.nodes[pid] = (x - origin, level * ROW_SPACING)

    route_connections(out, graph, spouses, concealed)
    out.collapsed = active.intersection(out.nodes)
    return out


def spread_gap(extra_width, gaps):
    return max(0, extra_width) / gaps if gaps else 0


def row_positions(blocks, extra_gap=0):
    positions = {}
    x = 0
    for block in blocks:
        for pid in block:
            positions[pid] = x
            x += COLUMN_SPACING
        x += extra_gap
    return positions


def route_connections(scene, graph, spouses, concealed=frozenset()):
    nodes = scene.nodes
    junctions = {}
    rows = defaultdict(list)
    for pid, (_, y) in nodes.items():
        rows[y].append(pid)
    adjacent = {
        tuple(sorted(pair))
        for row in rows.values()
        for pair in pairwise(sorted(row, key=nodes.get))
    }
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
            if pair in adjacent:
                left, right = sorted((x, xx))
                scene.solid.append([(left + 90, y), (right - 90, y)])
                junctions[pair] = ((left + right) / 2, y)
            else:
                # A third partner or an uneven generation can preclude adjacent cards.
                rail = max(y, yy) + 58
                scene.solid.append(
                    [(x + 20, y + 38), (x + 20, rail), (xx + 20, rail), (xx + 20, yy + 38)]
                )
                junctions[pair] = ((x + xx) / 2 + 20, rail)

    families = defaultdict(list)
    for child, known in parents.items():
        known = sorted(known.intersection(nodes))
        if len(known) == 2 and nodes[known[0]][1] == nodes[known[1]][1]:
            families[tuple(known)].append(child)
            continue
        paired = set()
        for pair in combinations(known, 2):
            if pair in junctions:
                families[pair].append(child)
                paired.update(pair)
        for parent in known:
            if parent not in paired:
                families[(parent,)].append(child)

    corridors = defaultdict(list)
    for family, children in sorted(families.items()):
        if family in junctions:
            sources = (junctions[family],)
        else:
            sources = tuple((nodes[p][0] - 24, nodes[p][1] + 38) for p in family)
        targets = [(nodes[c][0], nodes[c][1] - 38) for c in children]
        xs = [x for x, _ in (*sources, *targets)]
        row = max(nodes[p][1] for p in family)
        corridors[row].append((sources, targets, min(xs), max(xs)))

    for row, routes in corridors.items():
        route_corridor(scene.solid, row, routes)


def route_corridor(lines, row, routes):
    def crossings(upper, lower):
        _, upper_targets, upper_left, upper_right = upper
        lower_sources, _, lower_left, lower_right = lower
        # An upper rail can meet another family's stems from above. A lower
        # rail can meet its drops to the children below.
        return (
            sum(upper_left <= x <= upper_right for x, _ in lower_sources)
            + sum(lower_left <= x <= lower_right for x, _ in upper_targets)
        )

    ordered = []
    for route in sorted(routes, key=lambda route: (route[2], route[3])):
        # Compare each possible vertical slot. Moving past an existing rail
        # changes only the crossings between that rail and the new one.
        cost = best_cost = 0
        slot = 0
        for index, other in enumerate(ordered, 1):
            cost += crossings(other, route) - crossings(route, other)
            if cost <= best_cost:
                slot, best_cost = index, cost
        ordered.insert(slot, route)

    placed = []
    for sources, targets, left, right in ordered:
        # Disjoint spans can reuse a rail, but intersecting spans must keep
        # the vertical order chosen above.
        lane = max(
            (previous + 1 for low, high, previous in placed if left <= high + 4 and low <= right + 4),
            default=0,
        )
        placed.append((left, right, lane))
        bus = row + 68 + 38 * lane / (lane + 3)
        for x, y in sources:
            lines.append([(x, y), (x, bus)])
        if left != right:
            lines.append([(left, bus), (right, bus)])
        for x, y in targets:
            lines.append([(x, bus), (x, y)])
