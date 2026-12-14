"""
qsbs2025_iref_additions.py

Additional analyses for the revised manuscript
  "Did the 2025 expansion of Qualified Small Business Stock relief move start-up fundraising?
   Early evidence from Form D notices"
(Section 5.5-5.7 and Section 6, Tables 4-6, Figure 4; Supplementary Tables S15-S19, Figure S6).

The script reads the same estimation input as qsbs2025_replication.do (data/clean/offerings.dta, or
the compressed data/clean/offerings.zip) and rebuilds the same analysis sample. Block 0 reproduces
published baseline estimates of the Stata file (they must match to three decimals before anything
else is trusted). The added blocks are:

  A  filing behaviour around the reform (Table 5, Panel A)
  B  counts and amounts with a symmetric reporting window (Table 5, Panel B; Figure S6)
  C  counts by offering size, first-time issuers and the LLC analogue (Table 5, Panel C; Figure 4)
  D  a sharper treatment definition: the high-exposure offering profile (Table 4, Panel A)
  E  common shocks: Form D industry-group x period fixed effects (Table 4, Panel B)
  F  minimum detectable effects (Table 6)
  G  LLC-to-corporation switches of the same issuer (Section 5.6)
  H  instrument placebo: debt-only and equity offerings (Supplementary Table S19)

Estimators reproduce the conventions of the Stata file: PPML as in ppmlhdfe (cluster-robust errors
with the G/(G-1) adjustment), OLS as in reghdfe (singletons dropped; G/(G-1) and (N-1)/(N-K)).

Requirements: Python 3.10+, pandas 2+, numpy, scipy, matplotlib, pyfixest (0.70 used).
    pip install pyfixest matplotlib
Run from the package root:
    python qsbs2025_iref_additions.py
Output: tables/iref_*.csv, tables/iref_numbers.json, figures/fig4_small_first_offerings.png,
        figures/figS6_reporting_window_es.png. Running time: about two minutes.
"""
from __future__ import annotations

import json
import os
import sys
import warnings
import zipfile

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
try:
    import pyfixest as pf
except ImportError:  # pragma: no cover
    sys.exit("pyfixest is required: pip install pyfixest")

ROOT = os.path.dirname(os.path.abspath(__file__))
DCLEAN = os.path.join(ROOT, "data", "clean")
TDIR = os.path.join(ROOT, "tables")
FDIR = os.path.join(ROOT, "figures")
os.makedirs(TDIR, exist_ok=True)
os.makedirs(FDIR, exist_ok=True)

REFORM = pd.Timestamp("2025-07-04")
Q_POST = pd.Period("2025Q3")
M_POST = pd.Period("2025-07")
SSC_PPML = pf.ssc(k_adj=False, G_adj=True)
PLACEBO_Q = pd.period_range("2021Q3", "2024Q3", freq="Q")   # 13 fictitious reform quarters
OUT: dict = {}


