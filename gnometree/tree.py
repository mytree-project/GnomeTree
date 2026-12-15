"""Bounded generation layout, independent of GTK and persistence."""

from bisect import bisect_right
from collections import defaultdict, deque
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cache
from itertools import combinations, islice, pairwise, permutations
from math import atan2, hypot, tau

COLUMN_SPACING = 218
ROW_SPACING = 156
INITIAL_VERTICAL_DEPTH = 3
CARDS_PER_ROW = 7
ANCESTORS, DESCENDANTS = -1, 1
HOURGLASS_COLUMN_SPACING = 270
HOURGLASS_ROW_SPACING = 120
INITIAL_HOURGLASS_DEPTH = 3
INITIAL_ROSETTE_DEPTH = 3
MAX_ROSETTE_DEPTH = 7
ROSETTE_RADIAL_START = 6
ROSETTE_CENTER_RADIUS = 88
ROSETTE_RING_WIDTH = 104
ROSETTE_RADIAL_RING_WIDTH = 248
ROSETTE_START_ANGLE = 0.0


@dataclass
class Navigation:
    center: int | None
    detail: int | None = None
    page: int = 0
    earlier: frozenset = frozenset()
    collapsed: frozenset = frozenset()
    revealed: tuple = ()
    hourglass_depths: dict = field(default_factory=dict)
    rosette_depth: int = INITIAL_ROSETTE_DEPTH
    descendant_rosette_depth: int = INITIAL_ROSETTE_DEPTH
    vertical_depth: int = INITIAL_VERTICAL_DEPTH
    chronological_rosette_depth: int = INITIAL_ROSETTE_DEPTH
    lifespan_revealed: tuple[int, ...] = ()

    def inspect(self, pid):
        self.detail = pid

    def focus(self, pid, more=False, visible=()):
        if self.center != pid:
            self.collapsed = frozenset()
            self.revealed = ()
            self.hourglass_depths.clear()
            self.rosette_depth = INITIAL_ROSETTE_DEPTH
            self.descendant_rosette_depth = INITIAL_ROSETTE_DEPTH
            self.vertical_depth = INITIAL_VERTICAL_DEPTH
            self.chronological_rosette_depth = INITIAL_ROSETTE_DEPTH
            self.lifespan_revealed = ()
        self.page = self.page + 1 if more and self.center == pid else 0
        self.center = pid
        self.earlier = frozenset(visible) if more else frozenset()

    def toggle_branch(self, pid):
        self.collapsed = self.collapsed ^ {pid}

    def show_family(self, pid, members):
        self.revealed += tuple((pid, member) for member in sorted(members))

    def hide_family(self, pid):
        self.revealed = tuple(pair for pair in self.revealed if pair[0] != pid)


@dataclass
class Layout:
    nodes: dict = field(default_factory=dict)
    solid: list = field(default_factory=list)
    siblings: list = field(default_factory=list)
    hidden: set = field(default_factory=set)
    collapsed: set = field(default_factory=set)
    branches: dict = field(default_factory=dict)
    hidden_siblings: dict = field(default_factory=dict)
    hidden_children: dict = field(default_factory=dict)

    def person_id(self, node):
        return node

    def focus_node(self, pid):
        return pid


@dataclass
class HourglassLayout(Layout):
    generations: dict = field(default_factory=dict)

    def person_id(self, node):
        return node[0]

    def focus_node(self, pid):
        return pid, 0


def rosette_ring_radius(depth):
    arc_rings = min(depth, ROSETTE_RADIAL_START - 1)
    radial_rings = depth - arc_rings
    return ROSETTE_CENTER_RADIUS + arc_rings * ROSETTE_RING_WIDTH + radial_rings * ROSETTE_RADIAL_RING_WIDTH


@dataclass(frozen=True)
class RosetteSector:
    # Angles are fractions of a full turn measured from ROSETTE_START_ANGLE.
    start: Fraction
    end: Fraction
    person: int | None
    branch: int = 0


