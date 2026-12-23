"""Manim scenes for the Study channel, driven by one segment of the topic JSON.

Rendered by manim_renderer.py as:
    FACTORY_MANIM_JOB=job.json manim render -r W,H --fps 30 topic_scene.py SegmentScene

The same visual spec is laid out twice: landscape (16:9 long-form) arranges diagrams left->right,
portrait (9:16 Shorts) re-flows them top->bottom with larger type, so Shorts are true vertical
compositions rather than crops. Only Text/shapes are used (no LaTeX needed).
"""
import json
import math
import os

from manim import (BOLD, DOWN, LEFT, ORIGIN, RIGHT, UP, AnimationGroup, Arrow, Circle, Circumscribe, Create, Dot,
                   FadeIn, FadeOut, Group, GrowFromEdge, Indicate, LaggedStart, Line, MoveAlongPath, Rectangle,
                   RoundedRectangle, Scene, Text, VGroup, VMobject, Wiggle, Write, config)

JOB = json.load(open(os.environ["FACTORY_MANIM_JOB"], encoding="utf-8"))
PORTRAIT = JOB["orientation"] == "portrait"
THEME = JOB["theme"]
if PORTRAIT:
    config.frame_width, config.frame_height = 9.0, 16.0
else:
    config.frame_height = 8.0
    config.frame_width = 8.0 * 16 / 9
config.background_color = THEME.get("background", "#0E1117")
FW, FH = config.frame_width, config.frame_height
FONT = JOB.get("font", "")
MONO = "DejaVu Sans Mono"
if JOB.get("font_path"):
    try:
        import manimpango
        manimpango.register_font(JOB["font_path"])
    except Exception:
        FONT = ""

ACC, ACC2, OK, WARN = THEME["accent"], THEME["accent2"], THEME["ok"], THEME["warn"]
FG, DIM, BAD = "#E6EDF3", "#8B949E", "#FF4D6D"
KIND_COLOR = {"client": "#4CC9F0", "user": "#4CC9F0", "server": "#B5179E", "service": "#7209B7", "db": "#F9C74F",
              "cache": "#43AA8B", "queue": "#F8961E", "lb": "#577590", "gateway": "#4361EE", "box": "#8D99AE",
              "cloud": "#90BE6D"}
KIND_TAG = {"db": "DB", "cache": "CACHE", "queue": "QUEUE", "lb": "LB", "gateway": "GATEWAY", "client": "CLIENT",
            "user": "USERS", "server": "SERVER", "service": "SERVICE", "cloud": "CLOUD", "box": ""}
# safe area: captions are burned in near the bottom by the compositor
HEAD_Y = FH / 2 - (1.0 if PORTRAIT else 0.72)      # heading chip
TITLE_Y = FH / 2 - (1.85 if PORTRAIT else 1.45)    # visual title, below the chip
TOP = FH / 2 - (2.4 if PORTRAIT else 1.9)          # top of the content area
BOTTOM = -FH / 2 + (3.6 if PORTRAIT else 1.3)
S = float(JOB.get("font_scale", 1.35)) if PORTRAIT else 1.0  # type scale (phone-readable in 9:16)
# Shorts: a gentle emphasis pulse at least every PULSE seconds so the picture never sits still.
PULSE = float(JOB.get("pulse_seconds", 0) or 0)


def T(text, size=32, color=FG, weight=None, font=None):
    kw = {"font_size": size * S, "color": color}
    f = font if font is not None else FONT
    if f:
        kw["font"] = f
    if weight:
        kw["weight"] = weight
    return Text(str(text), **kw)


def edge_point(mob, toward, pad=0.08):
    """Where the line from mob's centre toward a point leaves mob's bounding box."""
    c = mob.get_center()
    dx, dy = toward[0] - c[0], toward[1] - c[1]
    hw, hh = mob.width / 2 + pad, mob.height / 2 + pad
    t = min(hw / abs(dx) if dx else 1e9, hh / abs(dy) if dy else 1e9)
    return [c[0] + dx * t, c[1] + dy * t, 0]