# =============================================================================== data
def load_sample() -> pd.DataFrame:
    path = os.path.join(DCLEAN, "offerings.dta")
    if not os.path.exists(path):
        zpath = os.path.join(DCLEAN, "offerings.zip")
        with zipfile.ZipFile(zpath) as z:
            z.extract("offerings.dta", DCLEAN)
    df = pd.read_stata(path, convert_categoricals=False)
    df = df[(df["in_sample"] == 1) & df["qsbs_group"].isin(["eligible", "excluded", "ambiguous"])].copy()
    data_end = df["filing_date"].max()
    df = df[df["event_date"] <= data_end - pd.Timedelta(days=15)].copy()   # 15-day filing-lag tail
    df.attrs["data_end"] = data_end
    df["post"] = (df["event_date"] > REFORM).astype(int)
    df["elig"] = (df["qsbs_group"] == "eligible").astype(int)
    df["ambig"] = (df["qsbs_group"] == "ambiguous").astype(int)
    df["corp"] = (df["entity"] == "corp").astype(int)
    df["ym"] = df["event_date"].dt.to_period("M")
    df["yq"] = df["event_date"].dt.to_period("Q")
    pos = df["amount_sold_180d"].where(df["amount_sold_180d"] > 0)
    df["ln_sold"] = np.log(pos)
    df["ln_sold_orig"] = np.log(df["amount_sold"].where(df["amount_sold"] > 0))
    rr = df["rev_range"].fillna("")
    df["late_rev"] = (rr.str.contains("5,000,001", regex=False) | rr.str.lower().str.contains("over", regex=False)).astype(int)
    df["st_gr"] = df["state"] + "_" + df["qsbs_group"]
    df["st_gr_corp"] = df["st_gr"] + "_" + df["corp"].astype(str)
    df["ep"] = df["elig"] * df["post"]
    df["ecp"] = df["elig"] * df["corp"] * df["post"]
    df["has_sale"] = (df["sale_date_missing"] == 0)
    df["lag_days"] = (df["filing_date"] - df["sale_date"]).dt.days      # NaN when no first-sale date
    df["rev_undisc"] = (df["rev_range"] == "Decline to Disclose").astype(int)
    df["filed15"] = ((df["lag_days"] <= 15) & df["has_sale"]).astype(int)
    a = df["amount_sold_180d"].fillna(0)
    df["size_bin"] = np.select([a <= 0, a < 1e6, a < 1e7], ["zero", "lt1m", "1to10m"], "ge10m")
    df["tech"] = df["industry_raw"].isin(["Other Technology", "Computers", "Telecommunications"]).astype(int)
    # high-exposure profile: stock offered, issuer incorporated within five years, revenue not above USD 5m
    df["he"] = ((df["sec_equity"] == 1) & (df["inc_within_5y"] == 1) & (df["late_rev"] == 0)).astype(int)
    return df


def within_window(df: pd.DataFrame, L: int) -> pd.Series:
    """Notices counted under a symmetric reporting window of L days: filed within L days of the first
    sale, or filed before any sale (no first-sale date reported)."""
    return (~df["has_sale"]) | (df["lag_days"] <= L)


def cell_panel(d, by, period, last, first=None, count_mask=None):
    """State x group (x entity) x period counts, balanced as Stata -fillin- (zeros for empty cells)."""
    d = d[~d["event_date"].between(pd.Timestamp("2025-07-01"), pd.Timestamp("2025-07-04"))]
    d = d[d[period] <= pd.Period(last)]
    if first is not None:
        d = d[d[period] >= pd.Period(first)]
    d = d.assign(one=1 if count_mask is None else count_mask.loc[d.index].astype(int))
    g = d.groupby(by + [period], observed=True)["one"].sum().rename("n").reset_index()
    levels = [sorted(d[c].unique()) for c in by] + [sorted(d[period].unique())]
    full = pd.MultiIndex.from_product(levels, names=by + [period]).to_frame(index=False)
    out = full.merge(g, on=by + [period], how="left")
    out["n"] = out["n"].fillna(0)
    out["cell"] = out[by].astype(str).agg("_".join, axis=1)
    out["t"] = out[period].astype(str)
    return out


def res(m, var, log=True) -> dict:
    b, se = float(m.coef()[var]), float(m.se()[var])
    r = {"b": b, "se": se, "p": float(m.pvalue()[var]), "N": int(m._N)}
    if log:
        r.update(pct=100 * (np.exp(b) - 1), lo=100 * (np.exp(b - 1.96 * se) - 1), hi=100 * (np.exp(b + 1.96 * se) - 1))
    return r


# =============================================================================== designs
def _primary_fit(pc, post_q):
    pc = pc.assign(x=pc["elig"] * (pc["yq"] >= post_q).astype(int))
    return pf.fepois("n ~ x | cell + t", data=pc, vcov={"CRV1": "cell"}, ssc=SSC_PPML)


def primary_counts(df, mask=None, first="2023Q1", entity=1, placebo=False, sub=None):
    """Eligible vs all other operating issuers of one entity type (C-corps by default); state x eligible
    quarterly cells, PPML with cell and quarter FE, clusters = cells. `sub` restricts the offerings
    that enter the panel at all (e.g. one treated sub-industry plus all controls)."""
    d = df[df["corp"] == entity]
    if sub is not None:
        d = d[sub.loc[d.index]]
    pc = cell_panel(d, ["state", "elig"], "yq", "2026Q2", count_mask=None if mask is None else mask)
    r = res(_primary_fit(pc[pc["yq"] >= pd.Period(first)], Q_POST), "x")
    if placebo:
        pl = np.array([float(_primary_fit(pc[(pc["yq"] >= q - 10) & (pc["yq"] <= q + 3)], q).coef()["x"]) for q in PLACEBO_Q])
        r.update(_placebo_stats(r["b"], pl))
    return r


