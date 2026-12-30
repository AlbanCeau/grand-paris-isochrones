"""The Line 15 South study as one static web page (results/l15_south/page/): figures drawn with
matplotlib from the result files of results/l15_south/, and index.html written from the same
files, so the numbers of the page's tables and sentences come from the JSON/CSV, not from typing.

    uv run python scripts/l15_south_page.py                  # figures + index.html
    uv run python scripts/l15_south_page.py --tt-bin FILE    # FILE: a saved /api/tt body of the Créteil
                                                             # L'Échat origin (gpe2031, ref current)
    uv run python scripts/l15_south_page.py --no-figures     # index.html only

Reads results/l15_south/*.json, *.csv, origins_reach.npz, README.md is not parsed; the quotes of the
positions come from NOTES.md, the sources from results/l15_south/literature.md, the open questions
from tickets/0033 ... 0038. No bundle is loaded and no journey is computed.

Figure 7 (the map of one isochrone) needs the minutes from Créteil L'Échat to every cell, which
the result files do not keep (gaps_cells.csv has the populated missed cells only). They are kept
in results/l15_south/gaps_isochrone_creteil.npz; when that file is missing they come from --tt-bin
or, failing that, from ONE call to the live server (idf_transit.l15_south.tt, 0.15 s). The script checks
them against gaps.json (residents reached at 30/35/40 min, cells and residents by class).

Writes results/l15_south/page/index.html and page/fig/fig1 ... fig9 (PNG, 1600 px wide). Works
offline: inline CSS, no script, no external asset.
"""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).parent.parent
RES = ROOT / "results" / "l15_south"
PAGE = RES / "page"
FIG = PAGE / "fig"
TT_CACHE = RES / "gaps_isochrone_creteil.npz"
ORIGIN = (48.7965, 2.4495)  # the click of the gaps study (gaps.json "origin")

# ---- colours: one set for the networks, another for categories (dataviz palette, validated) ----
NETS = ["current", "l15s", "gpe2031"]
NET_LABEL = {"current": "current network", "l15s": "+ Line 15 South (l15s)", "gpe2031": "whole GPE (gpe2031)"}
NET_COLOUR = {"current": "#257de0", "l15s": "#f47230", "gpe2031": "#00b894"}
WALK_C, BUS_C, RAIL_C, OTHER_C = "#f2a600", "#6a4ce2", "#ec4647", "#5a5a5a"  # on foot / bus or tram / rail / other
EMPTY_C, JOBS_C, PARIS_C = "#e4e4e4", "#b4b4b4", "#f4efe4"
BIKE_C = "#008a17"
GAIN_RAMP = ["#fbd9c5", "#f8b48d", "#f47230", "#cf5417", "#9c3c0c", "#5f2203"]  # one hue, light to dark
ZERO_C = "#ececec"
BAND_RAMP = ["#00530d", "#2f9a41", "#7cc688", "#d9d9d9"]  # within 10 / 10-15 / 15-20 / beyond 20 min
INK, INK2, GRID_C, AXIS_C = "#191919", "#666666", "#e7e7e7", "#c2c2c2"

ACCESS_LABEL = {"walk→RER/Transilien": "Walk, then RER or Transilien", "walk→metro": "Walk, then metro",
                "bus→RER/Transilien": "Bus, then RER or Transilien", "walk→tram": "Walk, then tram",
                "bus→metro": "Bus, then metro", "mixed": "Mixed"}
BUS_RER = "bus→RER/Transilien"
CAUSES = ["bus_tram", "last_mile_walk", "far_rail", "other"]  # "transfers" is folded into "other"
CAUSE_LABEL = {"bus_tram": "on a bus or tram, still over the limit", "last_mile_walk": "walk of over 10 min from a rail stop",
               "far_rail": "too far by rail (ride alone over limit − 15 min)", "other": "other (time lost in access and transfers)"}
CAUSE_COLOUR = {"bus_tram": BUS_C, "last_mile_walk": WALK_C, "far_rail": RAIL_C, "other": OTHER_C}
HOLES = [  # (name in gaps_holes.csv, name on the page, mechanism at 35 min: README.md)
    ("Vitry-sur-Seine, centre and plateau (west of the RER C)", "Vitry, centre and plateau", "closed by line 15 + walk, T9, bus 185"),
    ("Vitry-sur-Seine, east of the RER C", "Vitry, east of the RER C", "mostly industry and rail"),
    ("Alfortville", "Alfortville", "not a hole: M8, Le Vert de Maisons"),
    ("Champigny-sur-Marne", "Champigny", "line 15, then 12 min for bus 437 or 208"),
    ("Saint-Maur-des-Fossés", "Saint-Maur", "bus 111, 317 at 10–12 km/h, or RER A + long walk"),
    ("Choisy-le-Roi", "Choisy-le-Roi", "line 15 + T9 south, or RER C + walk"),
    ("Thiais", "Thiais", "TVM or bus 185 only"),
    ("Chennevières-sur-Marne", "Chennevières", "two buses after Champigny Centre"),
    ("Sucy-en-Brie", "Sucy-en-Brie", "M8 then buses 308, 393"),
]
PLACES = {"94081": "Vitry", "94002": "Alfortville", "94017": "Champigny", "94068": "Saint-Maur", "94022": "Choisy",
          "94073": "Thiais", "94071": "Sucy", "94019": "Chennevières"}
SECTOR = {"N": "north", "S": "south", "E": "east", "W": "west", "ESE": "east-south-east", "WSW": "west-south-west",
          "ENE": "east-north-east", "NNE": "north-north-east", "SSE": "south-south-east", "SSW": "south-south-west",
          "WNW": "west-north-west", "NNW": "north-north-west", "NE": "north-east", "SE": "south-east",
          "SW": "south-west", "NW": "north-west"}
TICKET_GIST = {
    33: "Run the ten station × sector feeder corridors as timetabled scenarios at three service levels, and check the transfer estimates against them.",
    34: "Model the planned entrances and interchange corridors of the GPE stations (Créteil L'Échat: 8 min from the M8 entrance to the line 15 platform).",
    35: "Add the planned feeders as scenarios: IDFM's restructured buses, Tzen 5, Altival, T10 to Clamart.",
    36: "Show isochrones at the best departure minute next to the median over the hour.",
    37: "Read by hand the sources that refuse automated fetches (the line's socio-economic file, the DRIEA note, the EGT sheet).",
    38: "Explain the 4.6% of sampled journeys newly within 40 min on l15s that do not ride line 15.",
}


# ---------------------------------------------------------------- small helpers
def k(v: float, sign: bool = False) -> str:
    """12,469 -> '12k', 1,438 -> '1.4k', 142 -> '0.1k', 1,607,758 -> '1.61 M'."""
    s = "+" if sign and v > 0 else ("−" if v < 0 else "")
    a = abs(float(v))
    if a >= 999_500:
        return f"{s}{a / 1e6:.2f} M"
    if a >= 9_950:
        return f"{s}{a / 1e3:.0f}k"
    if a >= 50:
        t = f"{a / 1e3:.1f}"
        return f"{s}{t[:-2] if t.endswith('.0') else t}k"
    return "0"


def pct(v: float, d: int = 0) -> str:
    return f"{100 * float(v):.{d}f}%"


def prange(a: float, b: float) -> str:
    """0.08, 0.11 -> '8–11%'."""
    return f"{100 * float(a):.0f}–{100 * float(b):.0f}%"


def nice(name: str) -> str:
    """Station names as written on the page."""
    return str(name).replace("L'Echat", "L'Échat").replace(" - ", " – ")


def esc(s) -> str:
    return html.escape(str(s), quote=False)


def table(head: list[str], rows: list[list], caption: str = "", num_from: int = 1, cls: str = "") -> str:
    """An HTML table; columns from ``num_from`` on are right-aligned numbers. Cells are HTML."""
    out = [f'<table class="{cls}">' if cls else "<table>"]
    if caption:
        out.append(f"<caption>{caption}</caption>")
    out.append("<thead><tr>" + "".join(f'<th{" class=n" if i >= num_from else ""}>{h}</th>' for i, h in enumerate(head)) + "</tr></thead><tbody>")
    for r in rows:
        out.append("<tr>" + "".join(f'<td{" class=n" if i >= num_from else ""}>{c}</td>' for i, c in enumerate(r)) + "</tr>")
    out.append("</tbody></table>")
    return "\n".join(out)


def figure(name: str, n: int, alt: str, caption: str, size: tuple[int, int]) -> str:
    return (f'<figure id="fig{n}"><img src="fig/{name}" width="{size[0]}" height="{size[1]}" alt="{esc(alt)}">'
            f"<figcaption><strong>Figure {n}.</strong> {caption}</figcaption></figure>")


# ---------------------------------------------------------------- data
def load() -> dict:
    D: dict = {}
    D["side"] = json.loads((RES / "sideways.json").read_text())["headline"]
    D["local"] = json.loads((RES / "local.json").read_text())
    D["gaps"] = json.loads((RES / "gaps.json").read_text())
    D["feeder_range"] = json.loads((RES / "gaps_feeder_range.json").read_text())
    D["examples"] = json.loads((RES / "sideways_examples.json").read_text())
    for name in ("sideways_by_access", "sideways_origins", "origins", "local_decay_curve", "local_gain_by_access",
                 "local_gain_shares", "local_stations", "local_virtual_feeder_sensitivity", "gaps_cells", "gaps_holes"):
        D[name] = pd.read_csv(RES / f"{name}.csv", low_memory=False)
    z = np.load(RES / "origins_reach.npz")
    assert list(z["networks"]) == NETS and list(z["classes"]) == ["paris", "corridor", "sideways"]
    assert (z["cells"] == D["origins"]["cell"].to_numpy()).all()
    w = D["origins"]["pop"].to_numpy(float)
    reach = z["reach"]
    D["mean"] = {c: {T: {n: float((reach[:, ni, ci, 0, T] * w).sum() / w.sum()) for ni, n in enumerate(NETS)}
                     for T in (30, 35, 40)} for ci, c in enumerate(["paris", "corridor", "sideways"])}
    a = D["side"]["all"]  # the same means in sideways.json
    for T in (30, 35, 40):
        for n in NETS:
            assert abs(D["mean"]["sideways"][T][n] - a[f"side{T}_{n}"]) < 1, (T, n)
        assert abs(D["mean"]["paris"][T]["current"] - a[f"paris{T}_current"]) < 1
    return D


def stations() -> pd.DataFrame:
    """Line 15 South stations in line order (Pont de Sèvres to Noisy - Champs), with grid x, y."""
    from idf_transit import scenarios
    from idf_transit.l15_south import xy

    st = scenarios.stations().loc[list(scenarios.sections_for("l15s")[0].stations)].reset_index()
    st["x"], st["y"] = zip(*[xy(a, b) for a, b in zip(st.lat, st.lon)])
    return st


def north_offset_deg() -> float:
    """Angle of true north from the grid's 'up' (EPSG:3035) at the origin of the gaps study."""
    from idf_transit.l15_south import xy

    x0, y0 = xy(*ORIGIN)
    x1, y1 = xy(ORIGIN[0] + 0.01, ORIGIN[1])
    return float(np.degrees(np.arctan2(x1 - x0, y1 - y0)))


def creteil_minutes(tt_bin: str | None) -> tuple[np.ndarray, np.ndarray]:
    """Median minutes from the Créteil L'Échat origin to every cell on gpe2031 and on current
    (NaN = unreached within the server's horizon): the page's cache, else --tt-bin, else one call."""
    from idf_transit.l15_south import grid

    n = len(grid())
    if TT_CACHE.exists():
        z = np.load(TT_CACHE)
        raw, ref = z["gpe2031"], z["current"]
    elif tt_bin:
        a = np.fromfile(tt_bin, np.uint8)
        assert len(a) == 2 * n, "not a /api/tt body with a reference"
        raw, ref = a[:n], a[n:]
    else:
        from idf_transit.l15_south import tt

        m, r, _ = tt(*ORIGIN, "gpe2031", "current")  # the one query (live server)
        raw, ref = (np.where(np.isnan(v), 255, v).astype(np.uint8) for v in (m, r))
    if not TT_CACHE.exists():
        np.savez_compressed(TT_CACHE, gpe2031=raw, current=ref, origin=np.array(ORIGIN))
    out = []
    for v in (raw, ref):
        f = v.astype(float)
        f[v == 255] = np.nan
        out.append(f)
    return out[0], out[1]


# ---------------------------------------------------------------- figures
def setup_mpl():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.family": "sans-serif", "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
        "font.size": 11, "axes.titlesize": 11.5, "axes.labelsize": 11, "xtick.labelsize": 10.5, "ytick.labelsize": 10.5,
        "legend.fontsize": 10.5, "text.color": INK, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
        "axes.edgecolor": AXIS_C, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": False,
        "grid.color": GRID_C, "grid.linewidth": 0.8, "axes.axisbelow": True, "legend.frameon": False,
        "figure.facecolor": "white", "axes.facecolor": "white", "savefig.facecolor": "white", "figure.dpi": 160,
    })
    return plt