@dataclass
class Rosette:
    center: int | None
    rings: tuple[tuple[RosetteSector, ...], ...] = ()
    can_expand: bool = False

    @property
    def radius(self):
        return rosette_ring_radius(len(self.rings))

    def person_at(self, x, y):
        distance = hypot(x, y)
        if distance < ROSETTE_CENTER_RADIUS:
            return self.center
        for generation, sectors in enumerate(self.rings, 1):
            if distance < rosette_ring_radius(generation):
                turn = ((atan2(y, x) - ROSETTE_START_ANGLE) % tau) / tau
                index = bisect_right(sectors, turn, key=lambda sector: sector.start) - 1
                return sectors[index].person
        return None


def ancestor_parent_slots(roles):
    slots = [None, None]
    other = []
    for parent, role in sorted(roles.items()):
        index = {"father": 0, "mother": 1}.get(role)
        if index is not None and slots[index] is None:
            slots[index] = parent
        else:
            other.append(parent)
    for index, parent in zip((i for i, occupant in enumerate(slots) if occupant is None), other):
        slots[index] = parent
    return slots


def layout_ancestor_rosette(parent_roles, center, depth=INITIAL_ROSETTE_DEPTH):
    if center is None:
        return Rosette(None)

    @cache
    def parent_slots(pid):
        return ancestor_parent_slots(parent_roles(pid))

    def next_ring(known):
        return {
            2 * slot + offset: parent
            for slot, person in known.items()
            for offset, parent in enumerate(parent_slots(person))
            if parent is not None
        }

    rings = []
    known = {0: center}
    depth = max(0, min(depth, MAX_ROSETTE_DEPTH))
    for generation in range(1, depth + 1):
        known = next_ring(known)
        count = 1 << generation
        rings.append(tuple(
            RosetteSector(Fraction(slot, count), Fraction(slot + 1, count), known.get(slot), int(slot >= count // 2))
            for slot in range(count)
        ))
    return Rosette(center, tuple(rings), depth < MAX_ROSETTE_DEPTH and bool(next_ring(known)))


def layout_descendant_rosette(graph, center, depth=INITIAL_ROSETTE_DEPTH, *, names=None, births=None):
    if center is None:
        return Rosette(None)
    names = names or {}
    births = births or {}

    @cache
    def children(pid):
        return sorted(
            {child for child, step in graph.get(pid, ()) if step == DESCENDANTS},
            key=lambda child: (births.get(child, float("inf")), names.get(child, ()), child),
        )

    def next_ring(sectors, first=False):
        result = []
        found = False
        for sector in sectors:
            offspring = children(sector.person) if sector.person is not None else ()
            if not offspring:
                result.append(RosetteSector(sector.start, sector.end, None, sector.branch))
                continue
            found = True
            width = (sector.end - sector.start) / len(offspring)
            for index, child in enumerate(offspring):
                result.append(RosetteSector(
                    sector.start + index * width, sector.start + (index + 1) * width, child,
                    index if first else sector.branch,
                ))
        return tuple(result) if found else ()

    rings = []
    sectors = next_ring((RosetteSector(Fraction(0), Fraction(1), center),), first=True)
    while sectors and len(rings) < depth:
        rings.append(sectors)
        sectors = next_ring(sectors)
    return Rosette(center, tuple(rings), bool(sectors))


def layout_hourglass(graph, center, depths=None, *, names=None):
    out = HourglassLayout()
    if center is None:
        return out
    depths = depths or {}
    names = names or {}
    out.nodes[center, 0] = (0, 0)

    def person_key(pid):
        return names.get(pid, ()), pid

    def next_generation(people, direction):
        links = defaultdict(list)
        for pid in people:
            relatives = (other for other, step in graph.get(pid, ()) if step == direction and other != center)
            for other in sorted(relatives, key=person_key):
                links[other].append(pid)
        return links

    for direction in (ANCESTORS, DESCENDANTS):
        columns = [{center: ()}]
        links = next_generation(columns[0], direction)
        while links and len(columns) <= depths.get(direction, INITIAL_HOURGLASS_DEPTH):
            columns.append(links)
            links = next_generation(links, direction)
        out.generations[direction] = len(columns) - 1, bool(links)

        if direction == ANCESTORS:
            rows = hourglass_ancestor_rows(columns, center)
        else:
            rows = [{center: 0}]
            for column in columns[1:]:
                anchors = {
                    pid: sum(rows[-1][source] for source in sources) / len(sources)
                    for pid, sources in column.items()
                }
                ordered = sorted(column, key=lambda pid: (anchors[pid], person_key(pid)))
                rows.append(space_hourglass_column(ordered, anchors))

        origin = rows[0][center]
        for depth, column in enumerate(columns[1:], 1):
            generation = depth * direction
            x = -generation * HOURGLASS_COLUMN_SPACING
            nearer_x = x + direction * HOURGLASS_COLUMN_SPACING
            start = nearer_x - direction * 90
            end = x + direction * 90
            # A relative reached through paths of different lengths has a card in each column.
            for pid, sources in column.items():
                y = rows[depth][pid] - origin
                out.nodes[pid, generation] = (x, y)
                for source in sources:
                    source_y = rows[depth - 1][source] - origin
                    out.solid.append([
                        (start, source_y), (start - direction * 12, source_y),
                        (end + direction * 12, y), (end, y),
                    ])
    return out


def hourglass_ancestor_rows(columns, center):
    parents = defaultdict(list)
    branches = defaultdict(list)
    for depth, column in enumerate(columns[1:], 1):
        for parent, children in column.items():
            for child in children:
                parents[child, depth - 1].append(parent)
            # A shared ancestor needs one slot. Every child still connects to that card.
            branches[children[0], depth - 1].append((parent, depth))

    slots = {}
    pending = [(center, 0)]
    while pending:
        node = pending.pop()
        if branch := branches.get(node):
            pending.extend(reversed(branch))
        else:
            # Reserve space where a line ends, even if other lines reach farther.
            slots[node] = len(slots) * HOURGLASS_ROW_SPACING

    rows = [{} for _ in columns]
    for depth in reversed(range(len(columns))):
        anchors = {}
        for pid in columns[depth]:
            heights = [rows[depth + 1][parent] for parent in parents[pid, depth]]
            anchors[pid] = sum(heights) / len(heights) if heights else slots[pid, depth]
        # Shared parents can give multiple children the same center, so keep their cards apart.
        rows[depth] = space_hourglass_column(sorted(anchors, key=anchors.get), anchors)
    return rows


def space_hourglass_column(ordered, anchors):
    return align_families(
        [(pid,) for pid in ordered], [anchors[pid] for pid in ordered], 0,
        spacing=HOURGLASS_ROW_SPACING,
    )


def lineal_relatives(graph, pid, directions=(-1, 1)):
    relatives = set()
    for direction in directions:
        seen = {pid}
        pending = [pid]
        while pending:
            for other, delta in graph.get(pending.pop(), ()):
                if delta == direction and other not in seen:
                    seen.add(other)
                    pending.append(other)
        relatives.update(seen - {pid})
    return relatives


def side_branches(graph, center, partners, generation, discovered_by):
    """Trace side branches only through cards selected for this view."""
    protected = {center, *partners} | lineal_relatives(graph, center)
    # Keep any intermediate cards needed to reach a protected relative.
    for person in protected.intersection(generation):
        while person in discovered_by:
            person = discovered_by[person]
            if person in protected:
                break
            protected.add(person)

    # A revealed sibling can be linked only through the card that opened
    # the group. Include that path even when the shared parent is hidden.
    links = defaultdict(set)
    for pid in generation:
        links[pid].update(other for other, _ in graph.get(pid, ()) if other in generation)
        if pid in discovered_by:
            links[discovered_by[pid]].add(pid)

    # Assign shared branches once. The center can fold all lateral cards,
    # other owners only the part leading away from the protected family.
    branches = defaultdict(set)
    remaining = generation.keys() - protected
    roots = protected.intersection(generation)
    for root in sorted(roots, key=lambda p: (p != center, abs(generation[p]), p)):
        queue = deque([root])
        paths = {root: (center,) if root == center else (center, root)}
        while queue:
            owner = queue.popleft()
            for member in sorted(links[owner] & remaining):
                remaining.remove(member)
                for ancestor in paths[owner]:
                    branches[ancestor].add(member)
                paths[member] = (*paths[owner], member)
                queue.append(member)
    return dict(branches)


def summarized_ancestor_siblings(graph, central, spouses):
    ancestors = set().union(*(lineal_relatives(graph, p, (-1,)) for p in central))
    owners = ancestors - set(central)
    if not owners:
        return set()
    descendants = set().union(*(lineal_relatives(graph, p, (1,)) for p in central))
    parents = {p for person in central for p, step in graph.get(person, ()) if step == -1}
    protected = ancestors | descendants | set(central)

    summarized = set()
    for person in owners:
        siblings = {
            child
            for parent, step in graph.get(person, ()) if step == -1
            for child, delta in graph.get(parent, ()) if delta == 1 and child not in protected
        }
        # Keep simple groups around the parents readable at a glance. Farther
        # up the tree, or when a branch has its own family, use a single marker.
        if siblings and (person not in parents or any(
            delta == 1 or (delta == 0 and tuple(sorted((sibling, other))) in spouses)
            for sibling in siblings for other, delta in graph.get(sibling, ())
        )):
            summarized.update(siblings)
    return summarized


@dataclass
class LocalFamily:
    levels: dict
    generation: dict
    discovered_by: dict
    branch: dict
    central: list
    concealed: set
    branches: dict


def select_local_family(
    graph, center, spouses, *, page=0, earlier=frozenset(), sexes=None, names=None,
    collapsed=frozenset(), revealed=(), depth=INITIAL_VERTICAL_DEPTH,
):
    """Select the bounded family fragment before positioning any cards."""
    summarized = set()
    sexes = sexes or {}
    names = names or {}
    columns = CARDS_PER_ROW

    def person_key(pid):
        return names.get(pid, ("", "")), pid

    def sex_key(pid):
        return {"male": 0, "female": 2}.get(sexes.get(pid), 1)

    def neighbors(pid, delta):
        options = sorted(
            (
                p for p, step in graph.get(pid, ())
                if step == delta and p not in summarized
            ),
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
    partners = [p for p in peers if tuple(sorted((center, p))) in spouses]
    central = [center, *partners[:1]]
    central.sort(key=lambda pid: (sex_key(pid), person_key(pid)))
    summarized = summarized_ancestor_siblings(graph, central, spouses).difference(partners)

    def collect(first, last):
        levels = defaultdict(list, {0: central.copy()})
        generation = dict.fromkeys(central, 0)
        discovered_by = {}
        branch = {pid: i for i, pid in enumerate(central)}
        queue = deque([center, *partners[:1]])

        def discover(other, pid, level):
            generation[other] = level
            levels[level].append(other)
            discovered_by[other] = pid
            branch[other] = branch[pid]
            queue.append(other)

        def add_neighbors(pid, delta):
            level = generation[pid] + delta
            if first <= level <= last:
                for other in neighbors(pid, delta):
                    if len(levels[level]) >= columns:
                        break
                    if other not in generation:
                        discover(other, pid, level)

        # Reserve space for the selected person's own lines before a
        # partner's family or siblings can fill a row.
        for direction, limit in ((-1, first), (1, last)):
            frontier = [center]
            for level in range(direction, limit + direction, direction):
                for pid in frontier:
                    add_neighbors(pid, direction)
                frontier = levels.get(level)
                if not frontier:
                    break
        for other in partners[1:]:
            if len(levels[0]) >= columns:
                break
            if other not in generation:
                discover(other, center, 0)

        while queue:
            pid = queue.popleft()
            for delta in (-1, 1, 0):
                add_neighbors(pid, delta)
        return levels, generation, discovered_by, branch

    levels, generation, discovered_by, branch = collect(-depth, depth)
    first, last = min(generation.values()), max(generation.values())
    # Lend unused rows to the other side when a branch reaches the edge of the view.
    if first == -depth and last < depth:
        levels, generation, discovered_by, branch = collect(last - 2 * depth, last)
    elif last == depth and first > -depth:
        levels, generation, discovered_by, branch = collect(first, first + 2 * depth)

    # Explicitly revealed relatives supplement the compact layout. Keep the
    # previously selected cards so a family can be expanded from either end.
    for anchor, member in revealed:
        if anchor not in generation or member in generation:
            continue
        relations = graph.get(anchor, ())
        if (member, 1) in relations:
            step = 1
        elif ((member, 0) in relations and tuple(sorted((anchor, member))) not in spouses) or any(
            delta == -1 and (member, 1) in graph.get(parent, ()) for parent, delta in relations
        ):
            step = 0
        else:
            continue
        level = generation[anchor] + step
        if step == 1 and not levels.get(level):
            level = next(
                (generation[p] for p, delta in sorted(relations) if delta == 1 and p in generation),
                level,
            )
        if level in levels and levels[level]:
            levels[level].append(member)
            generation[member] = level
            discovered_by[member] = anchor
            branch[member] = branch[anchor]

    # Collapse after selection so a freed slot cannot pull in a different
    # branch. Keep the original membership to reopen nested collapses.
    branches = side_branches(graph, center, partners, generation, discovered_by)
    concealed = set().union(*(branches[pid] for pid in collapsed if pid in branches))
    if concealed:
        for pid in concealed:
            del generation[pid]
        for level, members in levels.items():
            levels[level] = [pid for pid in members if pid not in concealed]
    return LocalFamily(levels, generation, discovered_by, branch, central, concealed, branches)


def layout(
    graph, center, width, height, page=0, earlier=frozenset(), spouses=frozenset(), *,
    sexes=None, names=None, births=None, collapsed=frozenset(), revealed=(), depth=INITIAL_VERTICAL_DEPTH,
):
    if center is None:
        return Layout()
    names, sexes, births = names or {}, sexes or {}, births or {}
    family = select_local_family(
        graph, center, spouses, page=page, earlier=earlier, sexes=sexes, names=names,
        collapsed=collapsed, revealed=revealed, depth=depth,
    )
    levels, generation = family.levels, family.generation
    central, branch, discovered_by = family.central, family.branch, family.discovered_by

    def person_key(pid):
        return names.get(pid, ("", "")), pid

    def sex_key(pid):
        return {"male": 0, "female": 2}.get(sexes.get(pid), 1)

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
        if len(ordered) > CARDS_PER_ROW:
            if len(central) == 2 and all(person in members for person in central):
                left, right = central
                ordered.remove(right)
                ordered.insert(ordered.index(left) + 1, right)
            return ordered
        member_pairs = set(combinations(sorted(members), 2))
        marriages = spouses & member_pairs
        coparents = (layout_pairs & member_pairs) - marriages

        def score(order):
            adjacent = {tuple(sorted(pair)) for pair in pairwise(order)}
            return central_pair in adjacent, len(adjacent & marriages), len(adjacent & coparents)

        # Try the stable sex/name order first and rearrange only if it can put
        # more couples next to each other.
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

    widest = max(map(len, levels.values()))

    def family_gap(level):
        # Sparse rows get some breathing room without inheriting the width of
        # a distant branch. Partners keep the same spacing in every row.
        return (widest - len(levels[level])) * 12

    center_blocks = family_blocks(levels[0])
    central_block = next(block for block in center_blocks if center in block)
    sides = [[], []]
    for block in center_blocks:
        if block is not central_block:
            sides[branch[block[0]]].append(block)
    initial = order_sibling_blocks([*sides[0], central_block, *sides[1]])
    outer = {
        level: family_blocks(levels[level])
        for level in sorted(levels, key=abs) if level and levels[level]
    }

    def block_anchor(nodes, block, level):
        direction = 1 if level > 0 else -1
        anchors = {
            p for pid in block for p, step in graph.get(pid, ())
            if step == -direction and generation.get(p) == level - direction
        }
        direct = bool(anchors)
        # Indirect connections order lateral relatives without pulling a
        # family with a direct connection out of alignment.
        if not anchors:
            for pid in block:
                while generation.get(pid) == level and pid in discovered_by:
                    pid = discovered_by[pid]
                if generation.get(pid) == level - direction:
                    anchors.add(pid)
        x = (
            sum(nodes[p][0] for p in sorted(anchors)) / len(anchors)
            if anchors else sum(nodes[central[branch[p]]][0] for p in block) / len(block)
        )
        return x, direct

    # Marker contents depend only on visibility, not on trial positions.
    markers = Layout()
    mark_hidden_families(markers, graph, parents_in_graph, spouses)

    def place(overrides):
        rows = {0: overrides.get(0, initial)}
        positions = row_positions(rows[0], family_gap(0))
        origin = sum(positions[pid] for pid in central) / len(central)
        scene = Layout(nodes={pid: (x - origin, 0) for pid, x in positions.items()})

        for level, families in outer.items():
            blocks = overrides.get(level, families)
            anchors = {block[0]: block_anchor(scene.nodes, block, level) for block in blocks}
            if level not in overrides:
                blocks = sorted(blocks, key=lambda block: (
                    anchors[block[0]][0],
                    sex_key(block[0]) if level < 0 else 0,
                    person_key(block[0]),
                ))
                blocks = order_sibling_blocks(blocks)
            rows[level] = blocks
            row_anchors = [anchors[block[0]] for block in blocks]
            has_direct = any(direct for _, direct in row_anchors)
            targets = [x if direct or not has_direct else None for x, direct in row_anchors]
            positions = align_families(blocks, targets, family_gap(level))
            for pid, x in positions.items():
                scene.nodes[pid] = (x, level * ROW_SPACING)

        scene.hidden_children = markers.hidden_children
        scene.hidden_siblings = markers.hidden_siblings
        crossings = route_connections(scene, graph, spouses, family.concealed)
        return scene, rows, crossings

    out = reduce_crossings(place)
    out.branches = family.branches
    out.collapsed = collapsed.intersection(out.nodes, out.branches)
    return out


def block_moves(blocks):
    """Move whole families or mirror a family without separating partners."""
    for distance in range(1, len(blocks)):
        for left in range(len(blocks) - distance):
            right = left + distance
            yield blocks[:left] + [blocks[right]] + blocks[left:right] + blocks[right + 1:]
            if distance > 1:
                yield blocks[:left] + blocks[left + 1:right + 1] + [blocks[left]] + blocks[right + 1:]
    for i, block in enumerate(blocks):
        if len(block) > 1:
            yield blocks[:i] + [block[::-1]] + blocks[i + 1:]


def reduce_crossings(place):
    """Reflow from the center and compare actual routes on both sides of each changed row."""
    def score(corridors):
        return sum(count for count, _ in corridors.values()), sum(span for _, span in corridors.values())

    overrides = {}
    scene, rows, crossings = place(overrides)
    # Bound work for rows enlarged by explicit reveals. The common case
    # with no intersections needs only the initial layout.
    for _ in range(CARDS_PER_ROW):
        if not crossings:
            break
        affected = {level for row in crossings for level in (row, row + 1) if level in rows}
        best = score(crossings)
        winner = None
        for level in sorted(affected, key=lambda n: (-abs(n), n)):
            for blocks in islice(block_moves(rows[level]), CARDS_PER_ROW ** 2):
                trial = {**overrides, level: blocks}
                candidate, order, counts = place(trial)
                if not counts:
                    return candidate
                cost = score(counts)
                if cost < best:
                    best = cost
                    winner = trial, candidate, order, counts
        if winner is None:
            break
        overrides, scene, rows, crossings = winner
    return scene


def mark_hidden_families(scene, graph, parents_in_graph, spouses):
    visible = parents_in_graph.keys()
    parents = set().union(*parents_in_graph.values())
    siblings = defaultdict(set)
    for parent in parents:
        children = {child for child, step in graph.get(parent, ()) if step == 1}
        shown = children & visible
        missing = children - visible
        if not shown or not missing:
            continue
        if parent in visible:
            scene.hidden_children[parent] = missing
        for child in shown:
            siblings[child].update(missing)
    for pid in visible:
        explicit = {
            other for other, delta in graph.get(pid, ())
            if delta == 0 and other not in visible and tuple(sorted((pid, other))) not in spouses
        }
        if explicit:
            siblings[pid].update(explicit)
    scene.hidden_siblings = dict(siblings)


def align_families(blocks, targets, extra_gap, *, spacing=COLUMN_SPACING):
    positions = row_positions(blocks, extra_gap, spacing=spacing)
    # Offsets from the compact row must be nondecreasing to keep cards apart.
    # When consecutive families would overlap, they share their average offset.
    runs = []
    for index, (block, target) in enumerate(zip(blocks, targets)):
        if target is None:
            continue
        middle = (positions[block[0]] + positions[block[-1]]) / 2
        runs.append((index, index, 1, target - middle))
        while len(runs) > 1:
            left_start, _, left_count, left_sum = runs[-2]
            _, right_end, right_count, right_sum = runs[-1]
            if left_sum / left_count <= right_sum / right_count:
                break
            runs[-2:] = [(left_start, right_end, left_count + right_count, left_sum + right_sum)]

    # Place unanchored families in the gaps. The base row already reserves
    # their width, so changing their offset cannot squeeze an anchored family.
    if not runs:
        return positions
    prev_end = -1
    prev_offset = runs[0][3] / runs[0][2]
    for start, end, count, total in runs:
        offset = total / count
        for index in range(prev_end + 1, start):
            fraction = (index - prev_end) / (start - prev_end)
            for pid in blocks[index]:
                positions[pid] += prev_offset + fraction * (offset - prev_offset)
        for block in blocks[start:end + 1]:
            for pid in block:
                positions[pid] += offset
        prev_end, prev_offset = end, offset
    for block in blocks[prev_end + 1:]:
        for pid in block:
            positions[pid] += prev_offset
    return positions


def row_positions(blocks, extra_gap=0, *, spacing=COLUMN_SPACING):
    positions = {}
    x = 0
    for block in blocks:
        for pid in block:
            positions[pid] = x
            x += spacing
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
                if (
                    other not in concealed
                    and other not in scene.hidden_children.get(pid, ())
                    and other not in scene.hidden_siblings.get(pid, ())
                ):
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
        targets = [(nodes[c][0], nodes[c][1] - 38) for c in children]
        if family in junctions:
            sources = (junctions[family],)
        elif len(family) == len(targets) == 1 and nodes[family[0]][0] == targets[0][0]:
            x, y = nodes[family[0]]
            sources = ((x, y + 38),)
        else:
            sources = tuple((nodes[p][0] - 24, nodes[p][1] + 38) for p in family)
        xs = [x for x, _ in (*sources, *targets)]
        row = max(nodes[p][1] for p in family)
        corridors[row].append((sources, targets, min(xs), max(xs)))

    crossings = {}
    for row, routes in corridors.items():
        count = route_corridor(scene.solid, row, routes)
        if count:
            span = sum(right - left for _, _, left, right in routes)
            crossings[row // ROW_SPACING] = count, span
    return crossings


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
    total = 0
    for route in sorted(routes, key=lambda route: (route[2], route[3])):
        # Compare each possible vertical slot. Moving past an existing rail
        # changes only the crossings between that rail and the new one.
        cost = best_cost = 0
        slot = 0
        for index, other in enumerate(ordered, 1):
            before = crossings(route, other)
            total += before
            cost += crossings(other, route) - before
            if cost <= best_cost:
                slot, best_cost = index, cost
        total += best_cost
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
    return total