def _ddd_q_fit(pq, post_q, gt="et"):
    pq = pq.assign(x=pq["elig"] * pq["corp"] * (pq["yq"] >= post_q).astype(int))
    pq["et"] = pq["elig"].astype(str) + "_" + pq["t"]
    pq["ct"] = pq["corp"].astype(str) + "_" + pq["t"]
    pq["st_el"] = pq["state"] + "_" + pq["elig"].astype(str)
    fes = f"cell + {gt} + ct" + (" + stt" if "stt" in pq.columns else "")
    return pf.fepois(f"n ~ x | {fes}", data=pq, vcov={"CRV1": "st_el"}, ssc=SSC_PPML)


def ddd_counts_quarterly(df, mask=None, first="2023Q1", broad=False, industry_fe=False, state_fe=False, placebo=False):
    """Quarterly triple difference for counts. Main sample (eligible vs excluded industries) unless broad
    (eligible vs all other industries, including the ambiguous groups). industry_fe: cells are
    state x Form D industry group x entity and industry-group x quarter effects replace eligible x quarter."""
    d = df if broad else df[df["ambig"] == 0]
    by = ["state", "industry_raw", "corp"] if industry_fe else ["state", "elig", "corp"]
    pq = cell_panel(d, by, "yq", "2026Q2", count_mask=None if mask is None else mask)
    if industry_fe:
        pq["elig"] = pq["industry_raw"].map(d.groupby("industry_raw")["elig"].first())
        pq["it"] = pq["industry_raw"] + "_" + pq["t"]
    if state_fe:
        pq["stt"] = pq["state"] + "_" + pq["t"]
    gt = "it" if industry_fe else "et"
    r = res(_ddd_q_fit(pq[pq["yq"] >= pd.Period(first)], Q_POST, gt), "x")
    if placebo:
        pl = np.array([float(_ddd_q_fit(pq[(pq["yq"] >= q - 10) & (pq["yq"] <= q + 3)], q, gt).coef()["x"]) for q in PLACEBO_Q])
        r.update(_placebo_stats(r["b"], pl))
    return r


def ddd_counts_monthly(df, mask=None, last="2026-08"):
    """Monthly triple difference for counts (Table 1, column 5 of the paper)."""
    d = df[df["ambig"] == 0]
    pm = cell_panel(d, ["state", "elig", "corp"], "ym", last, count_mask=None if mask is None else mask)
    pm["x"] = pm["elig"] * pm["corp"] * (pm["ym"] >= M_POST).astype(int)
    pm["et"] = pm["elig"].astype(str) + "_" + pm["t"]
    pm["ct"] = pm["corp"].astype(str) + "_" + pm["t"]
    pm["st_el"] = pm["state"] + "_" + pm["elig"].astype(str)
    return res(pf.fepois("n ~ x | cell + et + ct", data=pm, vcov={"CRV1": "st_el"}, ssc=SSC_PPML), "x")


def _ols_prep(d):
    d = d.copy()
    d["t"] = d["ym"].astype(str)
    d["et"] = d["elig"].astype(str) + "_" + d["t"]
    d["ct"] = d["corp"].astype(str) + "_" + d["t"]
    d["it"] = d["industry_raw"] + "_" + d["t"]
    d["stt"] = d["state"] + "_" + d["t"]
    d["sic"] = d["state"] + "_" + d["industry_raw"] + "_" + d["corp"].astype(str)
    return d


def did_corp(df, y="ln_sold_orig", sub=None, control="all"):
    """C-corporations: eligible vs all other (or excluded-industry) C-corps; state x group and month FE."""
    d = df[df["corp"] == 1]
    if control == "excluded":
        d = d[d["ambig"] == 0]
    if sub is not None:
        d = d[sub.loc[d.index]]
    d = _ols_prep(d[d[y].notna()])
    m = pf.feols(f"{y} ~ ep | st_gr + t", data=d, vcov={"CRV1": "st_gr"}, fixef_rm="singleton")
    return res(m, "ep", log=y.startswith("ln_"))