def save(fig, name: str) -> tuple[int, int]:
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / name, dpi=160)
    w, h = fig.get_size_inches()
    import matplotlib.pyplot as plt

    plt.close(fig)
    return round(w * 160), round(h * 160)


def kfmt(v, _=None) -> str:
    return f"{v / 1e3:,.0f}k" if v else "0"


def fig1(D, plt):
    """Residents reached sideways and in Paris at 30/35/40 min on the three networks."""
    from matplotlib.ticker import FuncFormatter

    fig, axes = plt.subplots(1, 2, figsize=(10, 4.7), sharey=True, layout="constrained")
    for ax, cls, title in ((axes[0], "sideways", "Sideways: outside Paris, more than 15° off\nthe origin's own radial corridor"),
                           (axes[1], "paris", "Towards Paris: destinations in Paris\n ")):
        for i, n in enumerate(NETS):
            vals = [D["mean"][cls][T][n] for T in (30, 35, 40)]
            x = np.arange(3) + (i - 1) * 0.28
            ax.bar(x, vals, width=0.26, color=NET_COLOUR[n], label=NET_LABEL[n])
            for xi, v in zip(x, vals):
                ax.text(xi, v + 5e3, f"{v / 1e3:.0f}k", ha="center", va="bottom", fontsize=10, color=INK)
        ax.set_xticks(np.arange(3), ["within 30 min", "within 35 min", "within 40 min"])
        ax.tick_params(axis="x", length=0)
        ax.set_title(title, loc="left", color=INK)
        ax.yaxis.grid(True)
        ax.yaxis.set_major_formatter(FuncFormatter(kfmt))
        ax.set_ylim(0, 370e3)
    axes[0].set_ylabel("Residents reached\n(resident-weighted mean over the 943 origins)")
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, lab, loc="outside upper center", ncols=3, handlelength=1.2, columnspacing=2.2)
    return save(fig, "fig1_sideways_vs_paris.png")


def fig2(D, plt):
    """Sideways gain within 35 min by access type: mean and median, and the GPE yardstick."""
    from matplotlib.ticker import FuncFormatter

    t = D["sideways_by_access"].sort_values("side35_gain", ascending=False).reset_index(drop=True)
    yard = D["side"]["yardsticks"]["petite_couronne_residents_35"]["gain"]
    fig, ax = plt.subplots(figsize=(10, 5.6), layout="constrained")
    y = np.arange(len(t))[::-1].astype(float)
    hb = 0.34
    ax.barh(y + hb / 2 + 0.01, t.side35_gain, height=hb, color=GAIN_RAMP[2], label="mean")
    ax.barh(y - hb / 2 - 0.01, t.side35_gain_median, height=hb, color=GAIN_RAMP[1], label="median")
    for yi, m, md in zip(y, t.side35_gain, t.side35_gain_median):
        box = {"facecolor": "white", "edgecolor": "none", "pad": 1.5}
        ax.text(m + 1500, yi + hb / 2 + 0.01, k(m, True), va="center", fontsize=10.5, bbox=box, zorder=5)
        ax.text(md + 1500, yi - hb / 2 - 0.01, k(md, True) if md >= 50 else "0", va="center", fontsize=10.5, bbox=box, zorder=5)
    labels = [f"{ACCESS_LABEL[a]}\n{o} origins · {k(r)} residents" for a, o, r in zip(t.access, t.origins, t.residents)]
    ax.set_yticks(y, labels)
    for lab, a in zip(ax.get_yticklabels(), t.access):
        lab.set_color(INK)
        if a == BUS_RER:
            lab.set_fontweight("bold")
    ax.tick_params(axis="y", length=0)
    ax.axvline(yard, color=INK, lw=1.2, ls=(0, (4, 3)))
    ax.text(yard + 1500, len(t) - 0.42, f"GPE yardstick, {k(yard, True)}: what the median petite-couronne resident gains\n"
            "within 35 min with the whole GPE (gpe2031 − current, all destinations)", fontsize=10, va="bottom", color=INK)
    ax.set_ylim(-0.6, len(t) + 0.25)
    ax.set_xlim(0, 125e3)
    ax.xaxis.grid(True)
    ax.xaxis.set_major_formatter(FuncFormatter(kfmt))
    ax.set_xlabel("Sideways residents gained within 35 min, + Line 15 South (l15s) − current network\n"
                  "(resident-weighted mean and median over the origins of each type)")
    ax.legend(loc="lower right", handlelength=1.2)
    return save(fig, "fig2_gain_by_access_type.png")


def fig3(D, plt):
    """Map of the 943 origins by sideways gain within 35 min."""
    import matplotlib.patheffects as pe
    from matplotlib.collections import PatchCollection
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.patches import Rectangle

    from idf_transit.l15_south import grid

    g = grid()
    o = D["sideways_origins"]
    x, y = g.cx.to_numpy()[o.cell], g.cy.to_numpy()[o.cell]
    gain = o.pop_sideways_35_gain.to_numpy()
    bounds = [0, 1e3, 10e3, 25e3, 50e3, 100e3, 200e3, 1e9]
    cmap = ListedColormap([ZERO_C] + GAIN_RAMP)
    norm = BoundaryNorm(bounds, cmap.N)
    st = stations()
    x0, x1, y0, y1 = x.min() - 1500, x.max() + 2600, y.min() - 1100, y.max() + 1500
    W = 10.0
    map_h = W * 0.94 * (y1 - y0) / (x1 - x0)
    H = map_h + 1.55
    fig = plt.figure(figsize=(W, H))
    ax = fig.add_axes([0.03, 1.5 / H, 0.94, map_h / H])
    # Paris (département 75) as a background, from the grid
    par = (g.departement.to_numpy() == "75") & (g.cx.to_numpy() > x0) & (g.cx.to_numpy() < x1) & (g.cy.to_numpy() > y0) & (g.cy.to_numpy() < y1)
    ax.add_collection(PatchCollection([Rectangle((a - 100, b - 100), 200, 200) for a, b in zip(g.cx.to_numpy()[par], g.cy.to_numpy()[par])],
                                      facecolor=PARIS_C, edgecolor=PARIS_C, linewidth=0.3, zorder=1))
    half = 180.0
    isb = (o.access == BUS_RER).to_numpy()
    ax.add_collection(PatchCollection([Rectangle((a - half, b - half), 2 * half, 2 * half) for a, b in zip(x, y)],
                                      facecolor=cmap(norm(gain)), edgecolor="#c9c9c9", linewidth=0.3, zorder=2))
    ax.add_collection(PatchCollection([Rectangle((a - half, b - half), 2 * half, 2 * half) for a, b in zip(x[isb], y[isb])],
                                      facecolor="none", edgecolor=INK, linewidth=1.3, zorder=3))
    ax.plot(st.x, st.y, color=INK, lw=1.6, zorder=4)
    ax.scatter(st.x, st.y, s=42, facecolor="white", edgecolor=INK, linewidth=1.4, zorder=5)
    halo = [pe.withStroke(linewidth=3, foreground="white")]
    named = {"Pont de Sèvres": (0, 1150, "center", "bottom"), "Châtillon - Montrouge": (0, 1150, "center", "bottom"),
             "Villejuif Louis Aragon": (-3400, -3100, "center", "top"), "Vitry Centre": (0, 1150, "center", "bottom"),
             "Créteil L'Echat": (300, -1500, "center", "top"), "Champigny Centre": (-1900, 3700, "center", "bottom"),
             "Noisy - Champs": (4600, 3000, "right", "center")}
    for _, s in st.iterrows():
        if s["name"] in named:
            dx, dy, ha, va = named[s["name"]]
            ax.annotate(nice(s["name"]), xy=(s.x, s.y), xytext=(s.x + dx, s.y + dy), ha=ha, va=va, fontsize=10.5, fontweight="bold", color=INK,
                        path_effects=halo, zorder=7, arrowprops={"arrowstyle": "-", "color": INK, "lw": 1.0, "shrinkA": 1, "shrinkB": 5})
    px = g.cx.to_numpy()[par]
    ax.text(np.percentile(px, 55), y1 - 900, "Paris", fontsize=11, color=INK2, ha="center", va="center", style="italic", zorder=6)
    # scale bar, 5 km
    bx, by = x0 + 1000, y0 + 900
    ax.plot([bx, bx + 5000], [by, by], color=INK, lw=3, solid_capstyle="butt", zorder=6)
    ax.text(bx + 2500, by + 350, "5 km", ha="center", va="bottom", fontsize=10.5, path_effects=halo, zorder=7)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for s_ in ax.spines.values():
        s_.set_visible(True)
        s_.set_color(AXIS_C)
    # colour bar (binned) and the key of the outline
    cax = fig.add_axes([0.04, 0.80 / H, 0.56, 0.22 / H])
    cb = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="horizontal", spacing="uniform",
                      ticks=bounds[:-1] + [bounds[-1]])
    cb.ax.set_xticklabels(["0", "1k", "10k", "25k", "50k", "100k", "200k", f"{gain.max() / 1e3:.0f}k (max)"])
    cb.outline.set_edgecolor(AXIS_C)
    cb.set_label("Sideways residents gained within 35 min, + Line 15 South (l15s) − current network; binned scale", labelpad=6, loc="left")
    kax = fig.add_axes([0.655, 0.55 / H, 0.33, 0.75 / H])
    kax.axis("off")
    kax.set_xlim(0, 1)
    kax.set_ylim(0, 1)
    kax.add_patch(Rectangle((0.025, 0.62), 0.06, 0.26, facecolor="white", edgecolor=INK, linewidth=1.3))
    kax.text(0.13, 0.75, f"black outline: bus-then-RER origin ({int(isb.sum())})", va="center", fontsize=10.5)
    kax.plot([0.0, 0.11], [0.25, 0.25], color=INK, lw=1.6)
    kax.scatter([0.055], [0.25], s=42, facecolor="white", edgecolor=INK, linewidth=1.4, zorder=3)
    kax.text(0.13, 0.25, "Line 15 South and its 16 stations", va="center", fontsize=10.5)
    counts = np.histogram(gain, bins=bounds)[0]
    return save(fig, "fig3_map_sideways_gain.png"), counts, bounds


def fig4(D, plt):
    """Gain against minutes to a platform, and where the band's residents are."""
    from matplotlib.ticker import FuncFormatter

    c = D["local_decay_curve"]
    b = D["local_gain_by_access"]
    sh = D["local_gain_shares"].set_index("group")
    xs, ys = c.any_min.to_numpy(), c.g_side_pop_35_l15s.to_numpy()
    F = decay_fit(D)
    slope, icpt = F["slope"], F["icpt"]
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 7.4), sharex=True, layout="constrained", height_ratios=[3, 2])
    c35, c40 = GAIN_RAMP[3], GAIN_RAMP[1]
    a1.plot(xs, c.g_side_pop_40_l15s, color=c40, lw=2, marker="o", ms=6, mec="white", mew=1.2, label="sideways residents gained within 40 min")
    a1.plot(xs, ys, color=c35, lw=2, marker="o", ms=6, mec="white", mew=1.2, label="sideways residents gained within 35 min")
    xf = np.linspace(F["x_from"], F["x_to"], 50)
    a1.plot(xf, np.exp(icpt + slope * xf), color=INK, lw=1.2, ls=(0, (4, 3)),
            label=f"a fit, not data: log-linear, to the 35-min points from {F['x_from']:.1f} to {F['x_to']:.1f} min;\n"
                  f"there the gain halves every {F['half']:.1f} min (closer in: about every {F['near_half']:.0f} min)")
    a1.legend(loc="upper right", handlelength=2.2, labelspacing=0.7)
    a1.yaxis.set_major_formatter(FuncFormatter(kfmt))
    a1.set_ylim(0, 580e3)
    a1.yaxis.grid(True)
    a1.set_ylabel("Sideways residents gained,\nl15s − current (mean of the bin)")
    a1.set_title("Gain with + Line 15 South (l15s) over the current network, by minutes to a platform today", loc="left", color=INK)
    # residents per 2 minutes of access (bins of local_gain_by_access.csv; the end bins are wider)
    edges = []
    for gname in b.group:
        lo, hi = gname.split("-")
        edges.append((float(lo), min(float(hi), 45.0)))
    for (lo, hi), res, gname in zip(edges, b.residents_represented, b.group):
        a2.bar(lo, res / (hi - lo) * 2, width=hi - lo, align="edge", color="#8c8c8c", edgecolor="white", linewidth=1.5)
        if hi - lo != 2:
            lab = f"{gname.replace('-200', '+').replace('-', '–')} min:\n{k(res)} in all"
            a2.text((lo + hi) / 2, res / (hi - lo) * 2 + 4e3, lab, ha="center", va="bottom", fontsize=10, color=INK)
    for T, key in ((10, "within 10 min"), (15, "within 15 min"), (20, "within 20 min")):
        for ax in (a1, a2):
            ax.axvline(T, color=AXIS_C, lw=1, zorder=0)
        a2.text(T - 0.25, 236e3, f"≤ {T} min:\n{pct(sh.residents_share[key])}", ha="right", va="top", fontsize=10.5, color=INK)
    a2.yaxis.set_major_formatter(FuncFormatter(kfmt))
    a2.set_ylim(0, 240e3)
    a2.yaxis.grid(True)
    a2.set_ylabel("Residents of the band\nper 2 min of access time")
    a2.set_xlabel("Minutes to a Line 15 South platform today, by any means (walk or current network, + 2 min street to platform)")
    a2.set_title(f"Where the band's {k(D['local']['population']['band_residents'])} residents are (at 10, 15 and 20 min: the share of residents within that time)",
                 loc="left", color=INK)
    a2.set_xlim(0, 45)
    a2.set_xticks(range(0, 46, 5))
    return save(fig, "fig4_gain_vs_access_minutes.png")


