"""传记画面生成：把叙事正文转成一幅本地可渲染的水墨「记忆画面」SVG。

不依赖外部图片服务：用标准库按 narrative 关键词挑选取景母题、按文字温度（0—100）混色，
输出 1200×800 的 SVG 文本。同一份输入 + 同一 seed 结果稳定，便于验收与缓存。
"""

from __future__ import annotations

import hashlib
import math
import random
import re
from html import escape

WIDTH = 1200
HEIGHT = 800

# 母题关键词 → 取景
_MOTIFS: list[tuple[str, tuple[str, ...]]] = [
    ("river", ("河", "江", "水", "渡", "船", "桥", "溪", "海", "浪", "井")),
    ("field", ("田", "地", "种", "麦", "稻", "谷", "村", "乡", "棉", "菜", "院坝")),
    ("factory", ("厂", "纱", "纺", "工", "机器", "车间", "三班", "织", "布")),
    ("town", ("城", "街", "市", "巷", "铺", "店", "站", "路", "车")),
    ("mountain", ("山", "岭", "坡", "崖", "林", "树", "庙", "寺")),
    ("home", ("家", "屋", "房", "灶", "炕", "门", "灯", "院")),
]

SCENE_LABELS = {
    "river": "临水而居",
    "field": "田垄与老屋",
    "factory": "纱厂与三班倒",
    "town": "街巷烟火",
    "mountain": "远山故道",
    "home": "老屋灯影",
}


def _pick_scene(narrative: str) -> tuple[str, list[str]]:
    text = (narrative or "").replace("老家", "").replace("家乡", "").replace("大家", "").replace("国家", "")
    scored: list[tuple[int, str]] = []
    for key, words in _MOTIFS:
        score = sum(text.count(word) for word in words)
        if score:
            scored.append((score, key))
    scored.sort(reverse=True)
    if not scored:
        return "home", []
    scene = scored[0][1]
    words = [word for word in _MOTIFS[[k for k, _ in _MOTIFS].index(scene)][1] if word in text][:6]
    return scene, words


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _mix(a: str, b: str, ratio: float) -> str:
    ratio = max(0.0, min(1.0, ratio))
    ar, ag, ab = _hex_to_rgb(a)
    br, bg, bb = _hex_to_rgb(b)
    return "#{:02x}{:02x}{:02x}".format(
        round(ar + (br - ar) * ratio),
        round(ag + (bg - ag) * ratio),
        round(ab + (bb - ab) * ratio),
    )


def _palette(warmth: int) -> dict[str, str]:
    """文字温度 0（冷·青灰）→ 50（温润·米褐）→ 100（暖·赭红）。"""
    t = max(0, min(100, int(warmth))) / 100.0
    if t < 0.5:
        k = t / 0.5
        sky_top = _mix("#dbe4e6", "#efe4cf", k)
        sky_bottom = _mix("#f2f4f1", "#f7eedf", k)
        far = _mix("#8ea4ad", "#b7a98d", k)
        mid = _mix("#5f7a84", "#927b5d", k)
        near = _mix("#33494f", "#5f4936", k)
        sun = _mix("#c9d4d0", "#e7c98f", k)
        accent = _mix("#3e5d68", "#a6432b", k)
    else:
        k = (t - 0.5) / 0.5
        sky_top = _mix("#efe4cf", "#f3dcc0", k)
        sky_bottom = _mix("#f7eedf", "#f9e7cd", k)
        far = _mix("#b7a98d", "#d0a57a", k)
        mid = _mix("#927b5d", "#a56d47", k)
        near = _mix("#5f4936", "#4a2d24", k)
        sun = _mix("#e7c98f", "#e07a45", k)
        accent = _mix("#a6432b", "#8f2f1d", k)
    return {
        "sky_top": sky_top,
        "sky_bottom": sky_bottom,
        "far": far,
        "mid": mid,
        "near": near,
        "sun": sun,
        "accent": accent,
        "seed_text": "#efe2cd",
    }