def fit(mob, max_w=None, max_h=None):
    max_w = max_w or FW * 0.9
    if mob.width > max_w:
        mob.scale_to_fit_width(max_w)
    if max_h and mob.height > max_h:
        mob.scale_to_fit_height(max_h)
    return mob


class SegmentScene(Scene):
    def construct(self):
        self.seg_len = float(JOB["duration"])
        vis = JOB["visual"]
        self.header = None
        if JOB.get("heading") and vis.get("type") != "title":
            self.header = self.heading(JOB["heading"])
        builder = getattr(self, f"v_{vis['type']}", self.v_bullets)
        builder(vis)
        self.wait_until(self.seg_len)

    # ---------------------------------------------------------------- timing helpers
    def now(self):
        return self.renderer.time

    def left(self):
        return max(0.0, self.seg_len - self.now())

    def pause(self, t):
        if t <= 0.02:
            return
        if PULSE <= 0 or t < PULSE:
            self.wait(t)
            return
        end = self.now() + t
        while end - self.now() >= PULSE:
            self.wait(max(0.0, PULSE - 0.5))
            self.pulse()
        self.wait(max(0.0, end - self.now()))

    def pulse(self):
        """0.5 s emphasis on what is on screen (a visual change every ~2.5 s in Shorts)."""
        content = [m for m in self.mobjects if m is not self.header]
        if not content:
            self.wait(0.5)
            return
        group = Group(*content)   # not VGroup: the screen can hold non-vector mobjects too
        self.play(group.animate.scale(1.035), run_time=0.25)
        self.play(group.animate.scale(1 / 1.035), run_time=0.25)

    def wait_until(self, t):
        self.pause(t - self.now())

    def budget(self, share, minimum=0.25):
        """Run time for a step: a share of the time remaining, never below minimum."""
        return max(minimum, min(self.left() * share, 3.0))

    # ---------------------------------------------------------------- common parts
    def heading(self, text):
        chip_text = T(text, 24, FG, BOLD)
        chip = RoundedRectangle(corner_radius=0.18, width=chip_text.width + 0.6, height=chip_text.height + 0.35,
                                stroke_width=0, fill_color=ACC, fill_opacity=0.18)
        bar = Rectangle(width=0.08, height=chip.height, stroke_width=0, fill_color=ACC, fill_opacity=1)
        group = VGroup(chip, chip_text)
        bar.next_to(chip, LEFT, buff=0)
        group = VGroup(bar, chip, chip_text)
        if PORTRAIT:
            group.move_to([0, HEAD_Y, 0])
        else:
            group.move_to([0, HEAD_Y, 0]).to_edge(LEFT, buff=0.45)
        fit(group)
        self.play(FadeIn(group, shift=0.2 * DOWN), run_time=0.4)
        return group

    def title_text(self, text, y=None):
        t = fit(T(text, 30, DIM), FW * 0.85)
        t.move_to([0, y if y is not None else TITLE_Y, 0])
        return t

    # ---------------------------------------------------------------- visuals
    def v_title(self, vis):
        main = fit(T(vis.get("text", JOB.get("heading", "")), 60, FG, BOLD), FW * 0.86)
        sub = fit(T(vis.get("subtitle", ""), 30, ACC), FW * 0.86) if vis.get("subtitle") else None
        main.move_to([0, 0.6 if PORTRAIT else 0.4, 0])
        line = Line(LEFT * main.width / 2, RIGHT * main.width / 2, color=ACC, stroke_width=6)
        line.next_to(main, DOWN, buff=0.3)
        self.play(Write(main), run_time=min(1.4, self.budget(0.3)))
        self.play(Create(line), run_time=0.5)
        if sub:
            sub.next_to(line, DOWN, buff=0.4)
            self.play(FadeIn(sub, shift=0.2 * UP), run_time=0.6)
        self.pause(min(1.0, self.left() * 0.3))
        self.play(Indicate(main, color=ACC, scale_factor=1.05), run_time=min(1.0, max(0.3, self.left() - 0.2)))

    def node_pos(self, node, cols, rows):
        c, r = float(node.get("col", 0)), float(node.get("row", 0))
        if PORTRAIT:  # columns become vertical steps, rows become horizontal lanes
            span_y = TOP - 0.8 - (BOTTOM + 0.6)
            y = TOP - 0.8 - (c / max(1, cols - 1)) * span_y if cols > 1 else 0
            x = (r - (rows - 1) / 2) * min(2.9, FW * 0.8 / max(1, rows))
            return [x, y, 0]
        span_x = FW - 3.4
        x = -span_x / 2 + (c / max(1, cols - 1)) * span_x if cols > 1 else 0
        y = (TOP + BOTTOM) / 2 + ((rows - 1) / 2 - r) * min(2.0, (TOP - BOTTOM - 0.9) / max(1, rows - 1 or 1))
        return [x, y, 0]

    def make_node(self, node):
        color = KIND_COLOR.get(node.get("kind", "box"), "#8D99AE")
        label = T(node["label"], 24, FG, BOLD)
        width = max(2.7, min(3.6, label.width + 0.5)) if PORTRAIT else max(2.0, min(3.4, label.width + 0.5))
        box = RoundedRectangle(corner_radius=0.2, width=width, height=1.05 if not PORTRAIT else 1.35,
                               stroke_color=color, stroke_width=4, fill_color=color, fill_opacity=0.14)
        fit(label, width - 0.3)
        label.move_to(box.get_center() + 0.1 * DOWN)
        tag_txt = KIND_TAG.get(node.get("kind", "box"), "")
        parts = [box, label]
        if tag_txt:
            tag = T(tag_txt, 14, color, BOLD)
            tag.move_to(box.get_top() + 0.22 * DOWN)
            label.shift(0.08 * DOWN)
            parts.append(tag)
        return VGroup(*parts)

    def v_diagram(self, vis):
        nodes = vis.get("nodes", [])
        cols = int(max([n.get("col", 0) for n in nodes] + [0])) + 1
        rows = int(max([n.get("row", 0) for n in nodes] + [0])) + 1
        title = self.title_text(vis["title"]) if vis.get("title") else None
        mobs = {}
        for n in nodes:
            m = self.make_node(n)
            m.move_to(self.node_pos(n, cols, rows))
            mobs[n["id"]] = m
        arrows = []
        for e in vis.get("edges", []):
            a, b = mobs.get(e["from"]), mobs.get(e["to"])
            if a is None or b is None:
                continue
            arr = Arrow(edge_point(a, b.get_center()), edge_point(b, a.get_center()), buff=0, stroke_width=4,
                        color=DIM, max_tip_length_to_length_ratio=0.12)
            arrows.append(arr)
            if e.get("label"):
                lab = T(e["label"], 16, DIM)
                lab.next_to(arr.get_center(), RIGHT if PORTRAIT else UP, buff=0.1)
                arrows.append(lab)
        if title:
            self.play(FadeIn(title), run_time=0.4)
        self.play(LaggedStart(*[FadeIn(m, scale=0.9) for m in mobs.values()], lag_ratio=0.25),
                  run_time=min(2.0, self.budget(0.25)))
        if arrows:
            self.play(LaggedStart(*[Create(a) for a in arrows], lag_ratio=0.2), run_time=min(1.5, self.budget(0.2)))
        flows = vis.get("flows", [])
        rounds = 0
        while flows and self.left() > 2.5 and rounds < 4:
            anims = []
            for k, f in enumerate(flows):
                pts = [mobs[i].get_center() for i in f["path"] if i in mobs]
                if len(pts) < 2:
                    continue
                path = VMobject().set_points_as_corners(pts)
                dot = Dot(pts[0], radius=0.1 if PORTRAIT else 0.09, color=ACC if k % 2 == 0 else WARN)
                anims.append((dot, path))
            if not anims:
                break
            rt = min(1.6, max(0.6, self.left() * 0.15))
            self.play(LaggedStart(*[MoveAlongPath(d, p) for d, p in anims], lag_ratio=0.3), run_time=rt)
            self.play(*[FadeOut(d) for d, _ in anims], run_time=0.15)
            rounds += 1
        for nid in vis.get("fail", []):
            if nid in mobs and self.left() > 0.8:
                box = mobs[nid][0]
                cross = VGroup(Line(UP + LEFT, DOWN + RIGHT), Line(UP + RIGHT, DOWN + LEFT)).set_color(BAD)
                cross.set_stroke(width=8).scale(0.32).move_to(box.get_corner(UP + RIGHT))
                self.play(box.animate.set_stroke(BAD).set_fill(BAD, 0.25), FadeIn(cross, scale=1.5), run_time=0.5)
                self.play(Wiggle(mobs[nid]), run_time=min(0.8, self.left() * 0.5))
        for nid in vis.get("highlight", []):
            if nid in mobs and self.left() > 0.9:
                self.play(Circumscribe(mobs[nid], color=ACC), run_time=min(1.0, self.left() * 0.4))

    def v_token_bucket(self, vis):
        cap = int(vis.get("capacity", 10))
        rate = float(vis.get("refill_per_sec", 1))
        reqs = sorted(float(t) for t in vis.get("requests", []))
        cols = 5
        rows = math.ceil(cap / cols)
        cell = 0.5 if not PORTRAIT else 0.62
        bw, bh = cols * cell + 0.4, rows * cell + 0.5
        center = [0, 1.2, 0] if PORTRAIT else [1.6, 0.0, 0]
        walls = VMobject(stroke_color=FG, stroke_width=6).set_points_as_corners([
            [center[0] - bw / 2, center[1] + bh / 2, 0], [center[0] - bw / 2, center[1] - bh / 2, 0],
            [center[0] + bw / 2, center[1] - bh / 2, 0], [center[0] + bw / 2, center[1] + bh / 2, 0]])
        cap_lbl = T(f"capacity {cap}", 20, DIM).next_to(walls, DOWN, buff=0.2)
        rate_lbl = T(f"+{rate:g} token/s", 20, OK).next_to(walls, UP, buff=0.35)
        slots = [[center[0] - bw / 2 + 0.2 + cell * (i % cols) + cell / 2,
                  center[1] - bh / 2 + 0.25 + cell * (i // cols) + cell / 2, 0] for i in range(cap)]
        client = self.make_node({"label": "Client", "kind": "client"})
        client.move_to([0, BOTTOM + 1.0, 0] if PORTRAIT else [-4.6, 0, 0])
        api = self.make_node({"label": "API", "kind": "server"})
        api.move_to([0, TOP - 0.9, 0] if PORTRAIT else [5.4, 0, 0])
        counter = T("allowed 0   rejected 0", 22, FG).move_to([0, BOTTOM + 2.3, 0] if PORTRAIT else [0, -2.9, 0])
        self.play(Create(walls), FadeIn(cap_lbl), FadeIn(rate_lbl), FadeIn(client), FadeIn(api), run_time=0.8)
        tokens = []
        start_full = min(cap, int(vis.get("start_tokens", cap)))
        for i in range(start_full):
            tokens.append(Circle(radius=cell * 0.36, color=WARN, fill_opacity=0.9, stroke_width=0).move_to(slots[i]))
        self.play(LaggedStart(*[FadeIn(t, scale=0.4) for t in tokens], lag_ratio=0.08), FadeIn(counter), run_time=0.8)
        level, allowed, rejected = float(start_full), 0, 0
        t0 = self.now()
        sim_t = 0.0
        events = [(r, "req") for r in reqs]
        if rate > 0:
            step = 1.0 / rate
            k = 1
            while k * step < max(reqs + [0]) + 2 * step and k < 200:
                events.append((k * step, "refill"))
                k += 1
        events.sort(key=lambda e: (e[0], e[1] != "refill"))
        for at, kind in events:
            if self.left() < 0.6:
                break
            gap = max(0.0, at - sim_t)
            if gap > 0.02:
                self.pause(min(gap, max(0.0, self.left() - 0.5)))
            sim_t = at
            if kind == "refill":
                if int(level) < cap:
                    tok = Circle(radius=cell * 0.36, color=WARN, fill_opacity=0.9, stroke_width=0)
                    tok.move_to(slots[len(tokens)])
                    tokens.append(tok)
                    self.play(FadeIn(tok, shift=0.3 * DOWN), run_time=0.15)
                level = min(cap, level + 1)
                continue
            dot = Dot(client.get_center(), radius=0.1, color=ACC)
            if tokens:
                tok = tokens.pop()
                level -= 1
                allowed += 1
                self.play(dot.animate.move_to(walls.get_center()), run_time=0.12)
                self.play(dot.animate.move_to(api.get_center()), FadeOut(tok, scale=0.3), run_time=0.14)
                self.remove(dot)
            else:
                rejected += 1
                bad = T("429", 26, BAD, BOLD).move_to(walls.get_top() + 0.4 * UP + (0.6 * RIGHT if PORTRAIT else 0))
                self.play(dot.animate.move_to(walls.get_bottom() + 0.4 * (UP if PORTRAIT else LEFT)).set_color(BAD),
                          FadeIn(bad), run_time=0.12)
                self.play(FadeOut(dot), FadeOut(bad), run_time=0.1)
            new_counter = T(f"allowed {allowed}   rejected {rejected}", 22, FG).move_to(counter.get_center())
            self.remove(counter)
            self.add(new_counter)
            counter = new_counter
        _ = t0

    def v_bars(self, vis):
        items = vis.get("items", [])[:6]
        if not items:
            return self.v_bullets({"title": vis.get("title", ""), "items": []})
        values = [max(0.0, float(i.get("value", 0))) for i in items]
        vmax = max(values) or 1.0
        vmin = min(v for v in values if v > 0) if any(values) else 1.0
        log = vmax / max(vmin, 1e-9) > 50
        scale = (lambda v: math.log10(1 + v) / math.log10(1 + vmax)) if log else (lambda v: v / vmax)
        title = self.title_text(vis.get("title", "") + ("  (log scale)" if log else ""))
        chart_h = (TOP - BOTTOM) - (2.2 if PORTRAIT else 1.8)
        n = len(items)
        slot = min(2.4, (FW * 0.86) / n)
        base_y = BOTTOM + (0.9 if PORTRAIT else 0.4)
        bars, labels, vals = [], [], []
        for k, (it, v) in enumerate(zip(items, values)):
            x = (k - (n - 1) / 2) * slot
            h = max(0.05, chart_h * scale(v))
            bar = Rectangle(width=slot * 0.62, height=h, stroke_width=0, fill_opacity=0.9,
                            fill_color=BAD if it.get("label", "").lower() == "limit" else (ACC if k % 2 == 0 else ACC2))
            bar.move_to([x, base_y + h / 2, 0])
            lab = fit(T(it.get("label", ""), 18, DIM), slot * 0.95).next_to(bar, DOWN, buff=0.15)
            unit = str(vis.get("unit", ""))
            if v == 1 and unit.endswith("s") and len(unit) > 2:
                unit = unit[:-1]
            num = T(f"{v:g} {unit}".strip(), 20, FG, BOLD).next_to(bar, UP, buff=0.12)
            bars.append(bar)
            labels.append(lab)
            vals.append(num)
        axis = Line([-FW * 0.45, base_y, 0], [FW * 0.45, base_y, 0], color=DIM, stroke_width=2)
        self.play(FadeIn(title), Create(axis), FadeIn(VGroup(*labels)), run_time=0.6)
        per = max(0.3, min(1.2, (self.left() - 1.0) / max(1, n)))
        for bar, num in zip(bars, vals):
            self.play(GrowFromEdge(bar, DOWN), run_time=per * 0.7)
            self.play(FadeIn(num, shift=0.1 * UP), run_time=per * 0.3)
        tall = max(range(n), key=lambda k: values[k])
        if self.left() > 1.0:
            self.play(Indicate(bars[tall], color=WARN), run_time=0.8)

    def v_bullets(self, vis):
        title = T(vis.get("title", JOB.get("heading", "")), 38, FG, BOLD)
        fit(title, FW * 0.86).move_to([0, TITLE_Y, 0])
        rows = []
        for it in vis.get("items", [])[:5]:
            dot = Dot(radius=0.08, color=ACC)
            txt = T(it, 28, FG)
            row = VGroup(dot, txt).arrange(RIGHT, buff=0.3)
            fit(row, FW * 0.84)
            rows.append(row)
        group = VGroup(*rows).arrange(DOWN, aligned_edge=LEFT, buff=0.55 if PORTRAIT else 0.45)
        group.move_to([0, (TOP + BOTTOM) / 2 - 0.2, 0])
        self.play(FadeIn(title, shift=0.2 * DOWN), run_time=0.5)
        per = max(0.4, min(2.2, (self.left() - 0.5) / max(1, len(rows))))
        for row in rows:
            self.play(FadeIn(row, shift=0.3 * RIGHT), run_time=min(0.5, per))
            self.pause(max(0.0, per - 0.5))

    def v_compare(self, vis):
        sides = [vis.get("left", {}), vis.get("right", {})]
        colors = [ACC, ACC2]
        panels = []
        pw = FW * (0.84 if PORTRAIT else 0.38)
        ph = (TOP - BOTTOM) * (0.44 if PORTRAIT else 0.86)
        for k, side in enumerate(sides):
            box = RoundedRectangle(corner_radius=0.25, width=pw, height=ph, stroke_color=colors[k], stroke_width=4,
                                   fill_color=colors[k], fill_opacity=0.08)
            head = fit(T(side.get("title", ""), 30, colors[k], BOLD), pw * 0.9)
            items = [fit(T("- " + str(x), 24, FG), pw * 0.88) for x in side.get("items", [])[:4]]
            content = VGroup(head, *items).arrange(DOWN, aligned_edge=LEFT, buff=0.3)
            content.move_to(box.get_center())
            panels.append((box, head, items))
        if PORTRAIT:
            centers = [[0, TOP - 0.4 - ph / 2, 0], [0, TOP - 0.7 - ph * 1.5, 0]]
        else:
            centers = [[-FW * 0.23, (TOP + BOTTOM) / 2, 0], [FW * 0.23, (TOP + BOTTOM) / 2, 0]]
        for (box, head, items), c in zip(panels, centers):
            VGroup(box, head, *items).move_to(c)
        vs = T("vs", 30, DIM, BOLD).move_to([(centers[0][0] + centers[1][0]) / 2, (centers[0][1] + centers[1][1]) / 2, 0])
        self.play(*[Create(p[0]) for p in panels], *[FadeIn(p[1]) for p in panels], FadeIn(vs), run_time=0.8)
        pairs = [it for k in range(4) for p in panels for it in (p[2][k:k + 1])]
        per = max(0.35, min(1.6, (self.left() - 0.4) / max(1, len(pairs))))
        for it in pairs:
            self.play(FadeIn(it, shift=0.2 * RIGHT), run_time=min(0.45, per))
            self.pause(max(0.0, per - 0.45))

    def v_code(self, vis):
        lines = [str(x) for x in vis.get("lines", [])][:12]
        title = self.title_text(vis.get("title", ""))
        txts = [T(line if line.strip() else " ", 24, FG, font=MONO) for line in lines]
        block = VGroup(*txts).arrange(DOWN, aligned_edge=LEFT, buff=0.22)
        fit(block, FW * 0.84, (TOP - BOTTOM) * 0.75)
        bg = RoundedRectangle(corner_radius=0.2, width=block.width + 0.8, height=block.height + 0.7,
                              stroke_color=DIM, stroke_width=2, fill_color="#161B22", fill_opacity=1)
        bg.move_to([0, (TOP + BOTTOM) / 2 - 0.2, 0])
        block.move_to(bg.get_center())
        for line, t in zip(lines, txts):  # keep indentation visible
            indent = (len(line) - len(line.lstrip(" "))) // 4
            t.shift(RIGHT * 0.45 * indent)
        self.play(FadeIn(title), FadeIn(bg), run_time=0.5)
        per = max(0.3, min(1.8, (self.left() - 0.6) / max(1, len(txts))))
        cursor = None
        for t in txts:
            hl = Rectangle(width=bg.width - 0.2, height=t.height + 0.16, stroke_width=0, fill_color=ACC,
                           fill_opacity=0.12).move_to([bg.get_center()[0], t.get_center()[1], 0])
            anims = [FadeIn(t, shift=0.1 * RIGHT)]
            anims.append(FadeIn(hl) if cursor is None else cursor.animate.move_to(hl.get_center()))
            self.play(*anims, run_time=min(0.4, per))
            if cursor is None:
                cursor = hl
            self.pause(max(0.0, per - 0.4))

    def v_array(self, vis):
        values = [str(v) for v in vis.get("values", [])][:12]
        n = max(1, len(values))
        size = min(1.0, (FW * 0.9) / n)
        cells = VGroup(*[VGroup(Rectangle(width=size, height=size, stroke_color=FG, stroke_width=3),
                                fit(T(v, 26, FG, BOLD), size * 0.8)) for v in values]).arrange(RIGHT, buff=0)
        for c in cells:
            c[1].move_to(c[0].get_center())
        cells.move_to([0, 0.8 if PORTRAIT else 0.3, 0])
        idx = VGroup(*[T(str(i), 16, DIM).next_to(c, UP, buff=0.12) for i, c in enumerate(cells)])
        title = self.title_text(vis.get("title", "")) if vis.get("title") else None
        self.play(*( [FadeIn(title)] if title else []), LaggedStart(*[FadeIn(c) for c in cells], lag_ratio=0.08),
                  FadeIn(idx), run_time=min(1.5, self.budget(0.3)))
        for i in vis.get("highlight", []):
            if 0 <= int(i) < len(cells) and self.left() > 0.6:
                self.play(cells[int(i)][0].animate.set_fill(OK, 0.35), run_time=0.35)
        for k, p in enumerate(vis.get("pointers", [])[:3]):
            i = int(p.get("index", 0))
            if not 0 <= i < len(cells) or self.left() < 0.8:
                continue
            arrow = Arrow(cells[i].get_bottom() + DOWN * (1.1 + 0.6 * k), cells[i].get_bottom(), buff=0.05,
                          color=[ACC, ACC2, WARN][k], stroke_width=5)
            name = T(p.get("name", "p"), 22, [ACC, ACC2, WARN][k], BOLD).next_to(arrow, DOWN, buff=0.1)
            self.play(GrowFromEdge(arrow, DOWN), FadeIn(name), run_time=0.5)

    def v_plot(self, vis):
        series = vis.get("series", [])[:3]
        pts_all = [pt for s in series for pt in s.get("points", [])]
        if len(pts_all) < 2:
            return self.v_bullets({"title": vis.get("title", ""), "items": []})
        xs, ys = [p[0] for p in pts_all], [p[1] for p in pts_all]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        w, h = FW * 0.78, (TOP - BOTTOM) * (0.55 if PORTRAIT else 0.7)
        origin = [-w / 2, (TOP + BOTTOM) / 2 - h / 2, 0]

        def to(p):
            return [origin[0] + (p[0] - x0) / ((x1 - x0) or 1) * w, origin[1] + (p[1] - y0) / ((y1 - y0) or 1) * h, 0]
        axes = VGroup(Arrow(origin, [origin[0] + w + 0.3, origin[1], 0], buff=0, color=DIM, stroke_width=3),
                      Arrow(origin, [origin[0], origin[1] + h + 0.3, 0], buff=0, color=DIM, stroke_width=3))
        xl = T(vis.get("x_label", ""), 20, DIM).next_to(axes[0], DOWN, buff=0.15)
        yl = T(vis.get("y_label", ""), 20, DIM).next_to(axes[1], UP, buff=0.1)
        title = self.title_text(vis.get("title", ""))
        self.play(FadeIn(title), Create(axes), FadeIn(xl), FadeIn(yl), run_time=0.8)
        colors = [ACC, ACC2, WARN]
        for k, s in enumerate(series):
            pts = [to(p) for p in s.get("points", [])]
            if len(pts) < 2 or self.left() < 0.6:
                continue
            line = VMobject(stroke_color=colors[k], stroke_width=5).set_points_smoothly(pts)
            lab = T(s.get("label", ""), 20, colors[k], BOLD).next_to(pts[-1], RIGHT if not PORTRAIT else UP, buff=0.1)
            self.play(Create(line), run_time=min(2.0, self.budget(0.4)))
            self.play(FadeIn(lab), run_time=0.3)