def ddd_ols(df, y="ln_sold", sub=None, industry_fe=False, state_fe=False):
    """Offering-level triple difference, main sample. Baseline FE: state x group x entity, eligible x month,
    entity x month (Table 2, column 4). industry_fe: state x industry x entity and industry x month."""
    d = df[df["ambig"] == 0]
    if sub is not None:
        d = d[sub.loc[d.index]]
    d = _ols_prep(d[d[y].notna()])
    fes = "sic + it + ct" if industry_fe else "st_gr_corp + et + ct"
    if state_fe:
        fes += " + stt"
    m = pf.feols(f"{y} ~ ecp | {fes}", data=d, vcov={"CRV1": "st_gr"}, fixef_rm="singleton")
    return res(m, "ecp", log=y.startswith("ln_"))


def _placebo_stats(b, pl):
    return {"pl_mean": float(pl.mean()), "pl_sd": float(pl.std(ddof=1)), "pl_min": float(pl.min()),
            "pl_max": float(pl.max()), "pl_n_above": int((pl > b).sum()),
            "pl_share_absge": float((np.abs(pl) >= abs(b)).mean()), "pl_all": [float(v) for v in pl]}


def event_study(df, mask=None, entity=1):
    """Quarterly event study, eligible vs all other issuers of one entity type, 2023Q1-2026Q2, ref. 2024."""
    d = df[df["corp"] == entity]
    pc = cell_panel(d, ["state", "elig"], "yq", "2026Q2", count_mask=None if mask is None else mask)
    pc = pc[pc["yq"] >= pd.Period("2023Q1")].copy()
    qs = [q for q in pd.period_range("2023Q1", "2026Q2", freq="Q") if q.year != 2024]
    names = []
    for q in qs:
        nm = f"Q_{q}"
        pc[nm] = (pc["yq"] == q).astype(int) * pc["elig"]
        names.append(nm)
    m = pf.fepois("n ~ " + " + ".join(names) + " | cell + t", data=pc, vcov={"CRV1": "cell"}, ssc=SSC_PPML)
    rows = []
    for q in pd.period_range("2023Q1", "2026Q2", freq="Q"):
        if q.year == 2024:
            rows.append((str(q), 0.0, 0.0))
        else:
            rows.append((str(q), float(m.coef()[f"Q_{q}"]), float(m.se()[f"Q_{q}"])))
    return pd.DataFrame(rows, columns=["quarter", "b", "se"])


def fmt(r):
    s = f"{r['b']:+.3f} ({r['se']:.3f}) p={r['p']:.2f} N={r['N']:,}"
    if "pct" in r:
        s += f" -> {r['pct']:+.1f}% [{r['lo']:+.0f}, {r['hi']:+.0f}]"
    if "pl_mean" in r:
        s += f" | placebo mean {r['pl_mean']:+.3f} sd {r['pl_sd']:.3f}, {r['pl_n_above']}/13 above"
    return s


def show(key, r):
    OUT[key] = r
    print(f"  {key:34s} {fmt(r)}")