def decay_fit(D, col: str = "g_side_pop_35_l15s") -> dict:
    """How fast the gain falls with minutes to a platform (local_decay_curve.csv): a log-linear fit on
    the points from 9 to 24 min (half-life, slope, intercept, first x fitted) and, closer in, the
    halving time between the first point and the last one under 10 min."""
    c = D["local_decay_curve"]
    xs, ys = c.any_min.to_numpy(), c[col].to_numpy()
    m = (xs >= 9) & (xs <= 24) & (ys > 0)
    slope, icpt = np.polyfit(xs[m], np.log(ys[m]), 1)
    j = int(np.flatnonzero(xs < 10)[-1])
    return {"half": float(-np.log(2) / slope), "slope": float(slope), "icpt": float(icpt), "x_from": float(xs[m][0]), "x_to": float(xs[m][-1]),
            "near_half": float((xs[j] - xs[0]) * np.log(2) / np.log(ys[0] / ys[j])), "y_first": float(ys[0]), "y_near": float(ys[j])}


def band_shares(D) -> pd.DataFrame:
    """Exclusive access bands (within 10, 10-15, 15-20, beyond 20 min) from the cumulative rows."""
    sh = D["local_gain_shares"].set_index("group")
    cols = ["residents_share", "share_g_side_pop_35_l15s", "share_g_all_pop_40_l15s"]
    w10, w15, w20, far = (sh.loc[n, cols] for n in ("within 10 min", "within 15 min", "within 20 min", "beyond 20 min"))
    out = pd.DataFrame({"within 10 min": w10, "10 to 15 min": w15 - w10, "15 to 20 min": w20 - w15, "beyond 20 min": far}).T
    assert (abs(out.sum() - 1) < 0.002).all()
    return out


def fig5(D, plt):
    t = band_shares(D)
    rows = [("residents_share", f"Residents of the band\n({k(D['local']['population']['band_residents'])})"),
            ("share_g_side_pop_35_l15s", "Sideways gain within 35 min\n(l15s − current)"),
            ("share_g_all_pop_40_l15s", "Gain within 40 min, all destinations\n(l15s − current)")]
    fig, ax = plt.subplots(figsize=(10, 3.7), layout="constrained")
    for i, (col, lab) in enumerate(rows):
        left = 0.0
        yy = len(rows) - 1 - i
        for j, band in enumerate(t.index):
            v = 100 * t.loc[band, col]
            ax.barh(yy, v, left=left, height=0.56, color=BAND_RAMP[j], edgecolor="white", linewidth=2, label=band if i == 0 else None)
            txt = f"{v:.0f}%"
            if v >= 6:
                ax.text(left + v / 2, yy, txt, ha="center", va="center", fontsize=11, color="white" if j < 2 else INK, fontweight="bold")
            else:
                ax.text(left + v + 0.8, yy, txt, ha="left", va="center", fontsize=11, color=INK)
            left += v
    ax.set_yticks(range(len(rows)), [r[1] for r in rows][::-1])
    for lab in ax.get_yticklabels():
        lab.set_color(INK)
    ax.tick_params(axis="y", length=0)
    ax.set_xlim(0, 106)
    ax.set_xticks(range(0, 101, 20), [f"{v}%" for v in range(0, 101, 20)])
    ax.spines["left"].set_visible(False)
    ax.set_xlabel("Share of the total")
    fig.legend(loc="outside upper center", ncols=4, handlelength=1.2, columnspacing=2.0,
               title="Minutes to a Line 15 South platform today, by any means")
    return save(fig, "fig5_shares_by_access_band.png")


def fig6(D, plt):
    from matplotlib.ticker import FuncFormatter

    s = D["local_stations"]
    order = list(stations()["name"])
    s = s.set_index("station").loc[order].reset_index()
    fig, ax = plt.subplots(figsize=(10, 7.0), layout="constrained")
    y = np.arange(len(s))[::-1]
    parts = [("res_walk_20", "on foot", WALK_C), ("added_by_bustram_20", "added by bus and tram", BUS_C),
             ("added_by_rail_20", "added by metro and RER", RAIL_C)]
    left = np.zeros(len(s))
    for col, lab, colour in parts:
        ax.barh(y, s[col], left=left, height=0.62, color=colour, edgecolor="white", linewidth=1.5, label=lab)
        left += s[col].to_numpy()
    assert (abs(left - s.res_any_20) < 2).all()
    for yi, tot in zip(y, s.res_any_20):
        ax.text(tot + 1500, yi, k(tot), va="center", fontsize=10.5)
    labels = [f"{nice(n)}   {'+' if r > 1.004 else ''}{100 * (r - 1):.0f}%" for n, r in zip(s.station, s.bustram_over_walk_20)]
    ax.set_yticks(y, labels)
    for lab, r in zip(ax.get_yticklabels(), s.bustram_over_walk_20):
        lab.set_color(INK)
        if r >= 1.35:
            lab.set_fontweight("bold")
    ax.tick_params(axis="y", length=0)
    ax.text(-0.012, 1.012, "Station, and what bus and tram add to its 20-min walk-shed", transform=ax.transAxes, ha="right",
            va="bottom", fontsize=10.5, color=INK2)
    ax.set_xlim(0, 185e3)
    ax.xaxis.grid(True)
    ax.xaxis.set_major_formatter(FuncFormatter(kfmt))
    ax.set_xlabel("Residents within 20 min of the station's platform on the current network\n(number at the end of each bar: total by any means)")
    ax.legend(loc="lower right", handlelength=1.2, title="Reach the platform within 20 min")
    return save(fig, "fig6_station_sheds.png")


def gaps_classes(D, tt_bin):
    """The cells of the Créteil L'Échat map at 35 min: class codes, checked against gaps.json."""
    from idf_transit.l15_south import grid, xy

    T = 35
    g = grid()
    m, _ = creteil_minutes(tt_bin)
    pop, jobs = g["pop"].to_numpy(float), g["jobs"].to_numpy(float)
    cx, cy = g.cx.to_numpy(), g.cy.to_numpy()
    paris = g.departement.to_numpy() == "75"
    G = D["gaps"]["T"]
    for t in (30, 35, 40):
        assert round(pop[m <= t].sum()) == G[str(t)]["reached"]["residents"], f"the isochrone is not the one of gaps.json at {t}"
    ox, oy = xy(*ORIGIN)
    R = G[str(T)]["disc_radius_m"]
    d = np.hypot(cx - ox, cy - oy)
    ok = m <= T
    local = (d <= R) & ~paris
    L = G[str(T)]["envelopes"]["local"]
    assert int(local.sum()) == L["all"]["cells"] and round(pop[local & ok].sum()) == L["reached"]["residents"]
    code = np.zeros(len(g), np.int8)  # 0 not classified
    code[paris] = 1
    un = local & ~ok
    code[un & (pop == 0) & (jobs == 0)] = 2
    code[un & (pop == 0) & (jobs > 0)] = 3
    assert int((code == 2).sum()) == L["unreached_empty"]["cells"] and int((code == 3).sum()) == L["unreached_jobs_only"]["cells"]
    gc = D["gaps_cells"]
    gc = gc[gc.in_local35 & ~(gc.tt <= T)]
    cause = gc.cause35.replace({"transfers": "other"})
    res = {}
    for i, cname in enumerate(CAUSES):
        cells = gc.cell[cause == cname].to_numpy()
        code[cells] = 4 + i
        res[cname] = float(pop[cells].sum())
        want = L["causes"][cname]["residents"] + (L["causes"]["transfers"]["residents"] if cname == "other" else 0)
        assert abs(res[cname] - want) < 2, (cname, res[cname], want)
    assert not (un & (pop > 0) & (code < 4)).any(), "a populated missed cell of the envelope has no cause"
    code[ok] = 8
    return {"code": code, "R": R, "ox": ox, "oy": oy, "res": res, "L": L, "g": g}


def fig7(D, plt, tt_bin):
    import matplotlib.patheffects as pe
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Circle, Patch

    C = gaps_classes(D, tt_bin)
    g, code, R, ox, oy, L = C["g"], C["code"], C["R"], C["ox"], C["oy"], C["L"]
    Wm = R + 1300
    x, y = g.x.to_numpy(), g.y.to_numpy()  # lower-left corners
    xa, ya = np.floor((ox - Wm) / 200) * 200, np.floor((oy - Wm) / 200) * 200
    n = int(2 * Wm / 200) + 1
    ix, iy = ((x - xa) / 200).round().astype(int), ((y - ya) / 200).round().astype(int)
    win = (ix >= 0) & (ix < n) & (iy >= 0) & (iy < n)
    ras = np.zeros((n, n), np.int8)
    ras[iy[win], ix[win]] = code[win]
    colours = ["#ffffff", PARIS_C, EMPTY_C, JOBS_C] + [CAUSE_COLOUR[c] for c in CAUSES] + [NET_COLOUR["gpe2031"]]
    W, H = 10.0, 7.0
    fig = plt.figure(figsize=(W, H))
    side = 6.8
    ax = fig.add_axes([0.01, (H - side) / 2 / H, side / W, side / H])
    ext = [(xa - ox) / 1000, (xa - ox) / 1000 + n * 0.2, (ya - oy) / 1000, (ya - oy) / 1000 + n * 0.2]
    ax.imshow(ras, origin="lower", extent=ext, cmap=ListedColormap(colours), vmin=-0.5, vmax=8.5, interpolation="nearest", zorder=1)
    ax.add_patch(Circle((0, 0), R / 1000, fill=False, color=INK, lw=1.3, ls=(0, (5, 3)), zorder=4))
    st = stations()
    ax.plot((st.x - ox) / 1000, (st.y - oy) / 1000, color=INK, lw=1.6, zorder=5)
    ax.scatter((st.x - ox) / 1000, (st.y - oy) / 1000, s=30, facecolor="white", edgecolor=INK, linewidth=1.2, zorder=6)
    ax.scatter([0], [0], marker="*", s=330, facecolor="white", edgecolor=INK, linewidth=1.4, zorder=8)
    halo = [pe.withStroke(linewidth=3.2, foreground="white")]
    pop = g["pop"].to_numpy(float)
    com = g.commune.astype(str).to_numpy()
    for insee, name in PLACES.items():
        mk = com == insee
        px, py = np.average(g.cx.to_numpy()[mk], weights=pop[mk]), np.average(g.cy.to_numpy()[mk], weights=pop[mk])
        dx, dy = {"Thiais": (-0.7, 0.1), "Choisy": (0.5, -0.5), "Vitry": (-0.3, 0.75), "Champigny": (0.4, -0.5)}.get(name, (0, 0))
        ax.text((px - ox) / 1000 + dx, (py - oy) / 1000 + dy, name, ha="center", va="center", fontsize=11, fontweight="bold", color=INK,
                path_effects=halo, zorder=9)
    ax.text(0.35, -0.75, "origin:\nCréteil L'Échat", fontsize=10, ha="left", va="top", color=INK, path_effects=halo, zorder=9)
    lim = Wm / 1000
    ax.text(-lim + 0.5, lim - 0.5, "Paris", fontsize=11, color=INK2, style="italic", ha="left", va="top", path_effects=halo, zorder=9)
    s0 = st[st["name"] == "Villejuif Louis Aragon"].iloc[0]
    ax.text((s0.x - ox) / 1000 + 0.2, (s0.y - oy) / 1000 - 0.75, "Line 15 South", fontsize=10, ha="left", va="center", color=INK, path_effects=halo,
            zorder=9)
    bx, by = -lim + 0.6, -lim + 0.6
    ax.plot([bx, bx + 2], [by, by], color=INK, lw=3, solid_capstyle="butt", zorder=9)
    ax.text(bx + 1, by + 0.25, "2 km", ha="center", va="bottom", fontsize=10.5, path_effects=halo, zorder=9)
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for s_ in ax.spines.values():
        s_.set_visible(True)
        s_.set_color(AXIS_C)
    res = C["res"]
    handles = [
        Patch(color=NET_COLOUR["gpe2031"], label=f"Reached within 35 min on the\nwhole GPE (gpe2031): {k(L['reached']['residents'])}\n"
              f"residents of the envelope ({pct(L['share_residents_reached'])});\ndrawn inside and outside it"),
        Patch(color="none", label=f"Not reached: {k(L['unreached']['residents'])} residents,\nby main cause"),
        Patch(color=BUS_C, label=f"on a bus or tram, still over\n35 min: {k(res['bus_tram'])}"),
        Patch(color=WALK_C, label=f"walk of over 10 min from a\nrail stop: {k(res['last_mile_walk'])}"),
        Patch(color=RAIL_C, label=f"too far by rail (ride alone\nover 20 min): {k(res['far_rail'])}"),
        Patch(color=OTHER_C, label=f"other (access, transfers):\n{k(res['other'])}"),
        Patch(color="none", label="Not reached, no resident"),
        Patch(color=JOBS_C, label=f"jobs only: {L['unreached_jobs_only']['km2']:.0f} km²"),
        Patch(color=EMPTY_C, label=f"nobody there (no resident,\nno job): {L['unreached_empty']['km2']:.0f} km²"),
        Patch(facecolor=PARIS_C, edgecolor=AXIS_C, label="Paris, not reached (Paris is\nnot part of the envelope)"),
        Patch(facecolor="white", edgecolor=AXIS_C, label="outside the envelope, not\nreached: not classified"),
    ]
    leg = fig.legend(handles=handles, loc="center left", bbox_to_anchor=((side + 0.22) / W, 0.585), fontsize=10, handlelength=1.3,
                     handleheight=1.3, labelspacing=0.7, borderaxespad=0)
    for txt in leg.get_texts():
        if txt.get_text().startswith("Not reached"):
            txt.set_fontweight("bold")
    fig.text((side + 0.22) / W, 0.035, f"Dashed circle: the envelope,\nradius {R / 1000:.2f} km (the disc holding 90%\nof the residents reached within\n"
             "35 min). Star: the origin, at the M8\nentrance. Line and dots: Line 15 South.", fontsize=10, va="bottom", color=INK)
    return save(fig, "fig7_creteil_isochrone_35.png")