def _ridge(rng: random.Random, base_y: float, amplitude: float, width: int, steps: int) -> str:
    points = []
    for index in range(steps + 1):
        x = width * index / steps
        y = base_y - abs(math.sin(index * 0.65 + rng.random() * 1.6)) * amplitude
        y -= rng.uniform(0, amplitude * 0.35)
        points.append((x, y))
    path = [f"M0,{HEIGHT} L0,{points[0][1]:.1f}"]
    for index in range(1, len(points)):
        prev = points[index - 1]
        curr = points[index]
        cx = (prev[0] + curr[0]) / 2
        path.append(f"Q{prev[0]:.1f},{prev[1]:.1f} {cx:.1f},{(prev[1] + curr[1]) / 2:.1f}")
        path.append(f"Q{curr[0]:.1f},{curr[1]:.1f} {curr[0]:.1f},{curr[1]:.1f}")
    path.append(f"L{WIDTH},{HEIGHT} Z")
    return " ".join(path)


def _vertical_text(text: str, x: int, y: int, size: int, fill: str, opacity: float = 0.9) -> str:
    chars = [char for char in text if char.strip()][:8]
    spans = []
    for index, char in enumerate(chars):
        spans.append(
            f'<text x="{x}" y="{y + index * round(size * 1.12)}" font-size="{size}" '
            f'fill="{fill}" opacity="{opacity}" text-anchor="middle" '
            f'font-family="Noto Serif SC, Songti SC, STSong, SimSun, serif">{escape(char)}</text>'
        )
    return "".join(spans)


