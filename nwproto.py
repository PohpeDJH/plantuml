"""
Prototype of the proposed nwdiag pipeline: declarative model -> unit-free layout
-> text geometry -> UTXT/ATXT rendering.  Scratch code, not for the repository:
it only exists to check the algorithms on the Vega examples and to produce the
mockups of the design note.
"""
import re
import sys
from collections import OrderedDict

# --------------------------------------------------------------------------
# 1. Parsing into a declarative model (order of statements only gives the
#    order of the slots and of the nodes, never the meaning of a statement)
# --------------------------------------------------------------------------


class Node:
    def __init__(self, name):
        self.name = name
        self.desc = name
        self.shape = "rectangle"
        self.address = None   # declared outside any network

    def label_lines(self):
        s = re.sub(r"<[$&][^>]*>", "", self.desc)   # sprites are dropped in text
        lines = [l.strip() for l in s.replace("\\n", "\n").split("\n")]
        return [l for l in lines if l] or [self.name]


class Slot:
    """A network bus, visible, or the hidden bus of a peer link a -- b."""

    def __init__(self, index, name, visible, peer=None):
        self.index = index
        self.name = name
        self.visible = visible
        self.peer = peer          # (upper, lower) for a peer link
        self.address = None
        self.full = False
        self.members = OrderedDict()   # node name -> address (may be None)
        self.desc = None

    def label_lines(self):
        out = [self.desc or self.name] if (self.desc or self.name) else []
        if self.address:
            out.append(self.address)
        return out


class Group:
    def __init__(self, name):
        self.name = name
        self.desc = None
        self.members = []


class Model:
    def __init__(self):
        self.nodes = OrderedDict()
        self.slots = []
        self.groups = []

    def node(self, name):
        if name not in self.nodes:
            self.nodes[name] = Node(name)
        return self.nodes[name]


ATTR = re.compile(r'\s*(\w+)\s*=\s*("([^"]*)"|[^\s,\]]+)')


def attrs(s):
    out = {}
    for m in ATTR.finditer(s or ""):
        out[m.group(1)] = m.group(3) if m.group(3) is not None else m.group(2)
    return out


def parse(text):
    m = Model()
    stack = []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line.startswith("'") or line.startswith("//") or line.startswith("@") \
                or line.startswith("!") or line.startswith("title") or line.startswith("header") \
                or line.startswith("footer") or line.startswith("caption"):
            continue
        if line.startswith("hide ") or line == "legend" or line == "end legend":
            stack.append("legend") if line == "legend" else (stack.pop() if line == "end legend" else None)
            continue
        if stack and stack[-1] == "legend":
            continue
        if line.startswith("<style>"):
            stack.append("style")
            continue
        if stack and stack[-1] == "style":
            if line.startswith("</style>"):
                stack.pop()
            continue
        if re.match(r"^(nwdiag\s*)?\{$", line):
            stack.append("root")
            continue
        mm = re.match(r"^network\s*([-.\w]*)\s*\{$", line)
        if mm:
            s = Slot(len(m.slots), mm.group(1), True)
            m.slots.append(s)
            stack.append(s)
            continue
        mm = re.match(r"^group\s*(\w*)\s*\{$", line)
        if mm:
            g = Group(mm.group(1))
            m.groups.append(g)
            stack.append(g)
            continue
        if line == "}":
            stack.pop()
            continue
        mm = re.match(r"^(address|color|description|width)\s*=\s*\"?([^\"]*)\"?\s*;?$", line)
        if mm:
            key, val = mm.group(1), mm.group(2)
            top = stack[-1] if stack else None
            if isinstance(top, Slot):
                if key == "address":
                    top.address = val
                elif key == "width":
                    top.full = val == "full"
                elif key == "description":
                    top.desc = val
            elif isinstance(top, Group) and key == "description":
                top.desc = val
            continue
        mm = re.match(r"^([-.\w]+)\s*--\s*([-.\w]+)\s*;?$", line)
        if mm:
            a, b = m.node(mm.group(1)), m.node(mm.group(2))
            s = Slot(len(m.slots), "", False, (a.name, b.name))
            s.members[a.name] = None
            s.members[b.name] = None
            m.slots.append(s)
            continue
        mm = re.match(r"^([-.\w]+)\s*(\[(.*)\])?\s*;?$", line)
        if mm:
            n = m.node(mm.group(1))
            a = attrs(mm.group(3))
            if "description" in a:
                n.desc = a["description"]
            if "shape" in a:
                n.shape = a["shape"]
            net = next((x for x in reversed(stack) if isinstance(x, Slot)), None)
            grp = next((x for x in reversed(stack) if isinstance(x, Group)), None)
            if grp is not None and n.name not in grp.members:
                grp.members.append(n.name)
            if net is not None:
                old = net.members.get(n.name)
                net.members[n.name] = a.get("address", old)
            elif "address" in a:
                n.address = a["address"]
            continue
        raise ValueError("cannot parse: " + line)
    return m


