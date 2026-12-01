"""Build the self-contained HTML report (report.html) and static PNG figures for the README.

Inputs: results/summary.csv, data/lead_tables.json, data/report_events.json,
results/events.csv, results/drivers.json.
"""
from __future__ import annotations

import json
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from common import DATA, FIGURES, RESULTS, ROOT

# Fixed identity colours (dataviz reference palette, light mode), in slot order.
COLORS = {
    "deep": "#2a78d6", "gbm": "#eb6834", "app": "#1baf7a", "persist": "#eda100",
    "ridge": "#e87ba4", "stofs": "#008300", "damped": "#6250d6", "deep_aug": "#e34948", "blend": "#0b0b0b",
}
COLORS_DARK = {
    "deep": "#3987e5", "gbm": "#d95926", "app": "#199e70", "persist": "#c98500",
    "ridge": "#d55181", "stofs": "#0ca30c", "damped": "#9085e9", "deep_aug": "#e66767", "blend": "#eff0ec",
}
LABELS = {
    "deep": "SurgeFormer ensemble", "deep_aug": "SurgeFormer, forecast-error trained", "deep_s0": "SurgeFormer, single seed",
    "deep_aug_s0": "SurgeFormer aug, single seed", "gbm": "LightGBM quantile", "gbm_aug": "LightGBM, forecast-error trained",
    "ridge": "Direct ridge (per lead)", "ridge_aug": "Direct ridge, forecast-error trained",
    "app": "App model (30-day ridge + AR)", "damped": "Damped anomaly", "persist": "Persistence", "tide": "Tide table only",
    "stofs": "NOAA STOFS/ESTOFS + bias fix",
    "deep_v2": "SurgeFormer v2", "deep_aug_v2": "SurgeFormer v2, forecast-error trained", "blend": "Blend (ridge, GBM, SurgeFormer)",
    "ridge_db": "Direct ridge + bias correction (served)", "gbm_db": "LightGBM + bias correction",
    "deep_v2_db": "SurgeFormer v2 + bias correction", "deep_aug_v2_db": "SurgeFormer v2, error-trained + bias correction",
    "blend_db": "Blend + bias correction", "app_db": "App model + bias correction",
}
# Models shown in the ranked tables (others are in results/summary.csv).
TABLE_MODELS = ["blend_db", "deep_v2_db", "deep_aug_v2_db", "ridge_db", "gbm_db", "blend", "deep_v2", "deep_aug_v2",
                "ridge", "gbm", "app", "stofs", "damped", "persist", "tide"]
for k, v in {"ridge_db": "ridge", "gbm_db": "gbm", "deep_v2": "deep", "deep_v2_db": "deep", "deep_aug_v2": "deep_aug",
             "deep_aug_v2_db": "deep_aug", "blend_db": "blend"}.items():
    COLORS.setdefault(k, COLORS.get(v, "#4a4a4a"))
    COLORS_DARK.setdefault(k, COLORS_DARK.get(v, "#d0d0d0"))
FORCING_LABEL = {"perfect": "ERA5 forcing (perfect prognosis)", "gfs": "Archived GFS forecasts",
                 "aifs": "Archived ECMWF AIFS forecasts", "ecmwf": "Archived ECMWF IFS forecasts",
                 "official_vs_perfect": "06z/12z issues, with NOAA guidance", "official_vs_gfs": "06z/12z issues, GFS forcing, with NOAA guidance"}


def fig_lead_skill(lead_tables, key, models, fname, title):
    lt = lead_tables.get(key)
    if not lt:
        return
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    x = np.arange(1, 169)
    for m in models:
        if m not in lt:
            continue
        c = COLORS.get(m, "#898781")
        axes[0].plot(x, np.array(lt[m]["rmse"]) * 100, color=c, lw=2, label=LABELS.get(m, m))
        axes[1].plot(x, np.array(lt[m]["cov80"]) * 100, color=c, lw=2)
    axes[0].set_ylabel("RMSE of SF residual (cm)")
    axes[1].axhline(80, color="#52514e", lw=1)
    axes[1].set_ylabel("80% interval coverage (%)")
    for a in axes:
        a.set_xlabel("lead (h)")
        a.set_xticks([0, 24, 48, 72, 96, 120, 144, 168])
        a.grid(color="#e1e0d9", lw=0.8)
        a.spines[["top", "right"]].set_visible(False)
    axes[0].legend(frameon=False, fontsize=8)
    fig.suptitle(title, x=0.01, ha="left", fontsize=11)
    fig.tight_layout()
    fig.savefig(FIGURES / fname, dpi=130)
    plt.close(fig)