def build_illustration_svg(
    *,
    narrative: str,
    subject_name: str = "",
    warmth: int = 50,
    seed_text: str = "",
) -> dict:
    """返回 {svg, scene, scene_label, motifs, palette, width, height}。"""
    scene, motifs = _pick_scene(narrative)
    palette = _palette(warmth)
    seed_source = f"{narrative}|{subject_name}|{warmth}|{seed_text}".encode("utf-8")
    rng = random.Random(int(hashlib.sha256(seed_source).hexdigest()[:12], 16))

    # 太阳位置：偏右上或左上，由随机种子决定
    sun_x = rng.choice([860, 920, 980, 300, 240])
    sun_y = rng.randint(150, 230)
    sun_r = rng.randint(62, 86)

    far = _ridge(rng, base_y=430, amplitude=110, width=WIDTH, steps=7)
    mid_ridge = _ridge(rng, base_y=500, amplitude=88, width=WIDTH, steps=6)
    near = _ridge(rng, base_y=585, amplitude=52, width=WIDTH, steps=5)

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}" role="img" aria-label="水墨记忆画面">'
    )
    parts.append(
        """<defs>
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="%s"/><stop offset="1" stop-color="%s"/>
</linearGradient>
<linearGradient id="haze" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff" stop-opacity="0.5"/>
</linearGradient>
<linearGradient id="water" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="%s" stop-opacity="0.55"/><stop offset="1" stop-color="%s" stop-opacity="0.95"/>
</linearGradient>
<filter id="grain"><feTurbulence type="fractalNoise" baseFrequency="0.8" numOctaves="2" stitchTiles="stitch"/><feColorMatrix type="saturate" values="0"/><feComponentTransfer><feFuncA type="linear" slope="0.06"/></feComponentTransfer></filter>
<filter id="soft"><feGaussianBlur stdDeviation="6"/></filter>
</defs>"""
        % (palette["sky_top"], palette["sky_bottom"], palette["far"], palette["near"])
    )
    # 天空 + 纸底
    parts.append(f'<rect width="{WIDTH}" height="{HEIGHT}" fill="url(#sky)"/>')
    # 日/月
    parts.append(
        f'<circle cx="{sun_x}" cy="{sun_y}" r="{sun_r + 46}" fill="{palette["sun"]}" opacity="0.16" filter="url(#soft)"/>'
    )
    parts.append(f'<circle cx="{sun_x}" cy="{sun_y}" r="{sun_r}" fill="{palette["sun"]}" opacity="0.86"/>')
    # 飞鸟两三笔
    for index in range(rng.randint(2, 4)):
        bx = sun_x + rng.randint(-180, 180)
        by = sun_y + rng.randint(-90, 70)
        if bx < 210 and by < 330:
            bx += 260  # 避开左上角竖排题签
        scale = rng.uniform(7, 11)
        parts.append(
            f'<path d="M{bx - scale:.1f},{by:.1f} q{scale * 0.6:.1f},{-scale * 0.75:.1f} {scale:.1f},0 '
            f'q{scale * 0.4:.1f},{-scale * 0.75:.1f} {scale:.1f},0" fill="none" '
            f'stroke="{palette["near"]}" stroke-width="2" stroke-linecap="round" opacity="0.45"/>'
        )
    # 三层远山
    parts.append(f'<path d="{far}" fill="{palette["far"]}" opacity="0.55"/>')
    parts.append(f'<rect x="0" y="360" width="{WIDTH}" height="150" fill="url(#haze)" opacity="0.4"/>')
    parts.append(f'<path d="{mid_ridge}" fill="{palette["mid"]}" opacity="0.78"/>')
    parts.append(f'<rect x="0" y="470" width="{WIDTH}" height="120" fill="url(#haze)" opacity="0.32"/>')
    parts.append(f'<path d="{near}" fill="{palette["near"]}" opacity="0.94"/>')

    # 取景母题：水面 / 厂房 / 老屋 / 田垄 / 街巷
    if scene in ("river", "field", "home"):
        parts.append(
            f'<rect x="0" y="610" width="{WIDTH}" height="190" fill="url(#water)" opacity="0.85"/>'
        )
        for index in range(9):
            ly = 636 + index * 17 + rng.randint(-3, 3)
            lw = rng.randint(120, 300)
            lx = rng.randint(40, WIDTH - lw - 40)
            parts.append(
                f'<path d="M{lx},{ly} q{lw * 0.25:.0f},-4 {lw * 0.5:.0f},0 t{lw * 0.5:.0f},0" '
                f'fill="none" stroke="#fff7e8" stroke-width="2" opacity="{rng.uniform(0.25, 0.55):.2f}"/>'
            )
    if scene in ("field",):
        # 田垄弧线
        for index in range(7):
            y = 640 + index * 22
            parts.append(
                f'<path d="M0,{y} Q{WIDTH * 0.5},{y - 26} {WIDTH},{y + 4}" fill="none" '
                f'stroke="{palette["seed_text"]}" stroke-width="2.4" opacity="0.34"/>'
            )
    if scene in ("home", "town", "field"):
        # 老屋：坡屋顶 + 墙 + 亮窗 + 炊烟
        hx, hy = 420 if scene != "town" else 700, 560
        parts.append(
            f'<g transform="translate({hx},{hy})">'
            f'<path d="M-118,48 L0,-52 L118,48 Z" fill="{palette["near"]}" opacity="0.96"/>'
            f'<rect x="-88" y="46" width="176" height="86" fill="{palette["mid"]}" opacity="0.95"/>'
            f'<rect x="-20" y="78" width="44" height="54" fill="{palette["near"]}"/>'
            f'<rect x="36" y="66" width="34" height="30" fill="{palette["sun"]}" opacity="0.95"/>'
            f'<rect x="36" y="66" width="34" height="30" fill="none" stroke="{palette["near"]}" stroke-width="4"/>'
            f'<path d="M18,-58 q-18,-28 4,-46 q14,-16 0,-38" fill="none" stroke="{palette["near"]}" stroke-width="5" stroke-linecap="round" opacity="0.35"/>'
            f'</g>'
        )
    if scene == "factory":
        # 纱厂：锯齿屋顶 + 烟囱 + 窗格
        parts.append(
            f'<g transform="translate(280,470)" opacity="0.95">'
            f'<path d="M0,130 L0,64 L52,28 L52,64 L104,28 L104,64 L156,28 L156,64 L208,28 L208,64 L260,28 L260,64 L312,28 L312,130 Z" fill="{palette["near"]}"/>'
            f'<rect x="248" y="-64" width="26" height="96" fill="{palette["mid"]}"/>'
            f'<path d="M261,-70 q-22,-28 4,-48 q18,-16 2,-36" fill="none" stroke="{palette["near"]}" stroke-width="8" stroke-linecap="round" opacity="0.28"/>'
        )
        for row in range(2):
            for col in range(6):
                parts.append(
                    f'<rect x="{22 + col * 48}" y="{74 + row * 30}" width="28" height="16" fill="{palette["sun"]}" opacity="0.9"/>'
                )
        parts.append("</g>")
    if scene == "mountain":
        # 山道石阶
        for index in range(8):
            parts.append(
                f'<rect x="{740 + index * 26}" y="{672 - index * 16}" width="34" height="7" rx="2" '
                f'fill="{palette["seed_text"]}" opacity="{0.55 - index * 0.04:.2f}"/>'
            )

    # 前景墨色坡地
    parts.append(
        f'<path d="M0,{HEIGHT} L0,700 Q220,650 460,704 T920,690 T{WIDTH},712 L{WIDTH},{HEIGHT} Z" '
        f'fill="{palette["near"]}" opacity="0.9"/>'
    )

    # 题签：竖排传主姓名 + 小字「记忆画面」
    name = (subject_name or "").strip() or "家声"
    parts.append(
        f'<rect x="52" y="70" width="92" height="{min(8, len(name)) * 54 + 118}" rx="4" '
        f'fill="#fbf5e8" opacity="0.82"/>'
    )
    parts.append(_vertical_text(name, 98, 126, 40, palette["near"]))
    parts.append(
        f'<text x="98" y="{126 + min(8, len(name)) * 40 * 1.12 + 26:.0f}" font-size="16" fill="{palette["accent"]}" '
        f'text-anchor="middle" letter-spacing="4" font-family="Noto Serif SC, Songti SC, STSong, SimSun, serif">记忆画面</text>'
    )
    # 朱砂印
    parts.append(
        f'<g transform="translate(70,{HEIGHT - 138})">'
        f'<rect width="56" height="56" rx="6" fill="{palette["accent"]}" opacity="0.92"/>'
        f'<text x="28" y="39" font-size="30" fill="#fbf3e4" text-anchor="middle" '
        f'font-family="Noto Serif SC, Songti SC, STSong, SimSun, serif">家</text></g>'
    )
    # 底部题句（叙事正文首句截取，转义后原样）
    plain = re.sub(r"\s+", "", narrative or "").strip("“”\"' ")
    quote = plain[:26] + ("…" if len(plain) > 26 else "")
    if quote:
        parts.append(
            f'<text x="154" y="{HEIGHT - 96}" font-size="22" fill="#fbf3e4" opacity="0.9" '
            f'letter-spacing="2" font-family="Noto Serif SC, Songti SC, STSong, SimSun, serif">'
            f"{escape(quote)}</text>"
        )
    parts.append(
        f'<rect width="{WIDTH}" height="{HEIGHT}" filter="url(#grain)" opacity="0.7"/>'
    )
    parts.append("</svg>")

    return {
        "svg": "\n".join(parts),
        "scene": scene,
        "scene_label": SCENE_LABELS.get(scene, "故里"),
        "motifs": motifs,
        "palette": [palette["far"], palette["mid"], palette["near"], palette["sun"], palette["accent"]],
        "width": WIDTH,
        "height": HEIGHT,
    }