# --------------------------------------------------------------------------
# 2. Layout, unit-free: a level for every bus and every node, a column for
#    every node.  Levels are integers: bus of slot i at 2i+1, nodes below it
#    at 2i+2, the upper end of a peer link above its bus at 2i.
# --------------------------------------------------------------------------


class Layout:
    def __init__(self, model, heuristic="new", alternate=False):
        self.alternate = alternate
        self.m = model
        self.level = {}      # node -> level
        self.bus = {}        # slot index -> level
        self.top = {}        # node -> slot it hangs from (None when standalone)
        self.col = {}
        self.heuristic = heuristic
        self.do_levels()
        self.do_columns()

    def do_levels(self):
        for s in self.m.slots:
            self.bus[s.index] = 2 * s.index + 1
        for s in self.m.slots:
            if s.peer:
                up, low = s.peer
                if up not in self.level:
                    self.level[up] = self.bus[s.index] - 1
                    self.top[up] = None
                if low not in self.level:
                    self.level[low] = self.bus[s.index] + 1
                    self.top[low] = s.index
            else:
                for n in s.members:
                    if n not in self.level:
                        self.level[n] = self.bus[s.index] + 1
                        self.top[n] = s.index
        if self.alternate:
            # "alternate" arrangement (#2038): every other leaf of a network goes above its bus
            for s in self.m.slots:
                if s.peer or not s.visible:
                    continue
                k = 0
                for n in s.members:
                    leaf = self.top.get(n) == s.index and len(self.slots_of(n)) == 1
                    if leaf:
                        if k % 2 == 1:
                            self.level[n] = self.bus[s.index] - 1
                        k += 1
        for n in self.m.nodes:              # attached to nothing
            if n not in self.level:
                self.level[n] = 0
                self.top[n] = None
        # compaction: drop the levels nobody uses, keep the order
        used = sorted(set(self.level.values()) | set(self.bus.values()))
        remap = {v: i for i, v in enumerate(used)}
        self.level = {k: remap[v] for k, v in self.level.items()}
        self.bus = {k: remap[v] for k, v in self.bus.items()}

    def slots_of(self, n):
        return [s for s in self.m.slots if n in s.members]

    def span(self, n):
        lv = [self.level[n]] + [self.bus[s.index] for s in self.slots_of(n)]
        return min(lv), max(lv)

    def group_of(self, n):
        for g in self.m.groups:
            if n in g.members:
                return g
        return None

    # ---- column assignment --------------------------------------------
    def do_columns(self):
        occupied = {}   # col -> list of (lo, hi)

        buses = set(self.bus.values())

        def free(c, lo, hi):
            # two spans may share a column when one ends on the bus where the other starts
            return all(hi < a or lo > b or (hi == a and a in buses) or (lo == b and b in buses)
                       for (a, b) in occupied.get(c, []))

        def take(c, lo, hi):
            occupied.setdefault(c, []).append((lo, hi))

        # A block is a group (its members, contiguous) or a single node.
        # Peer lower ends stay in the column of their upper end, when free.
        blocks, seen = [], set()
        # declaration order of the first attachment (a slot, in slot order), as NPlayField does
        order = []
        for sl in self.m.slots:
            for n in ([sl.peer[0], sl.peer[1]] if sl.peer else list(sl.members)):
                if n not in order:
                    order.append(n)
        order += [n for n in self.m.nodes if n not in order]
        for n in order:
            if n in seen:
                continue
            g = self.group_of(n)
            members = list(g.members) if g else [n]
            blocks.append(members)
            seen.update(members)

        def first_level(b):
            return min(self.level[x] for x in b)

        if self.heuristic == "new":
            # top to bottom; within a level, the bars that go deepest first
            def depth(b):
                return max([self.bus[sl.index] for x in b for sl in self.slots_of(x)] + [0])
            blocks.sort(key=lambda b: (first_level(b), -depth(b)))

        def anchor(b):
            # preferred column: the attachments already placed on the bus the block hangs from
            cols = []
            for x in b:
                t = self.top[x]
                if t is None:
                    continue
                s = self.m.slots[t]
                if s.peer and s.peer[0] in self.col:
                    return self.col[s.peer[0]]
                cols += [self.col[y] for y in s.members if y in self.col]
            return min(cols) if cols else 0

        for b in blocks:
            spans = [self.span(x) for x in b]
            # inside a block (a group), the members are packed by a local tetris:
            # they may stack in one column when their spans allow it
            local, loc_occ = [], {}
            for (lo, hi) in spans:
                c = 0
                while not all(hi < a or lo > bb or (hi == a and a in buses) or (lo == bb and bb in buses)
                              for (a, bb) in loc_occ.get(c, [])):
                    c += 1
                loc_occ.setdefault(c, []).append((lo, hi))
                local.append(c)
            if self.heuristic == "old":
                candidates = range(0, 200)
            else:
                a = anchor(b)
                # rightwards first (reading order), then leftwards
                candidates = [a + k for k in range(0, 100)] + [a - k for k in range(1, 50)]
            width = max(local) + 1
            for x0 in candidates:
                if x0 < -50:
                    continue
                # a group is a rectangle: no other node inside its columns and levels
                glo = min(lo for lo, hi in spans)
                ghi = max(hi for lo, hi in spans)
                if len(b) > 1 and not all(free(x0 + k, glo, ghi) for k in range(width)):
                    continue
                if all(free(x0 + c, lo, hi) for c, (lo, hi) in zip(local, spans)):
                    for x, c, (lo, hi) in zip(b, local, spans):
                        self.col[x] = x0 + c
                        if len(b) == 1:
                            take(x0 + c, lo, hi)
                    if len(b) > 1:      # the whole rectangle of the group is reserved
                        for k in range(width):
                            take(x0 + k, glo, ghi)
                    break
        shift = min(self.col.values()) if self.col else 0
        self.col = {k: v - shift for k, v in self.col.items()}

    def crossings(self):
        """(node line, visible bus) pairs where a line goes through a bus it does not join."""
        out = 0
        for n in self.m.nodes:
            lo, hi = self.span(n)
            c = self.col[n]
            mine = {s.index for s in self.slots_of(n)}
            for s in self.m.slots:
                if not s.visible or s.index in mine:
                    continue
                bl = self.bus[s.index]
                if lo < bl < hi:
                    cols = [self.col[y] for y in s.members]
                    if (s.full) or (min(cols) <= c <= max(cols)):
                        out += 1
        return out

    def width(self):
        return max(self.col.values()) + 1 if self.col else 0


