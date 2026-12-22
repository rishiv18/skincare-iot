"""Report figures for the Smart Skincare Dock (section E of the video, analysis section of the report).

Reads skincare_data.db read-only and writes PNG (300 dpi) + PDF figures and a stats file to docs/figures/.

    .venv\\Scripts\\python scripts\\make_figures.py [--db skincare_data.db]

Figures are sized for one IEEE column (3.5 in wide). Timestamps are shown in UK local time.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "figures"
TZ = "Europe/London"
START = "2026-12-13"          # first day the ESP32 dock logged continuously
RECORDED = "2026-12-21T17:19"  # the routine in the demo video

# Palette: validated categorical slots 1-2 (light surface) plus text and grid inks.
BLUE, ORANGE = "#257de0", "#f47230"
INK, INK2, GRID, BAND = "#191919", "#666666", "#e4e4e4", "#f1f1f1"
COL_W = 3.5

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 7.5, "axes.titlesize": 8, "axes.labelsize": 7.5,
    "xtick.labelsize": 7, "ytick.labelsize": 7, "axes.edgecolor": INK2, "axes.labelcolor": INK,
    "xtick.color": INK2, "ytick.color": INK2, "text.color": INK, "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.axisbelow": True, "lines.linewidth": 1.2, "savefig.dpi": 300, "savefig.bbox": "tight",
    "savefig.pad_inches": 0.03, "legend.frameon": False, "legend.fontsize": 7,
})


def local(s):
    return pd.to_datetime(s, utc=True, format="ISO8601").dt.tz_convert(TZ)


def save(fig, name):
    for ext in ("png", "pdf"):
        fig.savefig(OUT / f"{name}.{ext}")
    plt.close(fig)


def with_gaps(s: pd.Series, gap="10min") -> pd.Series:
    """Insert NaN where samples are further apart than `gap`, so lines break instead of bridging."""
    s = s.sort_index()
    d = s.index.to_series().diff()
    breaks = s.index[d > pd.Timedelta(gap)] - pd.Timedelta("1s")
    return pd.concat([s, pd.Series(np.nan, index=breaks)]).sort_index()


def load(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    r = pd.read_sql("select sampled_at, temperature, humidity, time_quality from readings "
                    "where sampled_at >= ? and time_quality != 'uncertain'", c, params=[START])
    r.index = local(r.sampled_at)
    w = pd.read_sql("select weather_time_utc, temperature_c, humidity_percent from weather_readings "
                    "where weather_time_utc >= ?", c, params=[START])
    w.index = local(w.weather_time_utc)
    w = w[~w.index.duplicated()].sort_index()
    sess = pd.read_sql("select id, routine, started_at, outcome, adherence from sessions", c)
    sess["t"] = local(sess.started_at)
    steps = pd.read_sql(
        "select s.session_id, s.position, s.status, s.started_at, s.resolved_at, s.target_g, s.used_g, "
        "p.name, p.category from session_steps s join bottles b on b.id = s.bottle_id "
        "join products p on p.id = b.product_id", c)
    cov = pd.read_sql("select session_id, product_type, report, duration_s from step_coverage", c)
    wts = pd.read_sql("select sampled_at, grams from weights where sampled_at between ? and ?", c,
                      params=["2026-12-21T17:17", "2026-12-21T17:32"])
    wts.index = local(wts.sampled_at)
    return r.sort_index(), w, sess, steps, cov, wts


def humidity_spikes(rh: pd.Series, above=4.0):
    """Events where 1-min dock RH rises > `above` %RH over its trailing 2-hour median."""
    m = rh.resample("1min").mean().interpolate(limit=5)
    excess = m - m.rolling("120min").median()
    events, last = [], None
    for t, v in excess[excess > above].items():
        if last is None or t - last > pd.Timedelta("30min"):
            events.append({"start": t, "peak": v})
        else:
            events[-1]["peak"] = max(events[-1]["peak"], v)
        last = t
    return events


def fig_week(r, w, sess, stats):
    ri = r[["temperature", "humidity"]].resample("15min").mean()
    j = ri.join(w[["temperature_c", "humidity_percent"]], how="inner").dropna()
    stats["corr_rh_in_out"] = round(j.humidity.corr(j.humidity_percent), 2)
    stats["corr_t_in_out"] = round(j.temperature.corr(j.temperature_c), 2)
    stats["corr_n_15min"] = len(j)
    spikes = humidity_spikes(r.humidity)
    starts = sess.t.sort_values()
    near = [e for e in spikes if ((starts - e["start"]).abs() < pd.Timedelta("20min")).any()]
    stats["rh_spikes"] = len(spikes)
    stats["rh_spikes_near_routine"] = len(near)
    stats["rh_spike_peaks"] = [f"{e['start']:%d %b %H:%M} +{e['peak']:.1f}" for e in spikes]
    stats["indoor_rh_mean_sd"] = [round(r.humidity.mean(), 1), round(r.humidity.std(), 1)]
    stats["outdoor_rh_mean_sd"] = [round(w.humidity_percent.mean(), 1), round(w.humidity_percent.std(), 1)]
    stats["indoor_t_mean_sd"] = [round(r.temperature.mean(), 1), round(r.temperature.std(), 1)]
    stats["outdoor_t_mean_sd"] = [round(w.temperature_c.mean(), 1), round(w.temperature_c.std(), 1)]
    stats["indoor_samples"] = len(r)
    stats["outdoor_samples"] = len(w)

    fig, (a, b) = plt.subplots(2, 1, figsize=(COL_W, 3.0), sharex=True,
                               gridspec_kw={"height_ratios": [1.25, 1], "hspace": 0.18})
    a.plot(with_gaps(w.humidity_percent, "40min"), color=ORANGE, ls=(0, (3, 1.5)), lw=1.1)
    a.plot(with_gaps(r.humidity.resample("5min").mean().dropna()), color=BLUE, lw=0.9)
    for e in spikes:
        a.plot(e["start"], r.humidity.asof(e["start"]) + e["peak"] * 0 + 1.5, marker="v", ms=4,
               color=INK, mec="white", mew=0.6, ls="none")
    a.vlines(starts, 26, 29, color=INK2, lw=0.8)
    a.text(starts.iloc[0], 30, "routines", color=INK2, fontsize=6.5, va="bottom")
    a.set_ylim(25, 102)
    a.set_ylabel("Relative humidity (%)")
    a.text(1.0, 0.93, "outdoor (Open-Meteo)", transform=a.transAxes, ha="right", fontsize=6.5)
    a.text(1.0, 0.18, "dock (SHT31)", transform=a.transAxes, ha="right", fontsize=6.5)
    a.set_title(f"Relative humidity: dock vs outdoor, r = {stats['corr_rh_in_out']} (15-min means)",
                loc="left", fontsize=7)

    b.plot(with_gaps(w.temperature_c, "40min"), color=ORANGE, ls=(0, (3, 1.5)), lw=1.1)
    b.plot(with_gaps(r.temperature.resample("5min").mean().dropna()), color=BLUE, lw=0.9)
    b.set_ylabel("Temperature (°C)")
    b.text(1.0, 0.88, "dock", transform=b.transAxes, ha="right", fontsize=6.5)
    b.text(1.0, 0.05, "outdoor", transform=b.transAxes, ha="right", fontsize=6.5)
    b.xaxis.set_major_locator(mdates.DayLocator(tz=r.index.tz))
    b.xaxis.set_major_formatter(mdates.DateFormatter("%d", tz=r.index.tz))
    b.set_xlabel("December 2026 (UK time)")
    a.legend(handles=[plt.Line2D([], [], color=INK, marker="v", ls="none", ms=4, mec="white")],
             labels=["humidity spike > 4 %RH above 2-h median"], loc="center left", fontsize=6.3, handletextpad=0.2,
             borderaxespad=0.1)
    save(fig, "fig_e1_humidity_week")


def fig_routine(r, wts, steps, sess, stats):
    sid = sess.loc[sess.started_at.str.startswith(RECORDED), "id"].iloc[0]
    st = steps[steps.session_id == sid].sort_values("position").copy()
    st["t0"], st["t1"] = local(st.started_at), local(st.resolved_at)
    t0, t1 = st.t0.min() - pd.Timedelta("2min"), st.t1.max() + pd.Timedelta("2min")
    rh = r.humidity[(r.index >= t0 - pd.Timedelta("10min")) & (r.index <= t1)]
    base = r.humidity[(r.index >= t0 - pd.Timedelta("40min")) & (r.index < st.t0.min())].median()
    stats["recorded_routine_rh_base_peak"] = [round(base, 1), round(rh.max(), 1)]
    stats["recorded_routine_rh_peak_at"] = f"{rh.idxmax():%H:%M:%S}"

    fig, (a, b) = plt.subplots(2, 1, figsize=(COL_W, 2.9), sharex=True,
                               gridspec_kw={"height_ratios": [1, 1], "hspace": 0.15})
    for i, s in enumerate(st.itertuples()):
        for ax in (a, b):
            if i % 2 == 0:
                ax.axvspan(s.t0, s.t1, color=BAND, lw=0, zorder=0)
        dose = "skip" if s.status == "skipped" else (f"{s.used_g:.2f} g" if s.used_g == s.used_g else "")
        label = f"{i + 1}\n{dose}"
        a.text(s.t0 + (s.t1 - s.t0) / 2, 1.02, label, transform=a.get_xaxis_transform(), ha="center",
               va="bottom", fontsize=5.6, color=INK2)
    a.plot(rh, color=BLUE, lw=1.1)
    a.set_ylim(base - 2, rh.max() + 2)
    a.axhline(base, color=INK2, lw=0.7, ls=":")
    a.text(t0, base + 0.4, "40-min baseline", ha="left", va="bottom", fontsize=6, color=INK2)
    a.set_ylabel("Dock RH (%)")
    g = wts.grams[(wts.index >= t0) & (wts.index <= t1)]
    b.plot(g, color=INK, lw=0.8, drawstyle="steps-post")
    b.set_ylabel("Pad load (g)")
    b.set_xlim(t0, t1)
    b.xaxis.set_major_locator(mdates.MinuteLocator(byminute=range(0, 60, 2), tz=r.index.tz))
    b.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=r.index.tz))
    b.set_xlabel("21 Dec 2026 (the routine in the video)")
    save(fig, "fig_e2_routine_fusion")


def fig_dose(steps, stats):
    d = steps.dropna(subset=["used_g", "target_g"]).copy()
    d = d[d.status.isin(["completed", "selected"])]
    d["ratio"] = d.used_g / d.target_g
    stats["dose_n"] = len(d)
    stats["dose_ratio_median"] = round(d.ratio.median(), 2)
    stats["dose_within_25pct"] = int(((d.ratio - 1).abs() <= 0.25).sum())
    cats = {"cleanser": "Cleanser", "serum": "Serum", "moisturiser": "Moisturiser", "eye_cream": "Eye cream"}
    d["cat"] = d.category.map(lambda c: cats.get(c, c.replace("_", " ").capitalize()))
    order = d.groupby("cat").target_g.first().sort_values().index.tolist()

    fig, ax = plt.subplots(figsize=(COL_W, 1.75))
    rng = np.random.default_rng(1)
    for i, cat in enumerate(order):
        sub = d[d.cat == cat]
        tgt = sub.target_g.iloc[0]
        ax.plot([tgt, tgt], [i - 0.32, i + 0.32], color=INK, lw=1.6, solid_capstyle="round")
        y = i + rng.uniform(-0.16, 0.16, len(sub))
        ax.plot(sub.used_g, y, "o", ms=4.5, color=BLUE, mec="white", mew=0.8, ls="none")
    ax.set_yticks(range(len(order)), [f"{c} (n={(d.cat == c).sum()})" for c in order])
    ax.set_ylim(-0.6, len(order) - 0.4)
    ax.set_xlim(0, max(d.target_g.max(), d.used_g.max()) * 1.12)
    ax.set_xlabel("Grams dispensed, measured by the load cell")
    ax.grid(axis="y", visible=False)
    ax.legend(handles=[plt.Line2D([], [], color=BLUE, marker="o", ls="none", ms=4.5, mec="white"),
                       plt.Line2D([], [], color=INK, marker="|", ls="none", ms=8, mew=1.6)],
              labels=["measured dose", "target dose"], loc="lower right", fontsize=6.3, ncol=2,
              handletextpad=0.2, columnspacing=0.8, bbox_to_anchor=(1, 1), borderaxespad=0)
    save(fig, "fig_e3_dose_vs_target")


def fig_coverage(cov, stats):
    rows = []
    for rep in cov.report.dropna():
        j = json.loads(rep)
        if not j.get("total"):
            continue  # tracking failed (no face); excluded
        for area, pct in j["pct"].items():
            rows.append({"area": area, "pct": pct})
    df = pd.DataFrame(rows)
    names = {"forehead": "Forehead", "eyes": "Around eyes", "nose": "Nose", "left_cheek": "Left cheek",
             "right_cheek": "Right cheek", "chin": "Chin & mouth"}
    med = df.groupby("area").pct.median().sort_values()
    stats["coverage_applications"] = int(sum(1 for rep in cov.report.dropna() if json.loads(rep).get("total")))
    stats["coverage_median_by_area"] = med.round(1).to_dict()

    fig, ax = plt.subplots(figsize=(COL_W, 1.95))
    rng = np.random.default_rng(2)
    for i, area in enumerate(med.index):
        v = df[df.area == area].pct
        ax.plot(v, i + rng.uniform(-0.17, 0.17, len(v)), "o", ms=3.6, color=BLUE, alpha=0.75,
                mec="white", mew=0.5, ls="none")
        ax.plot([med[area]] * 2, [i - 0.3, i + 0.3], color=INK, lw=1.6, solid_capstyle="round")
        ax.text(102, i, f"{med[area]:.0f}%", va="center", fontsize=6.5)
    ax.set_yticks(range(len(med)), [f"{names[a]} (n={(df.area == a).sum()})" for a in med.index])
    ax.set_xlim(-3, 110)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xlabel("Area covered per application (%), bar = median")
    ax.grid(axis="y", visible=False)
    save(fig, "fig_e4_coverage_by_area")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "skincare_data.db"))
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    r, w, sess, steps, cov, wts = load(args.db)
    stats = {"data_from": START}
    fig_week(r, w, sess, stats)
    fig_routine(r, wts, steps, sess, stats)
    fig_dose(steps, stats)
    fig_coverage(cov, stats)
    (OUT / "figure_stats.json").write_text(json.dumps(stats, indent=2, default=str))
    print(json.dumps(stats, indent=2, default=str))


if __name__ == "__main__":
    main()