def fig8(D, plt):
    from matplotlib.ticker import FuncFormatter

    fig, ax = plt.subplots(figsize=(10, 3.9), layout="constrained")
    Ts = (30, 35, 40)
    for i, T in enumerate(Ts):
        cs = D["gaps"]["T"][str(T)]["envelopes"]["local"]["causes"]
        tot = D["gaps"]["T"][str(T)]["envelopes"]["local"]["unreached"]["residents"]
        vals = {c: cs[c]["residents"] + (cs["transfers"]["residents"] if c == "other" else 0) for c in CAUSES}
        assert abs(sum(vals.values()) - tot) < 3, (T, sum(vals.values()), tot)
        left, yy = 0.0, len(Ts) - 1 - i
        for c in CAUSES:
            v = vals[c]
            ax.barh(yy, v, left=left, height=0.58, color=CAUSE_COLOUR[c], edgecolor="white", linewidth=2, label=CAUSE_LABEL[c] if i == 0 else None)
            if v >= 60e3:
                ax.text(left + v / 2, yy, f"{k(v)} ({pct(v / tot)})", ha="center", va="center", fontsize=10.5, fontweight="bold",
                        color=INK if c == "last_mile_walk" else "white")
            else:
                ax.annotate(f"{CAUSE_LABEL[c].split(' (')[0]}: {k(v)} ({pct(v / tot)})", xy=(left + v / 2, yy + 0.29), xytext=(left + v / 2, yy + 0.41),
                            ha="center", va="bottom", fontsize=10.5, color=INK, arrowprops={"arrowstyle": "-", "color": INK, "lw": 0.9})
            left += v
        ax.text(left + 8e3, yy, f"{k(tot)} missed", va="center", fontsize=10.5)
    ax.set_yticks(range(len(Ts)), [f"within {T} min" for T in Ts][::-1])
    for lab in ax.get_yticklabels():
        lab.set_color(INK)
    ax.tick_params(axis="y", length=0)
    ax.set_xlim(0, 930e3)
    ax.xaxis.grid(True)
    ax.xaxis.set_major_formatter(FuncFormatter(kfmt))
    ax.set_xlabel("Residents of the envelope (the disc holding 90% of the reached residents, without Paris) not reached, by main cause")
    fig.legend(loc="outside upper center", ncols=2, handlelength=1.2, columnspacing=2.0)
    return save(fig, "fig8_causes_of_missed.png")


def options(D) -> list[dict]:
    """The access options of the 'unlock' section, in the order of the page."""
    V = D["local"]["virtual_feeder"]
    s = D["local_virtual_feeder_sensitivity"].set_index(["kmh", "headway_min"])
    rows = [{"label": "Today", "mean_min": V["today"]["mean_min"], "within15": V["today"]["residents_within_15"], "extra": None, "kind": "today"}]
    for kmh, hw in ((20, 5), (15, 5), (20, 10), (15, 10), (12, 10)):
        r = s.loc[(kmh, hw)]
        rows.append({"label": f"Feeder at {kmh} km/h, every {hw} min", "mean_min": r.mean_min, "within15": r.residents_within_15,
                     "extra": r.est_mean_g_all_pop_40_l15s, "kind": "feeder", "key": f"{kmh}km/h,{hw}min"})
    rows.append({"label": "Bike at 15 km/h, 2 min to park", "mean_min": V["bike"]["mean_min"], "within15": V["bike"]["residents_within_15"],
                 "extra": V["bike"]["est_mean_g_all_pop_40_l15s"], "kind": "bike", "key": "bike 15km/h, 2 min to park"})
    assert V["feeder"]["est_mean_g_all_pop_40_l15s"] == rows[1]["extra"]
    return rows


def fig9(D, plt):
    from matplotlib.patches import Patch
    from matplotlib.ticker import FuncFormatter

    rows = [r for r in options(D) if r["extra"] is not None]
    line = D["local"]["virtual_feeder"]["lattice_measured_mean"]["g_all_pop_40_l15s"]
    fig, ax = plt.subplots(figsize=(10, 4.5), layout="constrained")
    y = np.arange(len(rows))[::-1]
    ax.barh(y, [r["extra"] for r in rows], height=0.56, color=[BUS_C if r["kind"] == "feeder" else BIKE_C for r in rows])
    for yi, r in zip(y, rows):
        ax.text(r["extra"] + 2500, yi, k(r["extra"], True), va="center", fontsize=10.5)
    ax.set_yticks(y, [r["label"] for r in rows])
    for lab in ax.get_yticklabels():
        lab.set_color(INK)
    ax.tick_params(axis="y", length=0)
    ax.axvline(line, color=NET_COLOUR["l15s"], lw=2)
    ax.text(line - 2500, 1.5, f"Line 15 South itself: {k(line, True)}\n(measured, l15s − current)", ha="right", va="center", fontsize=10.5, color=INK)
    ax.set_xlim(0, 250e3)
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.xaxis.grid(True)
    ax.xaxis.set_major_formatter(FuncFormatter(kfmt))
    ax.set_xlabel("Estimated extra residents within 40 min (all destinations), mean per resident of the band\n"
                  "ESTIMATE BY TRANSFER, an upper bound, not a model run")
    fig.legend(handles=[Patch(color=BUS_C, label="virtual bus feeder to the nearest Line 15 South station, crow-fly (speed, headway)"),
                        Patch(color=BIKE_C, label="bike to the same station")],
               loc="outside upper center", ncols=2, handlelength=1.2, columnspacing=2.0)
    return save(fig, "fig9_access_options.png")


# ---------------------------------------------------------------- texts taken from other files
def notes_positions() -> dict:
    """S1-S3 as preregistered in NOTES.md: {'S1': (title, statement, against)} in the notes' words."""
    txt = (ROOT / "NOTES.md").read_text()
    sec = txt.split("## 2026-12-12 — Line 15 South", 1)[1].split("### Results", 1)[0]
    out = {}
    for m in re.finditer(r"^- \*\*(S\d) — (.+?)\*\*(.*?)(?=^- \*\*S\d|^Method:)", sec, re.S | re.M):
        body = " ".join(m.group(3).split())
        stmt, against = body.split("Against it if:")
        out[m.group(1)] = (m.group(2).rstrip("."), stmt.strip(), against.strip())
    assert list(out) == ["S1", "S2", "S3"], list(out)
    return out