# --------------------------------------------------------------------------
# 3. Text geometry and rendering
# --------------------------------------------------------------------------

U = dict(bus="═", tee_dn="╤", tee_up="╧", tee_both="╪", v="│", h="─",
         tl="┌", tr="┐", bl="└", br="┘", box_up="┴", box_dn="┬",
         rtl="╭", rtr="╮", rbl="╰", rbr="╯",
         gh="┄", gv="┆", gtl="┌", gtr="┐", gbl="└", gbr="┘")
A = dict(bus="=", tee_dn="+", tee_up="+", tee_both="+", v="|", h="-",
         tl=",", tr=".", bl="`", br="'", box_up="+", box_dn="+",
         rtl="(", rtr=")", rbl="(", rbr=")",
         gh=".", gv=":", gtl=".", gtr=".", gbl="'", gbr="'")

ROUNDED = {"cloud", "usecase", "storage", "database", "person", "actor"}


class Canvas:
    def __init__(self):
        self.rows = {}

    def put(self, x, y, c):
        self.rows.setdefault(y, {})[x] = c

    def get(self, x, y):
        return self.rows.get(y, {}).get(x, " ")

    def text(self, x, y, s):
        for i, c in enumerate(s):
            self.put(x + i, y, c)

    def lines(self):
        if not self.rows:
            return []
        y0, y1 = min(self.rows), max(self.rows)
        x0 = min(min(r) for r in self.rows.values() if r)
        out = []
        for y in range(y0, y1 + 1):
            r = self.rows.get(y, {})
            s = "".join(r.get(x, " ") for x in range(x0, (max(r) + 1) if r else x0))
            out.append(s.rstrip())
        return out