def fig_event(ev, fname, models=("app", "stofs", "ridge", "gbm", "persist")):
    issues = [e for e in ev["issues"] if e["models"]]
    n = len(issues)
    if not n:
        return
    fig, axes = plt.subplots(2, n, figsize=(3.6 * n, 6.2), sharey="row", sharex="col", gridspec_kw={"height_ratios": [1.3, 1]})
    axes = axes.reshape(2, n)
    t0 = pd.Timestamp(ev["t0"])
    obs = np.array([np.nan if v is None else v for v in ev["obs"]])
    robs = np.array([np.nan if v is None else v for v in ev["res_obs"]])
    tide = np.array(ev["tide"])
    hrs = np.arange(len(obs))
    peak = (pd.Timestamp(ev["peak"]) - t0) / pd.Timedelta(hours=1)
    handles = {}
    for col, e in enumerate(issues):
        for row, total in ((0, True), (1, False)):
            ax = axes[row, col]
            add = (lambda d, xs: tide[xs]) if total else (lambda d, xs: 0)

            def series(d, key):
                xs = d["i0"] + 1 + np.arange(len(d[key]))
                return xs, np.array(d[key]) + add(d, xs)
            if "deep" in e["models"]:
                d = e["models"]["deep"]
                xs, a = series(d, "q025"); _, b = series(d, "q975")
                ax.fill_between(xs, a, b, color=COLORS["deep"], alpha=0.10, lw=0)
                xs, a = series(d, "q10"); _, b = series(d, "q90")
                handles["80% / 95% interval"] = ax.fill_between(xs, a, b, color=COLORS["deep"], alpha=0.2, lw=0)
                for mem in d.get("members", []):
                    mm = np.array(mem) + add(d, xs)
                    handles["ensemble members"], = ax.plot(xs, mm, color=COLORS["deep"], lw=0.7, alpha=0.5)
                xs, a = series(d, "median")
                handles[LABELS["deep"]], = ax.plot(xs, a, color=COLORS["deep"], lw=2.2)
                ax.axvline(d["i0"], color="#898781", lw=1)
            for m in models:
                if m in e["models"]:
                    xs, a = series(e["models"][m], "median")
                    handles[LABELS[m]], = ax.plot(xs, a, color=COLORS[m], lw=1.4)
            if total:
                handles["Tide table"], = ax.plot(hrs, tide, color="#898781", lw=1)
                handles["Observed"], = ax.plot(hrs, obs, color="#0b0b0b", lw=1.6)
            else:
                ax.axhline(0, color="#898781", lw=1)
                ax.plot(hrs, robs, color="#0b0b0b", lw=1.6)
            ax.set_xlim(peak - 80, peak + 30)
            ax.grid(color="#e1e0d9", lw=0.8)
            ax.spines[["top", "right"]].set_visible(False)
            if row == 0:
                ax.set_title(f"issued {e['offset']} h before peak", fontsize=9)
                lo = np.nanmin(obs[int(peak) - 80:int(peak) + 30])
                ax.set_ylim(lo - 0.15, ev["peak_wl"] + 0.4)
            else:
                ticks = [peak - 72, peak - 48, peak - 24, peak, peak + 24]
                ax.set_xticks(ticks)
                ax.set_xticklabels([(t0 + pd.Timedelta(hours=t)).strftime("%d %b\n%H:%M") for t in ticks], fontsize=7)
                w = robs[int(peak) - 80:int(peak) + 30]
                ax.set_ylim(min(-0.1, np.nanmin(w) - 0.1), max(np.nanmax(w), ev["peak_res"]) + 0.25)
    axes[0, 0].set_ylabel("total water level (m MLLW)")
    axes[1, 0].set_ylabel("surge / residual (m)")
    fig.legend(handles.values(), handles.keys(), loc="upper center", ncol=min(5, len(handles)), frameon=False, fontsize=8,
               bbox_to_anchor=(0.5, 0.955))
    fig.suptitle(f"{ev['name']}: San Francisco, peak {ev['peak_wl']:.2f} m MLLW at {ev['peak']} UTC", x=0.01, ha="left", fontsize=11)
    fig.tight_layout(rect=(0, 0, 1, 0.91))
    fig.savefig(FIGURES / fname, dpi=120)
    plt.close(fig)