def md_inline(s: str) -> str:
    s = esc(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return s


def literature_sources() -> list[dict]:
    """The sources of literature.md with their status there: read / secondary / extract (unverified)."""
    txt = (RES / "literature.md").read_text()
    body, src = txt.split("## Sources", 1)
    status: dict[str, set] = {}
    for m in re.finditer(r"\[([^\]]*)\]", body):
        tag = m.group(1)
        kind = "read" if tag.startswith("read") else "secondary" if tag.startswith("secondary") else "extract" if tag.startswith("extract") else None
        note = "abstract only" if "abstract only" in tag else ""
        for s in re.findall(r"S\d+", tag):
            if kind:
                status.setdefault(s, set()).add(kind + (f" ({note})" if note else ""))
            elif "403" in tag:
                status.setdefault(s, set()).add("not read")
    out = []
    for line in src.strip().splitlines():
        m = re.match(r"- (S\d+) (.+)$", line)
        if not m:
            continue
        sid, rest = m.group(1), m.group(2)
        urls = re.findall(r"https?://\S+", rest)
        label = rest.split(": http", 1)[0]
        st = status.get(sid, set())
        if "over the fetch size limit, not read" in rest or not st:
            st = st | {"not read"}
        if "read" in st and "not read" in st:
            st = st - {"not read"}
        out.append({"id": sid, "label": label, "urls": urls, "status": sorted(st)})
    return out


def tickets() -> list[dict]:
    out = []
    for f in sorted((ROOT / "tickets").glob("003[3-8]-*.md")):
        head = f.read_text().split("---")[1]
        out.append({"id": int(re.search(r"^id: (\d+)", head, re.M).group(1)), "title": re.search(r"^title: (.+)$", head, re.M).group(1),
                    "status": re.search(r"^status: (.+)$", head, re.M).group(1)})
    return out


# ---------------------------------------------------------------- the page
CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; background: #f9f9f9; color: #191919; font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
main { max-width: 900px; margin: 0 auto; padding: 28px 24px 64px; background: #ffffff; }
h1 { font-size: 1.75rem; line-height: 1.25; margin: 0 0 6px; }
h2 { font-size: 1.3rem; margin: 44px 0 10px; padding-top: 14px; border-top: 1px solid #e7e7e7; }
h3 { font-size: 1.05rem; margin: 26px 0 8px; }
p, li { max-width: 78ch; }
.date { color: #666666; margin: 0 0 18px; }
.summary { background: #f4f6f8; border-left: 4px solid #257de0; padding: 12px 16px; margin: 16px 0; }
.summary p { margin: 0; max-width: none; }
ul { padding-left: 22px; }
li { margin: 5px 0; }
figure { margin: 22px 0 26px; }
figure img { width: 100%; height: auto; display: block; border: 1px solid #e7e7e7; }
figcaption { font-size: 0.88rem; color: #444444; margin-top: 8px; }
table { border-collapse: collapse; margin: 14px 0 20px; font-size: 0.9rem; width: 100%; font-variant-numeric: tabular-nums; }
caption { caption-side: top; text-align: left; font-size: 0.88rem; color: #444444; padding-bottom: 6px; }
th, td { padding: 6px 9px; border-bottom: 1px solid #e7e7e7; text-align: left; vertical-align: top; }
th { border-bottom: 2px solid #c2c2c2; font-weight: 600; }
th.n, td.n { text-align: right; white-space: nowrap; }
tr.hl td { background: #fdf1ea; font-weight: 600; }
tr.grp td { background: #f4f6f8; font-weight: 600; }
blockquote { margin: 6px 0; padding: 2px 0 2px 12px; border-left: 3px solid #c2c2c2; color: #333333; }
.verdict { font-weight: 600; }
.note { font-size: 0.88rem; color: #444444; }
.key { display: inline-block; width: 0.8em; height: 0.8em; margin-right: 0.35em; vertical-align: baseline; }
code { font-size: 0.88em; background: #f2f2f2; padding: 1px 4px; border-radius: 3px; }
a { color: #1757ac; }
.tag { font-size: 0.8rem; padding: 1px 6px; border-radius: 3px; background: #eeeeee; color: #333333; white-space: nowrap; }
.tag.read { background: #e2f3e5; } .tag.unv { background: #fdecc8; } .tag.sec { background: #e6e9f8; }
"""


def build_html(D: dict, sizes: dict, extra: dict) -> str:
    S, Lc, G = D["side"], D["local"], D["gaps"]
    a, s1 = S["all"], S["s1"]
    mean = D["mean"]
    acc = D["sideways_by_access"].set_index("access")
    br = acc.loc[BUS_RER]
    yard = S["yardsticks"]["petite_couronne_residents_35"]["gain"]
    prof = S["mechanism"]["profile_bus_rer"]
    prof8 = S["mechanism"]["profile_bus_rer_gain35_gt50k"]
    sh = D["local_gain_shares"].set_index("group")
    F35, F40 = decay_fit(D), decay_fit(D, "g_all_pop_40_l15s")
    decay_txt = (f"beyond about 10 min from a platform the gain halves with every {F35['half']:.0f} min more; closer in it falls more slowly "
                 f"({k(F35['y_first'], True)} under 6 min, {k(F35['y_near'], True)} at 8–10 min)")
    band = Lc["population"]["band_residents"]
    bat = Lc["band_access_today"]
    V = Lc["virtual_feeder"]
    line40 = V["lattice_measured_mean"]["g_all_pop_40_l15s"]
    opts = options(D)
    opt = {r["label"]: r for r in opts}
    f205, f1510, f1210 = opt["Feeder at 20 km/h, every 5 min"], opt["Feeder at 15 km/h, every 10 min"], opt["Feeder at 12 km/h, every 10 min"]
    G35 = G["T"]["35"]
    L35 = G35["envelopes"]["local"]
    L40 = G["T"]["40"]["envelopes"]["local"]
    we = G["window_effect"]
    rob = G["robustness"]
    reach35 = [G35["reached"]["residents"]] + [r["35"]["reached_residents"] for r in rob]
    bus35 = [L35["causes"]["bus_tram"]["share_residents"]] + [r["35"]["local_causes_share"]["bus_tram"] for r in rob]
    walk35 = [L35["causes"]["last_mile_walk"]["share_residents"]] + [r["35"]["local_causes_share"]["last_mile_walk"] for r in rob]
    pos = notes_positions()
    north = extra["north"]
    P: list[str] = []
    add = P.append

    # ---- 1. title and summary
    add("<h1>Line 15 South: who gains, how far from the stations, and why its isochrones have gaps</h1>")
    add('<p class="date">2026-12-12 · Line 15 South study · figures from <code>results/l15_south/</code>, drawn by <code>scripts/l15_south_page.py</code></p>')
    add('<div class="summary"><p>'
        f"Three positions about Line 15 South (Pont de Sèvres – Noisy-Champs), written down before any test, were checked from {a['origins']} origins "
        f"within 3.5 km of its stations, a band of {k(band)} residents, on three networks: the current network, + Line 15 South (l15s) and the whole GPE (gpe2031). "
        f"Line 15 South about doubles the residents an origin reaches sideways, between suburbs ({k(mean['sideways'][35]['current'])} → {k(mean['sideways'][35]['l15s'])} within 35 min, "
        f"mean over the origins), and adds {pct(a['paris35_gain'] / a['paris35_current'])} towards Paris ({k(mean['paris'][35]['current'])} → {k(mean['paris'][35]['l15s'])}). "
        f"The places that reach Paris by a bus and then an RER are not the ones that gain: {k(br.side35_gain, True)} on average and a median of 0, "
        f"because they are also far from the new line ({prof['min_to_nearest_l15s_station_current']:.0f} min from a platform on average). "
        f"{decay_txt[0].upper() + decay_txt[1:]}: the {pct(sh.residents_share['beyond 20 min'])} of residents who are over 20 min away get {pct(sh.share_g_side_pop_35_l15s['beyond 20 min'])} of it. "
        f"From Créteil L'Échat on the whole GPE, {pct(L35['share_residents_reached'])} of the residents of the 35-min envelope are reached; of the {k(L35['unreached']['residents'])} missed, "
        f"{pct(L35['causes']['bus_tram']['share_residents'])} are on a bus or tram that is too slow or too infrequent, and {pct(L35['share_unreached_area_empty'])} of the unreached area is empty land. "
        f"By a first-order transfer (not a model run), a feeder at 20 km/h every 5 min would add about as much reach as the line itself "
        f"({k(f205['extra'], True)} against {k(line40, True)} residents within 40 min per band resident), and one at 15 km/h every 10 min about a quarter of it ({k(f1510['extra'], True)})."
        "</p></div>")

    # ---- 2. claims and verdicts
    add('<h2 id="claims">What was claimed, and the verdicts</h2>')
    add("<p>The positions were stated by the user on 2026-12-12, before any test, and are quoted here from <code>NOTES.md</code> "
        "(section “2026-12-12 — Line 15 South: sideways mobility and the gaps in its isochrones, preregistered”), with what was to count against each.</p>")
    verdict = {
        "S1": ("Mostly wrong by its preregistered criteria; the broader form holds",
               f"Both “against” conditions are met: bus-then-RER places are {pct(s1['top_decile_35_bus_rer']['base_origins'])} of origins but "
               f"{prange(s1['top_decile_30_bus_rer']['share_origins'], s1['top_decile_35_bus_rer']['share_origins'])} of the top decile of sideways gainers, "
               f"and they gain {k(br.side35_gain, True)} within 35 min on average (median 0) against a GPE yardstick of {k(yard, True)}. "
               "The broader form holds: the line's gain is sideways."),
        "S2": ("Mostly wrong; a weaker form holds",
               f"The large changes stay within about 15 min of a platform: the {pct(sh.residents_share['within 15 min'])} of residents within 15 min get "
               f"{pct(sh.share_g_side_pop_35_l15s['within 15 min'])} of the sideways gain. Weaker form: {k(Lc['s2_test']['g_side_pop_35_l15s']['reach doubled (and >= 25,000 residents more)']['residents_walk_gt15'])} "
               "residents beyond a 15-min walk see their sideways reach double, along trams and one metro or RER stop from the line."),
        "S3": ("Partly right",
               f"The gaps are populated ({pct(L35['share_unreached_area_empty'])} of the unreached area is empty at 35 min) and mostly a local-transit matter "
               f"({pct(L35['causes']['bus_tram']['share_residents'])} of missed residents are on a bus or tram), but milder than described "
               f"({pct(L35['missed_flags_share_residents']['near_miss'])} are within 5 min of the cut-off), and station access weighs as much as feeders."),
    }
    rows = []
    for sid in ("S1", "S2", "S3"):
        title, stmt, against = pos[sid]
        rows.append([f"<strong>{sid}</strong><br>{esc(title)}", f"<blockquote>{md_inline(stmt)}</blockquote>",
                     f"<blockquote>{md_inline(against)}</blockquote>", f'<span class="verdict">{verdict[sid][0]}.</span> {verdict[sid][1]}'])
    add(table(["Position", "As preregistered (NOTES.md)", "Against it if (NOTES.md)", "Verdict"], rows, num_from=99))

    # ---- 3. method
    add('<h2 id="method">Method</h2><ul>')
    add(f"<li><strong>Origins.</strong> {a['origins']} centres of populated cells (at least 50 residents) outside Paris, on a 400 m lattice, within 3.5 km crow-fly of a Line 15 South station. "
        f"The band holds {k(band)} residents; the origin cells themselves hold {k(Lc['population']['origin_cells_residents'])}. "
        "Section S1 weights each origin by its own cell's residents; section S2 by the band residents nearest to it.</li>")
    add("<li><strong>Three networks.</strong> The current network; + Line 15 South (l15s): the current network plus Line 15 South; the whole GPE (gpe2031). Today's buses on every network.</li>")
    add("<li><strong>Times.</strong> Door to door, transit and walking, on a 200 m grid; the median over the departures of 08:00–09:00 on Tuesday 2026-12-08, in whole minutes. A place is “reached within T” when that median is at most T.</li>")
    add("<li><strong>Sideways.</strong> Seen from an origin, a destination is <em>in Paris</em>; or in the origin's <em>own corridor</em> (outside Paris, within 15° of the origin's bearing as seen from Châtelet, the origin's neighbourhood included); "
        "or <em>sideways</em> (outside Paris and more than 15° away from that bearing).</li>")
    add("<li><strong>Bus-then-RER place.</strong> An origin whose median journeys on the current network to at least 3 of 5 Paris targets (Châtelet, Gare de Lyon, Montparnasse, Saint-Lazare, Place d'Italie) start with a bus and then an RER or Transilien train.</li>")
    add("<li><strong>Minutes to a platform.</strong> The model's median time on the current network between a cell and the nearest Line 15 South station point, plus 2 min from street to platform (the model's value).</li>")
    add("</ul>")

    # ---- 4. S1
    add('<h2 id="s1">S1 — Sideways gains for bus-then-RER places</h2>')
    add(f'<p class="verdict">Verdict: {verdict["S1"][0].lower()}.</p><ul>')
    add(f"<li><strong>The gain is sideways.</strong> Line 15 South multiplies the residents reached sideways by {a['side30_ratio']:.1f} to {a['side40_ratio']:.1f} at 30–40 min "
        f"and adds {pct(a['paris35_gain'] / a['paris35_current'])} towards Paris at 35 min (Figure 1). Sideways jobs within 35 min: {k(a['side35_jobs_current'])} → {k(a['side35_jobs_current'] + a['side35_jobs_gain'])}.</li>")
    add(f"<li><strong>It is concentrated.</strong> The median origin gains {k(a['side35_gain_median'], True)} sideways residents within 35 min, the upper quartile {k(a['side35_gain_q3'], True)}; "
        f"{pct(a['side35_gt50k'])} of residents gain over 50k. Of the top decile of gainers, {pct(s1['top_decile_35_within_1km_of_L15S']['share_origins'])} are within 1 km of a station "
        f"({pct(s1['top_decile_35_within_1km_of_L15S']['base_origins'])} of all origins are).</li>")
    add(f"<li><strong>Bus-then-RER places exist but are not the big gainers.</strong> {int(br.origins)} of {a['origins']} origins ({pct(s1['top_decile_35_bus_rer']['base_origins'])}), "
        f"{k(br.residents)} residents ({pct(br.residents / a['residents'])}), {br.chatelet_min_current:.0f} min from Châtelet. They gain {k(br.side35_gain, True)} sideways residents within 35 min on average, median 0, "
        f"against {k(a['side35_gain'], True)} for all origins and {k(acc.loc['walk→metro'].side35_gain, True)} for walk-then-metro places (Figure 2).</li>")
    add("</ul>")
    add(figure("fig1_sideways_vs_paris.png", 1, "Grouped bars: residents reached sideways and in Paris within 30, 35 and 40 minutes on the three networks.",
               "Residents reached within 30, 35 and 40 min, sideways (left) and in Paris (right), on the current network, + Line 15 South (l15s) and the whole GPE (gpe2031). "
               f"Resident-weighted means over the {a['origins']} origins (weights: residents of the origin's cell); same vertical scale in both panels, from zero. "
               "Source: <code>origins_reach.npz</code> with the weights of <code>origins.csv</code>; the sideways values equal those of <code>sideways.json</code>.", sizes["fig1"]))
    rows = []
    for cls, lab in (("sideways", "Sideways"), ("paris", "In Paris"), ("corridor", "Own corridor")):
        for T in (30, 35, 40):
            m = mean[cls][T]
            rows.append([lab if T == 30 else "", f"{T} min", k(m["current"]), k(m["l15s"]), k(m["gpe2031"]), f"×{m['l15s'] / m['current']:.2f}",
                         k(m["l15s"] - m["current"], True)])
    add(table(["Residents reached", "Within", "current network", "+ Line 15 South (l15s)", "whole GPE (gpe2031)", "l15s / current", "l15s − current"], rows,
              "Resident-weighted means over the 943 origins (<code>origins_reach.npz</code>, <code>origins.csv</code>).", num_from=2))
    add(figure("fig2_gain_by_access_type.png", 2, "Paired horizontal bars: mean and median sideways gain within 35 minutes for six access types, with a reference line at the GPE yardstick.",
               "Sideways residents gained within 35 min with + Line 15 South (l15s) over the current network, by how the origin reaches Paris today: resident-weighted mean and median over the origins of each type, "
               "with the number of origins and the residents of their cells. Bars start at zero. "
               f"Dashed line: the GPE yardstick, {k(yard, True)} residents, the gain within 35 min of the median petite-couronne resident with the whole GPE (gpe2031 − current, all destinations, not only sideways ones). "
               "Source: <code>sideways_by_access.csv</code>; yardstick: <code>sideways.json</code> (“yardsticks”, from <code>results/access/curves.json</code>).", sizes["fig2"]))
    rows = []
    for an, r in D["sideways_by_access"].iterrows():
        row = [ACCESS_LABEL[r.access], int(r.origins), k(r.residents), f"{r.chatelet_min_current:.0f}", f"{r.station_m / 1000:.1f} km", k(r.side35_gain, True),
               k(r.side35_gain_median, True) if r.side35_gain_median >= 50 else "0", k(r.side40_gain, True)]
        rows.append(row)
    t_html = table(["How Paris is reached today", "Origins", "Residents (origin cells)", "Min to Châtelet", "Mean distance to a L15 South station",
                    "Sideways gain within 35 min, mean", "median", "Within 40 min, mean"], rows,
                   "l15s − current; resident-weighted (<code>sideways_by_access.csv</code>).")
    add(t_html.replace(f"<tr><td>{ACCESS_LABEL[BUS_RER]}", f'<tr class="hl"><td>{ACCESS_LABEL[BUS_RER]}'))
    add("<ul>")
    add(f"<li>Bus-then-RER places are {pct(s1['top_decile_35_bus_rer']['base_origins'])} of origins and {pct(s1['top_decile_30_bus_rer']['share_origins'], 1)}, "
        f"{pct(s1['top_decile_35_bus_rer']['share_origins'], 1)} and {pct(s1['top_decile_40_bus_rer']['share_origins'], 1)} of the top decile of sideways gainers at 30, 35 and 40 min (<code>sideways.json</code>, “s1”).</li>")
    add(f"<li>Against the GPE yardstick ({k(yard, True)} within 35 min): {pct(s1['bus_rer_35']['gt_pc_median_gpe_gain'])} of bus-then-RER residents gain more than that sideways with l15s, "
        f"against {pct(s1['all_35']['gt_pc_median_gpe_gain'])} of all origins' residents and {pct(s1['walk_metro_35']['gt_pc_median_gpe_gain'])} of walk-then-metro ones.</li>")
    add(f"<li>Why: far from rail by construction, they are also far from line 15: {prof['station_m'] / 1000:.1f} km crow-fly and {prof['min_to_nearest_l15s_station_current']:.0f} min "
        f"from the nearest Line 15 South station on average. The {prof8['origins']} that gain over 50k at 35 min are {prof8['station_m'] / 1000:.1f} km and {prof8['min_to_nearest_l15s_station_current']:.0f} min away (Figure 3).</li>")
    add("</ul>")
    counts = extra["fig3_counts"]
    blabel = ["under 1k", "1–10k", "10–25k", "25–50k", "50–100k", "100–200k", "over 200k"]
    add(figure("fig3_map_sideways_gain.png", 3, "Map of the 943 origins along Line 15 South, coloured by sideways gain within 35 minutes; bus-then-RER origins outlined in black.",
               f"The {a['origins']} origins (squares on the 400 m lattice), coloured by the sideways residents gained within 35 min with + Line 15 South (l15s) over the current network. "
               "The scale is binned, not linear, so that the many small gains stay visible: "
               + ", ".join(f"{lab}: {int(c)} origins" for lab, c in zip(blabel, counts))
               + f"; gains under 1k are grey and the top bin holds everything from 200k to the maximum, {k(D['sideways_origins'].pop_sideways_35_gain.max())}. "
               f"Black outline: the {int(br.origins)} bus-then-RER origins. Line and white dots: Line 15 South and its 16 stations (straight segments between stations, not the track). Beige: Paris. "
               f"Grid coordinates in metres (EPSG:3035), equal scale both ways; true north points {abs(north):.0f}° to the {'right' if north > 0 else 'left'} of straight up. "
               "Source: <code>sideways_origins.csv</code> (pop_sideways_35_gain, access).", sizes["fig3"]))
    rows = []
    for key, grp in (("bus_rer_large_gain", "Bus-then-RER places that gain a lot"), ("bus_rer_small_gain", "Bus-then-RER places that gain nothing or almost nothing")):
        rows.append([f"@@{grp}"])
        for e in D["examples"][key][:5]:
            rows.append([f"{esc(e['commune_name'])}, stop {esc(e['first_stop'])}", f"{esc(nice(e['station']))}, {e['station_m'] / 1000:.1f} km",
                         esc(e["chatelet_journey"].replace(" > ", " → ")), f"{e['chatelet_current']:.0f}",
                         f"{k(e['pop_sideways_35_current'])} → {k(e['pop_sideways_35_l15s'])}", f"{k(e['pop_sideways_40_current'])} → {k(e['pop_sideways_40_l15s'])}"])
    t_html = table(["Place (commune, first stop)", "Nearest L15 South station", "Journey to Châtelet today (lines, board–alight)", "Min", "Sideways residents within 35 min, current → l15s", "Within 40 min"],
                   rows, "Examples of bus-then-RER origins, as listed in <code>sideways_examples.json</code> (the first five of each list).", num_from=3)
    t_html = re.sub(r"<tr><td>@@(.+?)</td></tr>", r'<tr class="grp"><td colspan="6">\1</td></tr>', t_html)
    add(t_html)
    e0 = D["examples"]["bus_rer_large_gain"][0]
    add(f"<p>The example that fits S1 is central Champigny, {e0['station_m']:.0f} m from Champigny Centre: today bus 108 then RER A, {e0['chatelet_current']:.0f} min to Châtelet, "
        f"{k(e0['pop_sideways_35_current'])} sideways residents within 35 min; with l15s, {k(e0['pop_sideways_35_l15s'])}.</p>")
    sen = S["sensitivity"]
    rows = []
    for key, lab in (("sideways10_35", "10° corridor"), ("sideways_35", "15° corridor (the convention used here)"), ("sideways30_35", "30° corridor"),
                     ("outside_35", "Every destination outside Paris")):
        r = sen[key]
        rows.append([lab, k(r["gain_mean"], True), k(r["gain_bus_rer"], True), f"{r['spearman_with_15deg']:.2f}", pct(r["top_decile_bus_rer"], 1)])
    add(table(["Definition of “sideways”", "Mean gain within 35 min, all origins", "Bus-then-RER origins", "Rank correlation of origins with the 15° result",
               "Bus-then-RER share of the top decile"], rows,
              f"Sensitivity of the claim to the definition (<code>sideways.json</code>, “sensitivity”). With 10° or with every destination outside Paris the mean gain moves by "
              f"{prange(sen['sideways10_35']['gain_mean'] / sen['sideways_35']['gain_mean'] - 1, sen['outside_35']['gain_mean'] / sen['sideways_35']['gain_mean'] - 1)} and the ranking stays; "
              "with 30° the gain about halves and bus-then-RER places fall further behind."))
    opens_r, opens_j = list(S["opens_residents_35_all_origins"])[:7], list(S["opens_jobs_35_all_origins"])[:5]
    add(f"<p>What comes within 35 min (<code>sideways.json</code>): residents of {', '.join(esc(c) for c in opens_r)}; jobs in {', '.join(esc(c) for c in opens_j)}.</p>")

    # ---- 5. S2
    T2 = Lc["s2_test"]["g_side_pop_35_l15s"]
    add('<h2 id="s2">S2 — Local connectivity beyond walking distance</h2>')
    add(f'<p class="verdict">Verdict: {verdict["S2"][0].lower()}.</p>')
    add(f"<p>Here each origin stands for the band residents nearest to it (all but {k(Lc['population']['unrepresented'])} of the band's {k(band)}); gains are + Line 15 South (l15s) minus the current network.</p><ul>")
    add(f"<li><strong>{decay_txt[0].upper() + decay_txt[1:]}.</strong> Sideways residents within 35 min: a log-linear fit on the points from {F35['x_from']:.1f} to {F35['x_to']:.1f} min gives a halving every {F35['half']:.1f} min; "
        f"between the first point and 8–10 min the gain halves in about {F35['near_half']:.0f} min. For all destinations within 40 min, beyond 10 min the gain halves about every {F40['half']:.0f} min (Figure 4).</li>")
    add(f"<li><strong>Half the band is out of range.</strong> {pct(sh.residents_share['beyond 20 min'])} of its residents are over 20 min from a platform by any means; they get {pct(sh.share_g_side_pop_35_l15s['beyond 20 min'])} of the sideways gain at 35 min. "
        f"The {pct(sh.residents_share['within 15 min'])} within 15 min get {pct(sh.share_g_side_pop_35_l15s['within 15 min'])}; the {pct(sh.residents_share['within 10 min'])} within 10 min get {pct(sh.share_g_side_pop_35_l15s['within 10 min'])} (Figure 5).</li>")
    add("</ul>")
    add(figure("fig4_gain_vs_access_minutes.png", 4, "Two panels over minutes to a platform: the sideways gain within 35 and 40 minutes falling with access time, and the residents of the band per two minutes of access time.",
               "Top: sideways residents gained with + Line 15 South (l15s) over the current network, within 35 min and within 40 min, against the minutes to a Line 15 South platform today "
               "(mean of each access-time bin, weighted by the residents the origins stand for, made non-increasing; linear scale from zero). "
               f"The dashed line is a fit, not data: log-linear, on the 35-min points from {F35['x_from']:.1f} to {F35['x_to']:.1f} min, where the gain halves every {F35['half']:.1f} min; "
               f"it is not drawn closer in, where the gain falls more slowly ({k(F35['y_first'], True)} under 6 min, {k(F35['y_near'], True)} at 8–10 min: a halving in about {F35['near_half']:.0f} min). "
               f"Bottom: the band's {k(band)} residents by the same minutes, as residents per 2 min of access time; the first bin (0–6 min) and the last two (30–35 min, 35 min and over, drawn to 45) are wider, with their totals written. "
               "Source: <code>local_decay_curve.csv</code> (top), <code>local_gain_by_access.csv</code> and <code>local_gain_shares.csv</code> (bottom); the fit is computed by this page's script from <code>local_decay_curve.csv</code>.", sizes["fig4"]))
    rows = [[g_.replace("-200", " and over").replace("-", "–"), int(o_), k(r_), k(g35, True) if g35 >= 50 else "0", k(g40, True) if g40 >= 50 else "0"]
            for g_, o_, r_, g35, g40 in zip(D["local_gain_by_access"].group, D["local_gain_by_access"].origins, D["local_gain_by_access"].residents_represented,
                                            D["local_gain_by_access"].g_side_pop_35_l15s, D["local_gain_by_access"].g_side_pop_40_l15s)]
    add(table(["Minutes to a platform today (any means)", "Origins", "Residents", "Sideways residents gained within 35 min", "Within 40 min"], rows,
              "Mean gain of each bin, l15s − current (<code>local_gain_by_access.csv</code>)."))
    bs = band_shares(D)
    add(figure("fig5_shares_by_access_band.png", 5, "Three stacked bars of shares by access band: residents, sideways gain within 35 minutes, gain within 40 minutes to all destinations.",
               "Share of the band's residents, of the sideways gain within 35 min and of the gain within 40 min to all destinations (both l15s − current), by minutes to a Line 15 South platform today. "
               f"Half the residents (beyond 20 min, grey) get {pct(bs.loc['beyond 20 min', 'share_g_side_pop_35_l15s'])} of the sideways gain. "
               "Source: <code>local_gain_shares.csv</code> (rows “within 10 / 15 / 20 min” and “beyond 20 min”, differenced into exclusive bands).", sizes["fig5"]))
    st_ = D["local_stations"]
    five = [nice(n) for n in st_.sort_values("bustram_over_walk_20", ascending=False).station[:5]]
    assert (st_.bustram_over_walk_20 >= 1.35).sum() == 5
    none_ = st_[st_.added_by_bustram_20 == 0].station.map(nice).tolist()
    small = st_[(st_.added_by_bustram_20 > 0) & (st_.bustram_over_walk_20 <= 1.02)]
    add(figure("fig6_station_sheds.png", 6, "Stacked horizontal bars per station: residents within 20 minutes of the platform on foot, added by bus and tram, added by metro and RER.",
               "Residents within 20 min of each station's platform on the current network: on foot, added by bus and tram, added by metro and RER; stations in line order. "
               "Beside each name: what bus and tram add to the 20-min walk-shed, in % (bold where 35% or more). The sheds of neighbouring stations overlap, so the bars do not add up to the band. "
               "Source: <code>local_stations.csv</code> (res_walk_20, added_by_bustram_20, added_by_rail_20, bustram_over_walk_20).", sizes["fig6"]))
    fm = Lc["feeders"]["bus_tram_feeder_medians"]
    add("<ul>")
    add(f"<li><strong>Today's buses barely extend the stations.</strong> {k(bat['shed_bus_tram'])} residents ({pct(bat['shed_bus_tram'] / bat['residents'], 1)} of the band) reach a platform faster by bus or tram than on foot. "
        f"Residents within 20 min of a platform: {k(bat['walk_le_20'])} on foot, {k(bat['bustram_le_20'])} with bus and tram, {k(bat['any_le_20'])} with metro and RER too. "
        f"Bus and tram add 35% or more to the 20-min walk-shed at five stations ({', '.join(five)}), nothing at {', '.join(none_)}, and "
        f"{' and '.join(f'{k(r.added_by_bustram_20)} residents at {nice(r.station)}' for r in small.itertuples())} (Figure 6).</li>")
    add(f"<li><strong>A bus feeder trip today goes at walking pace.</strong> Median {fm['door_to_l15_min']:.0f} min from door to platform, {fm['ride_min']:.0f} of them riding "
        f"({fm['ride_kmh_crow']} km/h crow-fly between stops), {fm['pre_board_min']:.0f} before boarding, {fm['to_l15_min']:.0f} from the bus to the platform; door to platform, {fm['door_kmh_crow']} km/h crow-fly "
        f"({fm['journeys']} sampled journeys, <code>local.json</code>, “feeders”).</li>")
    dbl = T2["reach doubled (and >= 25,000 residents more)"]
    add(f"<li><strong>The test.</strong> Yardstick: the median gain within a 10-min walk of a platform, {k(T2['yardstick_walk10_median_gain'], True)} sideways residents within 35 min. "
        f"Of the {k(T2['residents_walk_gt15'])} residents beyond a 15-min walk, {k(T2['at least the walk-shed median']['residents_walk_gt15'])} gain as much and "
        f"{k(T2['at least half of it']['residents_walk_gt15'])} ({pct(T2['at least half of it']['share_of_walk_gt15'], 1)}) half as much.</li>")
    add(f"<li><strong>The weaker form.</strong> {k(dbl['residents_walk_gt15'])} residents beyond a 15-min walk ({pct(dbl['share_of_walk_gt15'])}) see their sideways reach within 35 min double (and grow by at least 25k): "
        "on the T9 in Vitry, the T7 south of Villejuif, the T6 in Châtillon and Clamart, and one metro or RER stop away (L'Haÿ and Chevilly on the M14, Gentilly, Malakoff, Montrouge, Cachan). "
        f"For {k(dbl['of_them_rail_shed'])} of them the fastest way to the platform is a metro or RER, for {k(dbl['of_them_bus_tram_shed'])} a bus or tram, and {k(dbl['of_them_walk_shed'])} walk 15 to 20 min "
        "(<code>local.json</code>, s2_test). Trams and rail carry them, ordinary buses hardly (<code>README.md</code>).</li>")
    stp = Lc["short_trips_l15s"]
    add(f"<li><strong>Short trips barely change.</strong> Residents reached within 20 min: +{pct(stp['all_pop_20']['relative'], 1)}; within 25 min: +{pct(stp['all_pop_25']['relative'], 1)}; within 30 min: +{pct(stp['all_pop_30']['relative'], 1)}; "
        f"{pct(stp['all_pop_20']['share_of_gain_walk_le10'])}, {pct(stp['all_pop_25']['share_of_gain_walk_le10'])} and {pct(stp['all_pop_30']['share_of_gain_walk_le10'])} of that gain is within a 10-min walk of a platform.</li>")
    el = Lc["elsewhere"]
    add(f"<li><strong>Elsewhere.</strong> At {el['origins']} origins 3.5–12 km from the line, the mean gain with l15s is {k(el['mean_g_all_pop_40_l15s'], True)} residents within 40 min; "
        f"{extra['elsewhere_gt20k']} origins gain over 20k ({esc(extra['elsewhere_where'])}).</li>")
    add("</ul>")

    # ---- 6. S3
    add('<h2 id="s3">S3 — The gaps in the isochrone from Créteil L\'Échat</h2>')
    add(f'<p class="verdict">Verdict: {verdict["S3"][0].lower()}.</p>')
    add(f"<p>One origin: a click at the M8 entrance of Créteil L'Échat ({G['origin']['lat']}, {G['origin']['lon']}), on the whole GPE (gpe2031). "
        "The <em>envelope</em> is the disc round the origin that holds 90% of the residents reached within T, without Paris; a <em>missed</em> resident lives in the envelope and is not reached within T. "
        "Each missed cell gets one main cause, the first that applies: the rail ride alone is over T − 15 min; the median journey rides a bus or tram; it ends with a walk of over 10 min from a rail stop; other.</p>")
    add(figure("fig7_creteil_isochrone_35.png", 7, "Map of the 35-minute isochrone from Créteil L'Échat on the whole GPE: reached cells and the unreached cells of the envelope by class.",
               f"The isochrone from Créteil L'Échat at 35 min on the whole GPE (gpe2031), 200 m cells: reached cells, and the unreached cells of the envelope by class, with the residents (or area) of each class in the legend. "
               f"Dashed circle: the envelope, radius {G35['disc_radius_m'] / 1000:.2f} km. Star: the origin. Line and dots: Line 15 South (straight segments between stations). "
               f"One origin only, at the M8 entrance: within 400 m of it, the residents reached within 35 min range from {min(reach35) / 1e6:.2f} M to {max(reach35) / 1e6:.2f} M. "
               f"Grid coordinates in metres (EPSG:3035), equal scale both ways; true north points {abs(north):.0f}° to the {'right' if north > 0 else 'left'} of straight up. "
               "Source: the origin's minutes to every cell (<code>gaps_isochrone_creteil.npz</code>, the server's isochrone, checked against <code>gaps.json</code>), <code>gaps_cells.csv</code> (cause35, in_local35), <code>gaps.json</code> (legend figures).",
               sizes["fig7"]))
    rows = []
    hd = ["", "30 min", "35 min", "40 min"]
    GT = {T: G["T"][str(T)] for T in (30, 35, 40)}
    LT = {T: GT[T]["envelopes"]["local"] for T in (30, 35, 40)}
    rows.append(["Residents reached, whole GPE (current network)"] + [f"{GT[T]['reached']['residents'] / 1e6:.2f} M ({GT[T]['reached_current']['residents'] / 1e6:.2f} M)" for T in (30, 35, 40)])
    rows.append(["Envelope: radius, residents"] + [f"{GT[T]['disc_radius_m'] / 1000:.1f} km, {LT[T]['all']['residents'] / 1e6:.2f} M" for T in (30, 35, 40)])
    rows.append(["Residents of the envelope reached"] + [pct(LT[T]["share_residents_reached"]) for T in (30, 35, 40)])
    rows.append(["Unreached area"] + [f"{LT[T]['unreached']['km2']:.0f} km²" for T in (30, 35, 40)])
    rows.append(["of which nobody there (no resident, no job)"] + [pct(LT[T]["share_unreached_area_empty"]) for T in (30, 35, 40)])
    rows.append(["Residents missed"] + [k(LT[T]["unreached"]["residents"]) for T in (30, 35, 40)])
    add(table(hd, rows, "The isochrone and its envelope (<code>gaps.json</code>, envelope “local”).", num_from=1))
    add(figure("fig8_causes_of_missed.png", 8, "Stacked horizontal bars: residents of the envelope missed at 30, 35 and 40 minutes, by main cause.",
               "Residents of the envelope not reached from Créteil L'Échat on the whole GPE (gpe2031) within 30, 35 and 40 min, by main cause (the first that applies, in the order: too far by rail, on a bus or tram, long final walk, other). "
               "“Other” includes the few cells whose journey has three rail rides or more "
               f"({k(L35['causes']['transfers']['residents'])} residents at 35 min). The envelope grows with the time limit, which is why the total does not fall. Bars start at zero. "
               "Source: <code>gaps.json</code> (T → envelopes → local → causes).", sizes["fig8"]))
    rows = []
    for T in (30, 35, 40):
        w = we[str(T)]["local"]
        rows.append([f"{T} min", k(LT[T]["unreached"]["residents"]), pct(LT[T]["missed_flags_share_residents"]["near_miss"]),
                     pct(w["within_T_at_best_minute"] / w["missed_residents"]), f"{w['mean_median_minus_best_bus_tram']:.1f} min"])
    add(table(["Limit T", "Residents missed", "of which within 5 min of the cut-off (reached within T + 5)", "of which within T at the best departure minute",
               "Median minus best minute, cells behind a bus or tram"], rows,
              "How close the missed residents are (<code>gaps.json</code>: missed_flags_share_residents.near_miss; window_effect → local)."))
    hol = D["gaps_holes"].set_index("hole")
    rows = []
    for name, lab, mech in HOLES:
        r = hol.loc[name]
        rows.append([f"{lab} ({k(r.residents_in_routed_area)})"] + [f"{k(r[f'missed{T}'])} ({k(r[f'missed{T}_current'])})" for T in (30, 35, 40)] + [mech])
    add(table(["Place (residents)", "30 min", "35 min", "40 min", "Mechanism at 35 min"], rows,
              "The named holes: residents missed on the whole GPE (gpe2031), and in brackets on the current network (<code>gaps_holes.csv</code>; mechanisms from the journeys, as written in <code>README.md</code>).", num_from=1)
        .replace("<th class=n>Mechanism", "<th>Mechanism").replace('<td class=n>' + HOLES[0][2], "<td>" + HOLES[0][2]))
    lu = L35["unreached_empty_landuse_km2"]
    how = L35["reached_how_residents"]
    bm = L35["bus_of_missed"]
    r0 = rob[0]
    fs = {f["first_stop"]: f["walk_min"] for f in G["first_stops"]}
    add("<ul>")
    add(f"<li><strong>Not empty land.</strong> {pct(L35['share_unreached_area_empty'])} of the unreached area is empty at 35 min ({pct(LT[30]['share_unreached_area_empty'])} at 30 min, {pct(L40['share_unreached_area_empty'])} at 40): "
        f"{L35['unreached_empty']['km2']:.0f} km², of which woods and parks {lu['park or wood']:.0f}, Orly airport {lu['airport']:.0f}, sports grounds {lu['sports']:.0f}, farmland {lu['farmland']:.0f}, "
        f"rail {lu['railway']:.0f}, industry {lu['industry']:.0f}, cemeteries {lu['cemetery']:.0f}, water {lu['water']:.0f}.</li>")
    add(f"<li><strong>Mostly a local-transit matter.</strong> Of the residents missed at 35 min, {pct(L35['causes']['bus_tram']['share_residents'])} are on a bus or tram and still over the limit "
        f"(a gap of {bm['wait_before_bus_mean']:.0f} min before a {bm['ride_min_mean']:.0f}-min ride of {bm['ride_km_crowfly_mean']:.1f} km, {bm['ride_kmh_crowfly_median']} km/h crow-fly); "
        f"{pct(L35['causes']['last_mile_walk']['share_residents'])} walk over 10 min from a rail stop ({L35['missed_mean_minutes_by_part']['last_mile_walk']['walk_end']:.0f} min on average); "
        f"{pct(L35['causes']['far_rail']['share_residents'])} are too far by rail (Figure 8).</li>")
    add(f"<li><strong>But milder than described.</strong> {pct(L35['missed_flags_share_residents']['near_miss'])} of the missed are within 5 min of the cut-off and "
        f"{pct(we['35']['local']['within_T_at_best_minute'] / we['35']['local']['missed_residents'])} are within 35 min at the best departure minute. "
        f"Vitry and Alfortville are holes at 30 min or on the current network, not at 35–40 min: Vitry's centre misses {k(hol.loc[HOLES[0][0]].missed35_current)} residents today and {k(hol.loc[HOLES[0][0]].missed35)} with the whole GPE. "
        f"The lasting holes are Champigny's interior ({k(hol.loc['Champigny-sur-Marne'].missed35)} missed at 35 min, {k(hol.loc['Champigny-sur-Marne'].missed40)} at 40), Chennevières, Sucy and Thiais: all behind a bus.</li>")
    add(f"<li><strong>Reached places are mostly reached on foot.</strong> {pct(how['rail then walk'] / L35['reached']['residents'])} of the envelope's reached residents by rail then a walk, "
        f"{pct(how['with a bus or tram'] / L35['reached']['residents'])} with a bus or tram.</li>")
    add(f"<li><strong>Station access weighs as much as feeders here.</strong> The click is {fs[chr(67) + 'réteil - L' + chr(39) + 'Échat']:.0f} min from the M8 platform and {fs['Créteil L' + chr(39) + 'Echat']:.0f} min from line 15's. "
        f"From line 15's own station point, {r0['m_from_main']} m away, {r0['35']['reached_residents'] / 1e6:.2f} M residents are within 35 min instead of {G35['reached']['residents'] / 1e6:.2f} M "
        f"({r0['30']['reached_residents'] / 1e6:.2f} M instead of {GT[30]['reached']['residents'] / 1e6:.2f} M at 30 min).</li>")
    add("</ul>")

    # ---- 7. what would unlock
    FR = D["feeder_range"]
    add('<h2 id="unlock">What would unlock Line 15 South</h2>')
    add("<p><strong>These are estimates by transfer and upper bounds, not model runs.</strong> A “virtual feeder” replaces each band resident's time to the platform of the nearest Line 15 South station (crow-fly) by: 3 min walk to a stop + half the headway + crow-fly × 1.3 at the given speed + 2 min to the platform "
        "(a bike: 2 min to park + crow-fly × 1.3 at 15 km/h + 2 min), never worse than today; the reach is then read off the measured curve of gain against minutes to a platform (Figure 4). "
        "No timetable, no capacity, no street is modelled. 20 km/h is a target, not an observed speed: RATP's suburban buses ran at 18.3 km/h in 2000 and 14.9 km/h in 2019 (FNAUT 2024, read; <code>literature.md</code>).</p>")
    add(figure("fig9_access_options.png", 9, "Horizontal bars: estimated extra residents within 40 minutes per band resident for five feeder variants and the bike, with a reference line at the line's own gain.",
               "Estimated extra residents within 40 min (all destinations), mean per resident of the band, for access options to the Line 15 South platforms, on top of + Line 15 South (l15s). "
               "Each resident goes to the Line 15 South station nearest crow-fly (not the best one in time), and keeps today's time when it is shorter. "
               f"Orange line: what the line itself gives over the current network, {k(line40, True)} ({line40:,} as the measured mean over the lattice; {V['today_curve_mean']['g_all_pop_40_l15s']:,} when read off the curve). "
               "Estimates by transfer through the measured decay of the gain with access time: upper bounds, not model runs; 20 km/h is a target (RATP suburban buses: 14.9 km/h in 2019). Bars start at zero. "
               "Source: <code>local_virtual_feeder_sensitivity.csv</code> (feeders), <code>local.json</code> (virtual_feeder: bike, lattice_measured_mean).", sizes["fig9"]))
    rows = []
    for r in opts:
        key = r.get("key")
        cr = f"{pct(FR[f'35|any rail station|3000|{key}'])} / {pct(FR[f'40|any rail station|3000|{key}'])}" if key else "—"
        rows.append([r["label"], f"{r['mean_min']:.1f}", k(r["within15"]), k(r["extra"], True) if r["extra"] is not None else "—", cr])
    add(table(["Access to the platform", "Mean min to a platform", "Band residents within 15 min", "Estimated extra residents within 40 min, per band resident",
               "Créteil L'Échat: missed residents brought within 35 / 40 min"], rows,
              f"Left columns: the band ({k(band)} residents), <code>local.json</code> and <code>local_virtual_feeder_sensitivity.csv</code>. Right column: share of the residents missed from Créteil L'Échat "
              f"({k(FR['35|missed_local_residents'])} at 35 min, {k(FR['40|missed_local_residents'])} at 40) that a feeder from the best rail station within 3 km would bring within the limit "
              "(platform time + half the headway + crow-fly × 1.3 at the given speed + 2 min walk + 1.9 min margin; bike: platform time + 2 min to park + crow-fly × 1.3 at 15 km/h + 1.9 min margin; "
              "<code>gaps_feeder_range.json</code>). Transfers, not model runs."))
    add(f'<p class="note">In the right column the 12 km/h row falls from 35 to 40 min because the envelope grows with the limit: the missed residents are not the same set. '
        f"The range matters: with feeders limited to 1.5 km the 20 km/h, 5-min feeder brings "
        f"{pct(FR['35|any rail station|1500|20km/h,5min'], 1)} / {pct(FR['40|any rail station|1500|20km/h,5min'], 1)} of the missed within 35 / 40 min; with no limit, "
        f"{pct(FR['35|any rail station|1000000000|20km/h,5min'], 1)} / {pct(FR['40|any rail station|1000000000|20km/h,5min'], 1)} (<code>gaps_feeder_range.json</code>).</p>")
    add("<ul>")
    add(f"<li>A feeder at 20 km/h every 5 min would be worth about as much as the line ({k(f205['extra'], True)} against {k(line40, True)}); at 15 km/h every 10 min, about a quarter of it ({k(f1510['extra'], True)}); "
        f"at 12 km/h every 10 min, about today's service, {k(f1210['extra'], True)}.</li>")
    add(f"<li>Frequency counts as much as speed: 15 km/h every 5 min ({k(opt['Feeder at 15 km/h, every 5 min']['extra'], True)}) does better than 20 km/h every 10 min ({k(opt['Feeder at 20 km/h, every 10 min']['extra'], True)}). "
        f"The bike beats every bus variant ({k(opt['Bike at 15 km/h, 2 min to park']['extra'], True)}).</li>")
    add("</ul>")
    rows = []
    for r in V["top10_by_residents_saving_ge_5"]:
        doubt = " <strong>(doubtful: Boulogne has the M9 and M10)</strong>" if (r["station"], r["sector"]) == ("Pont de Sèvres", "N") else ""
        lines = r["today_lines"] if isinstance(r["today_lines"], str) else "—"
        lines = re.sub(r"\((\d+)\)", lambda mm: f"({int(mm.group(1)) / 1e3:.1f}k)" if int(mm.group(1)) >= 50 else "(under 0.1k)", lines)
        rows.append([f"{esc(nice(r['station']))}, {SECTOR.get(r['sector'], r['sector'])}{doubt}", k(r["residents"]), k(r["residents_saving_ge_5"]),
                     f"{r['today_min']:.0f} → {r['feeder_min']:.0f}", esc(lines)])
    add(table(["Corridor (station, sector)", "Residents", "who would save 5 min or more", "Mean min to the platform, today → feeder", "Bus and tram lines that the sector's gaining origins ride today to whichever Line 15 South station they use (residents those origins stand for)"], rows,
              "The ten station × sector corridors with the most residents who would save 5 min or more with a feeder at 20 km/h every 5 min (<code>local.json</code>, virtual_feeder → top10_by_residents_saving_ge_5; "
              "all rows in <code>local_virtual_feeder.csv</code>). Estimates by transfer. Open doubt on the first row: the transfer may overstate what a feeder is worth in Boulogne (ticket #33)."))
    add('<p class="note">In the last column the station ridden to is not always the corridor\'s own: the origins south of Les Ardoines ride the T9 to Vitry Centre.</p>')
    bst = V["by_station"][:3]
    add("<p>By station, all sectors together: " + ", ".join(f"{esc(nice(b['station']))} {k(b['residents_saving_ge_5'])}" for b in bst)
        + " residents would save 5 min or more (<code>local.json</code>, virtual_feeder → by_station). The feeder planned for Bry – Villiers – Champigny, Altival, is put off to about 2034 (Wikipedia, secondary).</p>")

    # ---- 8. caveats, open questions, sources
    add('<h2 id="caveats">Caveats</h2><ul>')
    add("<li>Today's buses on every network: no restructuring around the new stations, no Tzen 5, no Altival.</li>")
    add(f"<li>The median over the hour penalises infrequent buses: cells behind a bus or tram sit {we['30']['local']['mean_median_minus_best_bus_tram']:.0f}–{we['40']['local']['mean_median_minus_best_bus_tram']:.0f} min over their best minute (ticket #36).</li>")
    add("<li>GPE stations have one entrance at the station point, on today's streets: walks around Bry – Villiers – Champigny, Arcueil – Cachan, Villejuif Institut Gustave Roussy and Créteil L'Échat run 2.5–4 min over crow-fly × 1.3 (ticket #34).</li>")
    add(f"<li>One origin for the gaps. Within 400 m of it, reach at 35 min ranges from {min(reach35) / 1e6:.2f} M to {max(reach35) / 1e6:.2f} M. The cause shares are stable "
        f"(bus or tram {prange(min(bus35), max(bus35))}, long final walk {prange(min(walk35), max(walk35))} over the four origins tried); the list of holes shifts by about one 5-min step.</li>")
    add("<li>Feeder and bike figures are transfers and upper bounds, not model runs; bus speeds are crow-fly between stops matched by name; the 15° corridor is a convention; times are whole minutes.</li>")
    add("<li>On this page: the maps join stations by straight lines; Figure 3 uses a binned colour scale; Figure 4's dashed line is a fit on the points beyond 9 min (the gain falls more slowly closer in); station sheds in Figure 6 overlap.</li>")
    add("</ul>")
    add('<h2 id="open">Open questions</h2><ul>')
    for t in extra["tickets"]:
        gist = f" {esc(TICKET_GIST[t['id']])}" if t["id"] in (33, 37, 38) else ""
        add(f"<li><strong>#{t['id']}</strong> ({esc(t['status'])}) — {esc(t['title'])}.{gist}</li>")
    add("</ul>")
    add('<h2 id="sources">Sources</h2>')
    add("<p>Every figure and number of this page about reach, gains and gaps comes from the model (this repository's networks and engine, files in <code>results/l15_south/</code>), not from the literature. "
        "The literature review (<code>results/l15_south/literature.md</code>, 2026-12-12) found <strong>no source that names places reaching Paris only by a bus and then an RER</strong>; the nearest is INSEE-APUR 2015 (S4, read): "
        "Villejuif-IGR, Champigny Centre and Bry-Villiers-Champigny had no heavy transit and below-average transit commuting. "
        "Each source is marked as in the review: <span class=\"tag read\">read</span> the source's text was read; <span class=\"tag sec\">secondary</span> Wikipedia or a page reporting another source; "
        "<span class=\"tag unv\">unverified</span> seen only as a search-engine extract, or not read at all.</p>")
    add("<ul>")
    for s in extra["sources"]:
        tags = []
        for st in s["status"]:
            if st.startswith("read"):
                tags.append(f'<span class="tag read">{esc(st)}</span>')
            elif st == "secondary":
                tags.append('<span class="tag sec">secondary</span>')
            elif st == "extract":
                tags.append('<span class="tag unv">unverified (extract)</span>')
            else:
                tags.append('<span class="tag unv">unverified (not read)</span>')
        links = " ; ".join(f'<a href="{html.escape(u, quote=True)}">link{"" if len(s["urls"]) == 1 else " " + str(i + 1)}</a>' for i, u in enumerate(s["urls"]))
        add(f"<li>{s['id']} · {esc(s['label'])} — {' '.join(tags)} · {links}</li>")
    add("</ul>")
    add('<p class="note">Not found or not readable (ticket #37): the socio-economic file of Line 15 South (pièce H), forecast riders by access mode, time savings by pair, the Val-de-Marne EGT sheet, '
        "the DRIEA accessibility note (its Vitry Centre figures are unverified extracts and are not used here).</p>")
    add('<p class="note">Produced by <code>scripts/l15_south_page.py</code> from <code>results/l15_south/</code> (scripts <code>l15_south_origins.py</code>, <code>l15_south_sideways.py</code>, <code>l15_south_local.py</code>, <code>l15_south_gaps.py</code>). '
        "Findings, definitions and method: <code>results/l15_south/README.md</code>; positions and verdicts: <code>NOTES.md</code>.</p>")

    body = "\n".join(P)
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            "<title>Line 15 South: who gains, how far from the stations, and why its isochrones have gaps</title>\n"
            f"<style>{CSS}</style>\n</head>\n<body>\n<main>\n{body}\n</main>\n</body>\n</html>\n")


def png_size(path: Path) -> tuple[int, int]:
    import struct

    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tt-bin", help="a saved /api/tt body of the Créteil L'Échat origin (gpe2031, ref current), for Figure 7")
    ap.add_argument("--no-figures", action="store_true", help="write index.html only (the figures must exist)")
    a = ap.parse_args()
    D = load()
    FIG.mkdir(parents=True, exist_ok=True)
    extra: dict = {"north": north_offset_deg(), "tickets": tickets(), "sources": literature_sources()}
    o = D["sideways_origins"]
    bounds = [0, 1e3, 10e3, 25e3, 50e3, 100e3, 200e3, 1e9]
    extra["fig3_counts"], extra["fig3_bounds"] = np.histogram(o.pop_sideways_35_gain, bins=bounds)[0], bounds
    e = pd.read_csv(RES / "local_elsewhere_gains.csv")
    big = e[e.g_all_pop_40_l15s > 20e3]
    extra["elsewhere_gt20k"] = len(big)
    extra["elsewhere_where"] = ", ".join(dict.fromkeys(f"{c}" + (f" ({s})" if c == "Orly" else "") for c, s in zip(big.commune, big.rail_station)))
    if not a.no_figures:
        plt = setup_mpl()
        fig1(D, plt)
        fig2(D, plt)
        fig3(D, plt)
        fig4(D, plt)
        fig5(D, plt)
        fig6(D, plt)
        fig7(D, plt, a.tt_bin)
        fig8(D, plt)
        fig9(D, plt)
    names = {"fig1": "fig1_sideways_vs_paris.png", "fig2": "fig2_gain_by_access_type.png", "fig3": "fig3_map_sideways_gain.png",
             "fig4": "fig4_gain_vs_access_minutes.png", "fig5": "fig5_shares_by_access_band.png", "fig6": "fig6_station_sheds.png",
             "fig7": "fig7_creteil_isochrone_35.png", "fig8": "fig8_causes_of_missed.png", "fig9": "fig9_access_options.png"}
    sizes = {kk: png_size(FIG / v) for kk, v in names.items()}
    (PAGE / "index.html").write_text(build_html(D, sizes, extra))
    print(f"wrote {PAGE / 'index.html'} and {len(names)} figures in {FIG}")


if __name__ == "__main__":
    main()
