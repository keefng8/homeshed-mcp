"""The look (static/look.css, static/look.js; Settings > Appearance > Look, 2026-11-15). Checks the page wiring, that the
Glass layer can't leak into the classic look, that the editor's colour rules never write a graph tone, that each graph
colour set keeps its three tones tellable apart, and runs js_tests/look_test.js (the engine)."""
import re
import shutil
import subprocess

import pytest
from pathlib import Path

HERE = Path(__file__).parent
STATIC = HERE / "static"
CSS = (STATIC / "look.css").read_text(encoding="utf-8")
PAGE = (STATIC / "index.html").read_text(encoding="utf-8")


def test_the_page_loads_the_look_last_and_applies_it_before_first_paint():
    assert PAGE.index('href="/pages-ops.css"') < PAGE.index('href="/look.css"') < PAGE.index("</head>")
    assert PAGE.index('<script src="/panel.js"></script>') < PAGE.index('<script src="/look.js"></script>')
    head = PAGE[:PAGE.index("</head>")]
    assert "cp-look" in head and "HEX.test(L.accent" in head and "setProperty('--seed-accent'" in head
    # the theme buttons left the sidebar for the quick switch and the editor
    assert 'data-theme-btn=' not in PAGE and PAGE.count("Look.cycleTheme()") == 2 and PAGE.count("Look.openEditor()") == 2


def _rules(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, depth, sel = [], 0, ""
    for ch in css:
        if ch == "{":
            if depth == 0 or not sel.strip().startswith("@"):
                out.append(sel.strip())
            sel, depth = "", depth + 1
        elif ch == "}":
            depth, sel = depth - 1, ""
        else:
            sel += ch
    return [s for s in out if s and not s.startswith("@") and s not in ("from", "to")]


def test_every_rule_is_scoped_so_the_classic_look_is_untouched():
    """Glass rules start html[data-style="glass"]; the editor's own rules start html[data-...]; the editor's widgets
    are .look-*; nothing else."""
    for sel in _rules(CSS):
        for part in re.split(r",(?![^(]*\))", sel):
            p = part.strip()
            assert p.startswith(("html[data-", ".look-")), p


def test_the_accent_rules_never_write_a_graph_tone():
    seeded = re.search(r"html\[data-seeded\]\[data-theme\]\[data-style\] \{(.*?)\}", CSS, re.S).group(1)
    assert "--tm-" not in seeded and "--seed-accent" in seeded
    for block in re.findall(r"html\[data-style=\"glass\"\]\[data-theme=\"\w+\"\] \{(.*?)\n\}", CSS, re.S):
        assert not re.search(r"--tm-(?!grid)", block)  # grid lines may be neutral in glass; data tones never


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast(a, b):
    x, y = _lum(a), _lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def _hue(h):
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    mx, mn = max(r, g, b), min(r, g, b)
    if mx == mn:
        return None
    d = mx - mn
    return (60 * (((g - b) / d) % 6 if mx == r else (b - r) / d + 2 if mx == g else (r - g) / d + 4)) % 360


def test_each_graph_set_keeps_three_tellable_tones_and_reads_on_its_surface():
    sets = re.findall(r"html\[data-graphs=\"(\w+)\"\](\[data-theme=\"light\"\]|:is\(\[data-theme=\"dark\"\], \[data-theme=\"m\w+\"\]\)) \{(.*?)\}",  # the Neon theme
                      CSS, re.S)
    assert {s for s, _, _ in sets} == {"neon", "cool", "contrast"} and len(sets) == 6
    for name, where, body in sets:
        tones = dict(re.findall(r"--tm-(measured|estimated|live): (#[0-9a-f]{6})", body))
        assert set(tones) == {"measured", "estimated", "live"}, name
        surface = "#ffffff" if "light" in where else "#0b0e10"
        for t, c in tones.items():
            assert _contrast(c, surface) >= 3, (name, where, t, c)          # a line on its plot (WCAG non-text 3:1)
        vals = list(tones.values())
        for i in range(3):
            for j in range(i + 1, 3):
                a, b = vals[i], vals[j]
                ha, hb = _hue(a), _hue(b)
                apart = (ha is None or hb is None) or min(abs(ha - hb), 360 - abs(ha - hb)) >= 25
                assert apart or _contrast(a, b) >= 1.5, (name, where, a, b)


def test_glass_text_tokens_meet_aa_on_their_surface():
    for theme, surface in (("light", "#ffffff"), ("dark", "#141b33"), ("mavis", "#0a120c")):
        block = re.search(rf"html\[data-style=\"glass\"\]\[data-theme=\"{theme}\"\] \{{(.*?)\n\}}", CSS, re.S).group(1)
        for tok in ("--text", "--text-2", "--text-3", "--accent-text"):
            c = re.search(rf"{tok}: (#[0-9a-f]{{6}})", block).group(1)
            assert _contrast(c, surface) >= 4.5, (theme, tok, c)
        fill, on = (re.search(rf"{t}: (#[0-9a-f]{{6}})", block).group(1) for t in ("--accent-fill", "--on-accent"))
        assert _contrast(fill, on) >= 4.5, (theme, fill, on)


def test_settings_has_the_look_card_first_under_appearance():
    js = (STATIC / "pages-settings.js").read_text(encoding="utf-8")
    assert "app[1].unshift('Look')" in js and "'Look': () => '<div id=\"lookEditor\"></div>'" in js
    assert "groups['Look'] = [];" in js and "Look.renderEditor(document.getElementById('lookEditor'))" in js


@pytest.mark.skipif(shutil.which("node") is None, reason="no Node.js here (a slim Python image)")
def test_the_engine():
    r = subprocess.run(["node", str(HERE / "js_tests" / "look_test.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