# =============================================================================== run
def main():
    df = load_sample()
    end = df.attrs["data_end"]
    print(f"Broad sample {len(df):,} notices; main sample {int((df.ambig == 0).sum()):,}; filings end {end.date()}")

    print("\n0. Published baseline estimates (must match Tables 1-2 and Table 3, Panel A)")
    checks = {"primary_counts": (primary_counts(df), 0.060, 0.068),
              "ddd_counts_monthly": (ddd_counts_monthly(df), -0.012, 0.126),
              "ddd_counts_quarterly_2023": (ddd_counts_quarterly(df), -0.346, 0.124),
              "did_amount_ccorps": (did_corp(df), -0.377, 0.089),
              "ddd_amount": (ddd_ols(df), -0.051, 0.202)}
    for k, (r, b, se) in checks.items():
        ok = abs(r["b"] - b) < 0.0015 and abs(r["se"] - se) < 0.0015
        print(f"  {k:28s} {r['b']:+.3f} ({r['se']:.3f})   paper {b:+.3f} ({se:.3f})   {'OK' if ok else 'MISMATCH'}")
        OUT["base_" + k] = r
        if not ok:
            sys.exit("Baseline estimates do not match the published ones; stop.")

    # ---------------------------------------------------------------- A. filing behaviour
    print("\nA. Filing behaviour (linear probability models)")
    cut90 = df["event_date"] <= end - pd.Timedelta(days=90)
    lagsub = cut90 & df["has_sale"] & (df["lag_days"] <= 90)
    for y, sub in [("sale_date_missing", None), ("filed15", lagsub), ("rev_undisc", None), ("first_formd", None)]:
        show(f"A_{y}_ddd", ddd_ols(df, y=y, sub=sub))
        show(f"A_{y}_did", did_corp(df, y=y, sub=sub))
    pre = df[(df["ambig"] == 0) & df["has_sale"] & (df["event_date"] < "2025-01-01")]
    OUT["A_lag_shares_pre"] = {L: float((pre["lag_days"] <= L).mean()) for L in (15, 30, 90, 180, 365)}
    OUT["A_lag_median_pre"] = float(pre["lag_days"].median())
    g4 = np.select([(pre["elig"] == 1) & (pre["corp"] == 1), (pre["elig"] == 0) & (pre["corp"] == 1),
                    (pre["elig"] == 1) & (pre["corp"] == 0)], ["Eligible C-corps", "Excluded C-corps", "Eligible LLCs"], "Excluded LLCs")
    lagtab = pd.DataFrame({f"within_{L}d": pre.groupby(g4)["lag_days"].apply(lambda s: float((s <= L).mean()))
                           for L in (15, 30, 90, 180, 365)})
    lagtab["median_days"] = pre.groupby(g4)["lag_days"].median()
    lagtab["notices"] = pre.groupby(g4).size()
    lagtab.to_csv(os.path.join(TDIR, "iref_tabS16_filing_lags.csv"))
    OUT["A_lag_by_group"] = lagtab.to_dict(orient="index")
    print("  pre-2025 share of notices filed within L days:", {k: round(v, 3) for k, v in OUT["A_lag_shares_pre"].items()})

    # ---------------------------------------------------------------- B. reporting windows
    print("\nB. Symmetric reporting windows")
    for L, lastm in [(15, "2026-08"), (90, "2026-06")]:
        w = within_window(df, L)
        OUT[f"B_share_kept_L{L}"] = float(w[df["ambig"] == 0].mean())
        show(f"B_primary_L{L}", primary_counts(df, mask=w, placebo=True))
        show(f"B_ddd_monthly_L{L}", ddd_counts_monthly(df, mask=w, last=lastm))
        sub = w & (df["event_date"] <= end - pd.Timedelta(days=L))
        show(f"B_did_amount_L{L}", did_corp(df, sub=sub))
        show(f"B_ddd_amount_L{L}", ddd_ols(df, sub=sub))
    es = {"All notices": event_study(df), "Filed within 90 days": event_study(df, mask=within_window(df, 90)),
          "Filed within 15 days": event_study(df, mask=within_window(df, 15))}
    tab = pd.concat({k: v.set_index("quarter") for k, v in es.items()}, axis=1)
    tab.to_csv(os.path.join(TDIR, "iref_figS6_reporting_window_es.csv"))
    OUT["B_es"] = {k: v.to_dict(orient="list") for k, v in es.items()}

    # ---------------------------------------------------------------- C. size and first-time issuers
    print("\nC. Counts by offering size (amount sold within 180 days) and the LLC analogue")
    for b in ["zero", "lt1m", "1to10m", "ge10m"]:
        m = df["size_bin"] == b
        OUT[f"C_share_{b}"] = float(m[df["ambig"] == 0].mean())
        show(f"C_primary_{b}", primary_counts(df, mask=m, placebo=(b == "lt1m")))
        show(f"C_ddd_monthly_{b}", ddd_counts_monthly(df, mask=m))
    small = df["size_bin"] == "lt1m"
    sf = small & (df["first_formd"] == 1)
    sr = small & (df["first_formd"] == 0)
    show("C_primary_small_first", primary_counts(df, mask=sf, placebo=True))
    show("C_primary_small_repeat", primary_counts(df, mask=sr))
    show("C_primary_small_tech", primary_counts(df, mask=small, sub=(df["elig"] == 0) | (df["tech"] == 1)))
    show("C_primary_small_nontech", primary_counts(df, mask=small, sub=(df["elig"] == 0) | (df["tech"] == 0)))
    show("C_primary_small_noAI", primary_counts(df, mask=small, sub=df["ai_name_flag"] == 0))
    show("C_llc_small", primary_counts(df, mask=small, entity=0))
    show("C_llc_small_first", primary_counts(df, mask=sf, entity=0, placebo=True))
    show("C_broad_ddd_small_first", ddd_counts_quarterly(df, mask=sf, broad=True, placebo=True))
    show("C_broad_ddd_all", ddd_counts_quarterly(df, broad=True, placebo=True))
    es_c = event_study(df, mask=sf, entity=1)
    es_l = event_study(df, mask=sf, entity=0)
    pd.concat({"C-corporations": es_c.set_index("quarter"), "LLCs": es_l.set_index("quarter")}, axis=1) \
        .to_csv(os.path.join(TDIR, "iref_fig4_small_first_es.csv"))
    OUT["C_es_corp"] = es_c.to_dict(orient="list")
    OUT["C_es_llc"] = es_l.to_dict(orient="list")

    # ---------------------------------------------------------------- D. sharper treatment
    print("\nD. High-exposure offering profile (stock offered, incorporated within 5 years, revenue <= USD 5m)")
    he = df["he"] == 1
    hede = he & (df["delaware_inc"] == 1)
    grp = df[df["ambig"] == 0].groupby(["elig", "corp"])["he"].agg(["mean", "sum"])
    OUT["D_he_share"] = {f"elig{e}_corp{c}": float(v) for (e, c), v in grp["mean"].items()}
    OUT["D_he_n"] = {f"elig{e}_corp{c}": int(v) for (e, c), v in grp["sum"].items()}
    show("D_primary_HE", primary_counts(df, mask=he, placebo=True))
    show("D_dddq_HE", ddd_counts_quarterly(df, mask=he, placebo=True))
    show("D_did_amount_HE", did_corp(df, sub=he))
    show("D_ddd_amount_HE", ddd_ols(df, sub=he))
    show("D_primary_HEDE", primary_counts(df, mask=hede, placebo=True))
    show("D_dddq_HEDE", ddd_counts_quarterly(df, mask=hede, placebo=True))
    show("D_dddm_HEDE", ddd_counts_monthly(df, mask=hede))
    show("D_did_amount_HEDE", did_corp(df, sub=hede))
    show("D_ddd_amount_HEDE", ddd_ols(df, sub=hede))

    # ---------------------------------------------------------------- E. industry x period effects
    print("\nE. Common shocks: Form D industry-group x period fixed effects")
    show("E_ddd_amount_ind", ddd_ols(df, industry_fe=True))
    show("E_ddd_amount_ind_state", ddd_ols(df, industry_fe=True, state_fe=True))
    show("E_ddd_amount_ind_noAI", ddd_ols(df, industry_fe=True, sub=df["ai_name_flag"] == 0))
    show("E_ddd_amount_ind_HE", ddd_ols(df, industry_fe=True, sub=he))
    show("E_dddq_counts_base19", ddd_counts_quarterly(df, first="2019Q1"))
    show("E_dddq_counts_ind19", ddd_counts_quarterly(df, first="2019Q1", industry_fe=True))
    show("E_dddq_counts_ind_state19", ddd_counts_quarterly(df, first="2019Q1", industry_fe=True, state_fe=True))
    show("E_dddq_counts_ind23", ddd_counts_quarterly(df, first="2023Q1", industry_fe=True))

    # ---------------------------------------------------------------- F. minimum detectable effects
    print("\nF. Minimum detectable effects (80% power, 5% two-sided test: 2.80 standard errors)")
    prim = primary_counts(df, placebo=True)
    OUT["F_primary_placebo"] = prim
    rows = [("Retiming: eligible C-corps, 2025 x after 4 July, ln weekly counts", -0.011, 0.082, None),
            ("Number of offerings: C-corps, broad control (Table 1, col. 1)", prim["b"], prim["se"], prim["pl_sd"]),
            ("Number of offerings: high-exposure profile", OUT["D_primary_HE"]["b"], OUT["D_primary_HE"]["se"], OUT["D_primary_HE"]["pl_sd"]),
            ("Number of offerings: filed within 90 days", OUT["B_primary_L90"]["b"], OUT["B_primary_L90"]["se"], OUT["B_primary_L90"]["pl_sd"]),
            ("Number of offerings: triple difference, monthly (Table 1, col. 5)", OUT["base_ddd_counts_monthly"]["b"], OUT["base_ddd_counts_monthly"]["se"], None),
            ("Number of offerings: triple difference, industry x quarter FE", OUT["E_dddq_counts_ind19"]["b"], OUT["E_dddq_counts_ind19"]["se"], None),
            ("Amount per offering: triple difference (Table 2, col. 4)", OUT["base_ddd_amount"]["b"], OUT["base_ddd_amount"]["se"], None),
            ("Amount per offering: triple difference, industry x month FE", OUT["E_ddd_amount_ind"]["b"], OUT["E_ddd_amount_ind"]["se"], None)]
    mde = []
    for lab, b, se, sd in rows:
        mde.append({"design": lab, "b": b, "se": se, "pct": 100 * (np.exp(b) - 1),
                    "lo": 100 * (np.exp(b - 1.96 * se) - 1), "hi": 100 * (np.exp(b + 1.96 * se) - 1),
                    "mde_se": 100 * (np.exp(2.80 * se) - 1),
                    "mde_placebo": None if sd is None else 100 * (np.exp(2.80 * sd) - 1)})
        print(f"  {lab:70s} MDE {mde[-1]['mde_se']:5.1f}%" + ("" if sd is None else f" (placebo-based {mde[-1]['mde_placebo']:.1f}%)"))
    pd.DataFrame(mde).to_csv(os.path.join(TDIR, "iref_tab6_mde.csv"), index=False)
    OUT["F_mde"] = mde

    # ---------------------------------------------------------------- G. LLC-to-corporation switches
    print("\nG. Issuers that file first as an LLC and later as a corporation (same CIK)")
    allx = pd.read_stata(os.path.join(DCLEAN, "offerings.dta"), convert_categoricals=False)
    allx = allx[allx["qsbs_group"] == "eligible"].sort_values(["cik", "event_date"])
    allx["prev"] = allx.groupby("cik")["entity"].shift()
    sw = allx[(allx["prev"] == "llc") & (allx["entity"] == "corp")]
    swq = sw["event_date"].dt.to_period("Q").value_counts().sort_index()
    swq.reindex(pd.period_range("2019Q1", "2026Q3", freq="Q"), fill_value=0).rename("llc_to_corp_switches") \
        .to_csv(os.path.join(TDIR, "iref_tabS18_llc_to_corp_switches.csv"))
    OUT["G_switch_by_q"] = {str(k): int(v) for k, v in swq.reindex(pd.period_range("2019Q1", "2026Q3", freq="Q"), fill_value=0).items()}
    OUT["G_switch_post4q"] = int(swq.loc["2025Q3":"2026Q2"].sum())
    OUT["G_switch_pre4q"] = int(swq.loc["2024Q3":"2025Q2"].sum())
    OUT["G_switch_q_mean_2022_24"] = float(swq.loc["2022Q1":"2024Q4"].reindex(pd.period_range("2022Q1", "2024Q4", freq="Q"), fill_value=0).mean())
    print(f"  eligible industries: {OUT['G_switch_post4q']} switches in 2025Q3-2026Q2, {OUT['G_switch_pre4q']} in 2024Q3-2025Q2, "
          f"{OUT['G_switch_q_mean_2022_24']:.1f} a quarter in 2022-2024")

    # ---------------------------------------------------------------- H. instrument placebo
    print("\nH. Offerings of debt only (cannot be QSBS), of stock and of other instruments only")
    debt = (df["sec_debt"] == 1) & (df["sec_equity"] == 0)
    eq = df["sec_equity"] == 1
    show("H_primary_debt", primary_counts(df, mask=debt, placebo=True))
    show("H_primary_equity", primary_counts(df, mask=eq, placebo=True))
    show("H_dddq_debt", ddd_counts_quarterly(df, mask=debt, placebo=True))
    show("H_dddq_equity", ddd_counts_quarterly(df, mask=eq, placebo=True))
    plain = debt & (df["convertible_flag"] == 0) & (df["safe_flag"] == 0)
    other = (df["sec_other"] == 1) & (df["sec_equity"] == 0) & (df["sec_debt"] == 0)
    show("H_primary_debt_plain", primary_counts(df, mask=plain, placebo=True))
    show("H_dddq_debt_plain", ddd_counts_quarterly(df, mask=plain, placebo=True))
    show("H_primary_other_only", primary_counts(df, mask=other, placebo=True))
    show("H_dddq_other_only", ddd_counts_quarterly(df, mask=other, placebo=True))
    m = df["ambig"] == 0
    OUT["H_shares"] = {k: float(v[m & (df["elig"] == 1) & (df["corp"] == 1)].mean()) for k, v in
                       {"debt_only": debt, "debt_plain": plain, "equity": eq, "other_only": other}.items()}

    with open(os.path.join(TDIR, "iref_numbers.json"), "w") as f:
        json.dump(OUT, f, indent=1, default=float)
    make_figures()
    print("\nDone: tables/iref_numbers.json, tables/iref_*.csv, figures/fig4_small_first_offerings.png, figures/figS6_reporting_window_es.png")