def fig_drivers(dr):
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.8))
    vb = dr["variance_budget"]
    names = ["> 30 days\n(seasonal, El Niño, sea-level rise)", "1–30 days\n(storms: pressure, wind)", "< 1 day\n(tide–surge interaction)"]
    vals = [vb["slow_gt30d"]["frac"], vb["weather_1_30d"]["frac"], vb["subdaily"]["frac"]]
    axes[0].barh(names[::-1], np.array(vals[::-1]) * 100, color="#2a78d6", height=0.5)
    axes[0].set_xlabel("share of residual variance (%)")
    axes[0].set_title(f"Residual σ = {vb['total_std_cm']:.1f} cm, 1980–2026", fontsize=9)
    m = dr["monthly"]
    t = pd.to_datetime(m["t"])
    axes[1].plot(t, m["res_cm"], color="#2a78d6", lw=1)
    axes[1].set_ylabel("monthly mean residual (cm)")
    axes[1].set_title(f"Monthly mean; ENSO +{dr['enso']['cm_per_degC']:.1f} cm per °C ONI (r = {dr['enso']['corr']:.2f})", fontsize=9)
    lc = dr["lag_correlation"]
    for name, c in (("point_reyes", "#2a78d6"), ("monterey", "#eb6834"), ("port_san_luis", "#1baf7a"),
                    ("los_angeles", "#eda100"), ("north_spit", "#e87ba4"), ("seattle", "#6250d6")):
        if name in lc:
            axes[2].plot(lc[name]["lags"], lc[name]["corr"], color=c, lw=2, label=name.replace("_", " ").title())
    axes[2].set_xlabel("lag (h, positive = other gauge leads SF)")
    axes[2].set_ylabel("correlation, 1–30 day band")
    axes[2].legend(frameon=False, fontsize=7)
    for a in axes:
        a.grid(color="#e1e0d9", lw=0.8)
        a.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(FIGURES / "drivers.png", dpi=120)
    plt.close(fig)


def table_html(S, fold, forcing, cols):
    d = S[(S.fold == fold) & (S.forcing == forcing) & S.model.isin(TABLE_MODELS)].copy()
    if d.empty:
        return ""
    d = d.sort_values("rmse_all")
    head = "".join(f"<th>{c[1]}</th>" for c in cols)
    rows = []
    best = d.iloc[0]["model"]
    for _, r in d.iterrows():
        cells = []
        for key, _, fmt in cols:
            v = r.get(key)
            if key == "model":
                cells.append(f'<td class="name"><span class="sw" style="--c:var(--m-{v}, var(--muted))"></span>{LABELS.get(v, v)}</td>')
            elif v is None or (isinstance(v, float) and math.isnan(v)):
                cells.append("<td>–</td>")
            else:
                cells.append(f"<td>{fmt(v)}</td>")
        cls = ' class="best"' if r["model"] == best else ""
        rows.append(f"<tr{cls}>{''.join(cells)}</tr>")
    n = int(d.iloc[0]["n_issues"])
    return f'<div class="tablewrap"><table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div><p class="caption">{n:,} forecasts scored on identical issue times.</p>'


def _round(o, nd=4):
    """Floats to `nd` decimals (0.1 mm for levels in m), so the page stays small."""
    if isinstance(o, float):
        return round(o, nd) if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _round(v, nd) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_round(v, nd) for v in o]
    return o