def render(model, layout, unicode=True):
    g = U if unicode else A
    L = layout
    nodes = model.nodes

    # --- column widths: the box, and the addresses written beside the line
    def addr_lines(a):
        return [x.strip() for x in a.split(",")] if a else []

    ncols = L.width()
    left = [1] * ncols      # room left of the line of the column
    right = [1] * ncols     # room right of it (the addresses are written there)
    for n, node in nodes.items():
        c = L.col[n]
        boxw = max(len(l) for l in node.label_lines()) + 2
        aw = 0
        for s in L.slots_of(n):
            for l in addr_lines(s.members[n] or node.address):
                aw = max(aw, len(l))
        left[c] = max(left[c], boxw // 2)
        right[c] = max(right[c], boxw - boxw // 2, aw + 2)
    colw = [l + r for l, r in zip(left, right)]
    gutter = 0
    for s in model.slots:
        if s.visible:
            for l in s.label_lines():
                gutter = max(gutter, len(l) + 1)
    group_cols = {}
    for gi, gr in enumerate(model.groups):
        for n in gr.members:
            if n in L.col:
                group_cols[L.col[n]] = gi
    # a group is at least as wide as its label
    for gr in model.groups:
        mem = [n for n in gr.members if n in L.col]
        if not gr.desc or not mem:
            continue
        c0 = min(L.col[n] for n in mem)
        c1 = max(L.col[n] for n in mem)
        lab = len(re.sub(r"<[$&][^>]*>", "", gr.desc).strip()) + 6
        have = sum(left[c] + right[c] for c in range(c0, c1 + 1)) + 3 * (c1 - c0) + 3
        if have < lab:
            right[c1] += lab - have
    colw = [l + r for l, r in zip(left, right)]
    colx = []
    x = gutter + (4 if model.groups else 2)
    for c, w in enumerate(colw):
        colx.append(x)
        nxt = c + 1
        different = group_cols.get(c) != group_cols.get(nxt) and (c in group_cols or nxt in group_cols)
        x += w + (6 if different else 3)
    xmid = {n: colx[L.col[n]] + left[L.col[n]] for n in nodes}

    # --- level heights: a bus is one line; a node level is the boxes plus the
    #     address lines written above and below them
    nlev = max(list(L.level.values()) + list(L.bus.values())) + 1
    is_bus = {lv: i for i, lv in L.bus.items()}
    height = [1] * nlev
    above = [0] * nlev   # address lines between the bus above and the boxes
    below = [0] * nlev   # address lines between the boxes and the next bus
    for n, node in nodes.items():
        lv = L.level[n]
        h = len(node.label_lines()) + 2
        height[lv] = max(height[lv], h)
        for s in L.slots_of(n):
            k = len(addr_lines(s.members[n] or (node.address if L.top[n] == s.index else None)))
            if L.bus[s.index] < lv:
                above[lv] = max(above[lv], k)
            elif L.bus[s.index] > lv:
                below[L.bus[s.index] - 1] = max(below[L.bus[s.index] - 1], k)
    grouped = [0] * nlev
    for n in nodes:
        if L.group_of(n):
            grouped[L.level[n]] = 1
    for lv in range(nlev):
        if lv in is_bus:
            height[lv] = 1 if model.slots[is_bus[lv]].visible else 0
        else:
            above[lv] = max(1, above[lv]) + grouped[lv]
            height[lv] += above[lv] + max(1, below[lv]) + grouped[lv]
    levy = []
    y = 0
    for h in height:
        levy.append(y)
        y += h

    def box_top(n):
        lv = L.level[n]
        return levy[lv] + above[lv]

    cv = Canvas()

    labels = []
    # --- groups, drawn first: everything else is drawn over them
    for gr in model.groups:
        mem = [n for n in gr.members if n in nodes]
        if not mem:
            continue
        c0 = min(L.col[n] for n in mem)
        c1 = max(L.col[n] for n in mem)
        x0 = colx[c0] - 2
        x1 = colx[c1] + colw[c1] + 1
        y0 = min(box_top(n) for n in mem) - 1
        y1 = max(box_top(n) + len(nodes[n].label_lines()) + 2 for n in mem)
        for xx in range(x0, x1 + 1):
            cv.put(xx, y0, g["gh"])
            cv.put(xx, y1, g["gh"])
        for yy in range(y0, y1 + 1):
            cv.put(x0, yy, g["gv"])
            cv.put(x1, yy, g["gv"])
        cv.put(x0, y0, g["gtl"]); cv.put(x1, y0, g["gtr"])
        cv.put(x0, y1, g["gbl"]); cv.put(x1, y1, g["gbr"])
        if gr.desc:
            labels.append((x0, x1, y0, " " + re.sub(r"<[$&][^>]*>", "", gr.desc).strip() + " "))

    # --- buses
    for s in model.slots:
        if not s.visible:
            continue
        y = levy[L.bus[s.index]]
        cols = [L.col[n] for n in s.members]
        if s.full or not cols:
            c0, c1 = 0, max(ncols - 1, 0)
        else:
            c0, c1 = min(cols), max(cols)
        if not colx:
            xa, xb = gutter + 1, gutter + 12
        else:
            xa = colx[c0] - 1
            xb = colx[c1] + colw[c1]
        for xx in range(xa, xb + 1):
            cv.put(xx, y, g["bus"])
        lab = s.label_lines()
        for i, l in enumerate(lab):
            cv.text(gutter - len(l), y + i, l)

    # --- lines from each node: up to the bus or peer it hangs from, down
    #     through every lower bus it joins
    BUSES = (g["bus"], g["tee_dn"], g["tee_up"], g["tee_both"])

    def vline(x, ya, yb):
        for yy in range(ya, yb + 1):
            if cv.get(x, yy) in BUSES:
                continue          # crossing: the bus is drawn over the line (a "jump")
            cv.put(x, yy, g["v"])

    def joint(x, y, from_above, from_below):
        c = cv.get(x, y)
        if c in BUSES:
            up = from_above or c in (g["tee_up"], g["tee_both"])
            dn = from_below or c in (g["tee_dn"], g["tee_both"])
            cv.put(x, y, g["tee_both"] if up and dn else (g["tee_up"] if up else g["tee_dn"]))

    for n, node in nodes.items():
        x = xmid[n]
        top = box_top(n)
        bottom = top + len(node.label_lines()) + 1
        lowers = []
        for s in L.slots_of(n):
            yb = levy[L.bus[s.index]]
            addr = addr_lines(s.members[n] or (node.address if L.top[n] == s.index else None))
            if s.peer and s.peer[1] == n:          # lower end of a peer link: up to the upper end
                up = s.peer[0]
                ytop = box_top(up) + len(nodes[up].label_lines()) + 1
                vline(x, ytop + 1, top - 1)
                cv.put(x, ytop, g["box_dn"])
                cv.put(x, top, g["box_up"])
                for i, a in enumerate(addr):
                    cv.text(x + 1, top - len(addr) + i, a)
                continue
            if s.peer:
                continue
            if yb < top:
                vline(x, yb + 1, top - 1)
                joint(x, yb, False, True)
                cv.put(x, top, g["box_up"])
                for i, a in enumerate(addr):
                    cv.text(x + 1, yb + 1 + i, a)
            else:
                lowers.append((yb, addr))
        if lowers:
            ymax = max(yb for yb, _ in lowers)
            vline(x, bottom + 1, ymax - 1)
            cv.put(x, bottom, g["box_dn"])
            for yb, addr in lowers:
                joint(x, yb, True, yb < ymax)
                for i, a in enumerate(addr):
                    cv.text(x + 1, yb - len(addr) + i, a)

    # --- group labels: on the top border, between the lines when there is room
    for (x0, x1, y0, lab) in labels:
        start = x0 + 2
        for xx in range(x0 + 2, x1 - len(lab)):
            if all(cv.get(xx + i, y0) not in (g["v"],) for i in range(len(lab))):
                start = xx
                break
        cv.text(start, y0, lab)

    # --- boxes, last: they hide what is behind them
    for n, node in nodes.items():
        lines = node.label_lines()
        w = max(len(l) for l in lines) + 2
        x0 = xmid[n] - w // 2
        y0 = box_top(n)
        rounded = node.shape in ROUNDED
        tl, tr, bl, br = (g["rtl"], g["rtr"], g["rbl"], g["rbr"]) if rounded else (g["tl"], g["tr"], g["bl"], g["br"])
        keep_top = cv.get(xmid[n], y0) == g["box_up"]
        keep_bot = cv.get(xmid[n], y0 + len(lines) + 1) == g["box_dn"]
        for i in range(w):
            cv.put(x0 + i, y0, g["h"])
            cv.put(x0 + i, y0 + len(lines) + 1, g["h"])
        cv.put(x0, y0, tl); cv.put(x0 + w - 1, y0, tr)
        cv.put(x0, y0 + len(lines) + 1, bl); cv.put(x0 + w - 1, y0 + len(lines) + 1, br)
        for j, l in enumerate(lines):
            side = g["v"] if not rounded or unicode else "|"
            cv.put(x0, y0 + 1 + j, side)
            cv.text(x0 + 1, y0 + 1 + j, l.center(w - 2))
            cv.put(x0 + w - 1, y0 + 1 + j, side)
        if keep_top:
            cv.put(xmid[n], y0, g["box_up"])
        if keep_bot:
            cv.put(xmid[n], y0 + len(lines) + 1, g["box_dn"])
    return cv.lines()


def main():
    unicode = "--ascii" not in sys.argv
    heuristic = "old" if "--old" in sys.argv else "new"
    files = [a for a in sys.argv[1:] if not a.startswith("--")]
    for f in files:
        text = open(f, encoding="utf-8").read()
        text = text.split("---\n", 2)[-1] if text.startswith("---") else text
        m = parse(text)
        alternate = "--alternate" in sys.argv
        lay = Layout(m, "old", alternate)
        if heuristic != "old" and lay.crossings() > 0:
            alt = Layout(m, "new", alternate)
            if (alt.crossings(), alt.width()) < (lay.crossings(), lay.width()):
                lay = alt
        print("=== %s   (columns: %d, crossings: %d)" % (f.split("/")[-1], lay.width(), lay.crossings()))
        for l in render(m, lay, unicode):
            print(l)
        print()


if __name__ == "__main__":
    main()