# =============================================================================== figures
def make_figures():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "serif", "font.serif": ["Liberation Serif", "Times New Roman", "DejaVu Serif"],
                         "font.size": 15, "axes.linewidth": 1.2})

    def auto_ylim(series, step):
        lo = min(min(np.array(d["b"]) - 1.96 * np.array(d["se"])) for _, d in series)
        hi = max(max(np.array(d["b"]) + 1.96 * np.array(d["se"])) for _, d in series)
        return (np.floor((lo - 0.02) / step) * step, np.ceil((hi + 0.02) / step) * step)

    def panel(ax, series, offsets, styles, ylab, ylim):
        for (lab, d), off, st in zip(series, offsets, styles):
            x = np.arange(len(d["quarter"])) + off
            b, se = np.array(d["b"]), np.array(d["se"])
            ax.errorbar(x, b, yerr=1.96 * se, fmt="none", ecolor=st["ecolor"], elinewidth=1.6, capsize=4)
            ax.plot(x, b, linestyle=st["ls"], color=st["color"], marker=st["marker"], markersize=6,
                    markerfacecolor=st["mfc"], linewidth=1.6, label=lab)
        n = len(series[0][1]["quarter"])
        ax.axhline(0, color="0.5", linestyle=(0, (6, 4)), linewidth=1.2)
        ax.axvline(9.5, color="0.5", linestyle=":", linewidth=1.2)
        ax.set_xticks(np.arange(n))
        ax.set_xticklabels([q.lower() for q in series[0][1]["quarter"]], rotation=45, ha="right")
        ax.set_ylabel(ylab)
        ax.set_ylim(*ylim)
        ax.set_xlim(-0.6, n - 0.4)

    st_black = {"color": "black", "ecolor": "0.35", "ls": (0, (5, 3)), "marker": "o", "mfc": "black"}
    st_grey = {"color": "0.45", "ecolor": "0.7", "ls": ":", "marker": "s", "mfc": "white"}
    st_mid = {"color": "0.25", "ecolor": "0.55", "ls": "-.", "marker": "^", "mfc": "0.25"}

    fig, ax = plt.subplots(figsize=(10, 7.27), dpi=240)
    ser = [("C-corporations: eligible vs other industries", OUT["C_es_corp"]),
           ("LLCs: eligible vs other industries", OUT["C_es_llc"])]
    panel(ax, ser, [-0.12, 0.12], [st_black, st_grey], "Coefficient (PPML), 95% CI", auto_ylim(ser, 0.25))
    ax.legend(loc="upper left", frameon=False, fontsize=13)
    fig.tight_layout()
    fig.savefig(os.path.join(FDIR, "fig4_small_first_offerings.png"))
    plt.close(fig)

    es = OUT["B_es"]
    fig, ax = plt.subplots(figsize=(10, 7.27), dpi=240)
    ser = [(k, es[k]) for k in ["All notices", "Filed within 90 days", "Filed within 15 days"]]
    panel(ax, ser, [-0.16, 0.0, 0.16], [st_black, st_mid, st_grey], "Coefficient (PPML), 95% CI", auto_ylim(ser, 0.1))
    ax.legend(loc="upper left", frameon=False, fontsize=13)
    fig.tight_layout()
    fig.savefig(os.path.join(FDIR, "figS6_reporting_window_es.png"))
    plt.close(fig)


if __name__ == "__main__":
    main()