def main():
    S = pd.read_csv(RESULTS / "summary.csv")
    lead_tables = json.loads((DATA / "lead_tables.json").read_text())
    events = json.loads((DATA / "report_events.json").read_text())
    ev_table = pd.read_csv(RESULTS / "events.csv") if (RESULTS / "events.csv").exists() else pd.DataFrame()
    drivers = json.loads((RESULTS / "drivers.json").read_text())
    extra = json.loads((RESULTS / "extra.json").read_text()) if (RESULTS / "extra.json").exists() else {}

    # Static figures.
    best = ["app", "ridge_db", "gbm_db", "deep_aug_v2_db", "blend_db"]
    fig_lead_skill(lead_tables, "main__perfect", ["tide", "persist", "damped"] + best,
                   "lead_skill_main.png", "Test 2020–2026, ERA5 forcing: RMSE and 80% coverage by lead")
    fig_lead_skill(lead_tables, "main__gfs", best,
                   "lead_skill_gfs.png", "Test Jul 2024–Nov 2026, archived GFS forecasts as forcing")
    fig_lead_skill(lead_tables, "main__aifs", best,
                   "lead_skill_aifs.png", "Test Mar 2025–Nov 2026, archived ECMWF AIFS forecasts as forcing")
    fig_lead_skill(lead_tables, "early__perfect", ["tide", "persist", "damped", "app", "ridge_db", "gbm_db", "blend_db"],
                   "lead_skill_early.png", "Backward test 1980–1991 (trained on 1992–2015), ERA5 forcing")
    for k, ev in enumerate(events):
        fig_event(ev, f"event_{k + 1}.png")
    fig_drivers(drivers)

    pct = lambda v: f"{v * 100:.0f}%"
    cm = lambda v: f"{v * 100:.1f}"
    cols = [("model", "Model", str), ("rmse_1_24", "RMSE 1–24 h (cm)", cm), ("rmse_25_72", "25–72 h", cm),
            ("rmse_73_168", "73–168 h", cm), ("crps_all", "CRPS (cm)", cm), ("cov80", "80% cover", pct),
            ("cov95", "95% cover", pct), ("skill_vs_persist", "MSE skill vs persistence", pct),
            ("skill_vs_app", "vs app", pct)]
    tables = {}
    for fold, forcing in (("main", "perfect"), ("main", "gfs"), ("main", "aifs"), ("main", "official_vs_perfect"), ("main", "official_vs_gfs"), ("early", "perfect")):
        tables[f"{fold}__{forcing}"] = table_html(S, fold, forcing, cols)

    ev_rows = ""
    if len(ev_table):
        pv = ev_table.pivot_table(index=["event", "offset_h"], columns="model", values="err_cm")
        order = [m for m in ["deep", "deep_aug", "gbm", "ridge", "app", "stofs", "damped", "persist", "tide"] if m in pv.columns]
        head = "".join(f"<th>{LABELS.get(m, m)}</th>" for m in order)
        body = []
        for (evn, off), r in pv.iterrows():
            cells = "".join("<td>–</td>" if pd.isna(r.get(m)) else f"<td>{r[m]:+.0f}</td>" for m in order)
            body.append(f"<tr><td class='name'>{evn}</td><td>{off} h</td>{cells}</tr>")
        mean_abs = ev_table.groupby("model")["err_cm"].apply(lambda x: x.abs().mean())
        hit = ev_table.groupby("model")["in_80"].mean()
        cells = "".join(f"<td><b>{mean_abs.get(m, float('nan')):.0f}</b></td>" for m in order)
        hits = "".join(f"<td>{hit.get(m, float('nan')) * 100:.0f}%</td>" for m in order)
        body.append(f"<tr class='sum'><td class='name'>Mean |error|</td><td></td>{cells}</tr>")
        body.append(f"<tr class='sum'><td class='name'>Peak inside 80% band</td><td></td>{hits}</tr>")
        ev_rows = f'<div class="tablewrap"><table><thead><tr><th>Event</th><th>Issued before peak</th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'

    # Only what the skill chart shows (keeps the page small).
    chart_sets = ("main__perfect", "main__aifs", "main__gfs", "main__official_vs_gfs", "early__perfect")
    chart_models = ("tide", "persist", "damped", "app", "stofs", "ridge_db", "gbm_db", "deep_aug_v2_db", "blend_db")
    leads = {k: {m: v for m, v in lead_tables[k].items() if m in chart_models} for k in chart_sets if k in lead_tables}
    drawn = {"deep", "app", "stofs", "ridge", "gbm", "persist"}  # spaghetti (deep members) + EV_MODELS in the template
    for ev in events:
        for iss in ev.get("issues", []):
            iss["models"] = {m: v for m, v in iss["models"].items() if m in drawn}
    payload = {"leads": leads, "events": events, "drivers": {k: drivers[k] for k in ("monthly", "lag_correlation", "variance_budget", "enso")},
               "labels": LABELS, "colors": COLORS, "colorsDark": COLORS_DARK, "summary": S.to_dict("records"), "extra": extra}
    tpl = (ROOT / "scripts" / "report_template.html").read_text()
    html = (tpl.replace("/*__DATA__*/null", json.dumps(_round(payload), separators=(",", ":")).replace("</", "<\\/"))
            .replace("<!--TABLE_MAIN-->", tables["main__perfect"])
            .replace("<!--TABLE_GFS-->", tables["main__gfs"])
            .replace("<!--TABLE_AIFS-->", tables["main__aifs"])
            .replace("<!--TABLE_OFFICIAL-->", tables["main__official_vs_gfs"] or tables["main__official_vs_perfect"])
            .replace("<!--TABLE_OFFICIAL_PERFECT-->", tables["main__official_vs_perfect"])
            .replace("<!--TABLE_EARLY-->", tables["early__perfect"])
            .replace("<!--TABLE_EVENTS-->", ev_rows))
    for k, v in extra.get("text", {}).items():
        html = html.replace(f"<!--{k}-->", v)
    (ROOT / "report.html").write_text("<!doctype html>\n<html lang=\"en\">\n<head>\n" + html.replace("<!--BODY-->", "</head>\n<body>", 1) + "\n</body>\n</html>\n")
    # Artifact variant: the host supplies the document skeleton.
    (DATA / "report_artifact.html").write_text(html.replace("<!--BODY-->", "", 1))
    print("report.html", len(html) // 1024, "KB")


if __name__ == "__main__":
    main()
