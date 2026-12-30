"""Daily gas features. Every column on date t is known before the UNG close on t."""
import numpy as np
import pandas as pd

LEADS = range(2, 10)


def revision(fc: pd.DataFrame) -> pd.Series:
    """Change in forecast national degree days between consecutive runs, over the same
    calendar days (2-9 days ahead of the newer run). A missing run gives no value."""
    fc = fc.assign(dd=fc["hdd"] + fc["cdd"], run=fc["runtime"].dt.normalize())
    grid = fc.pivot_table(index="run", columns="date", values="dd")
    out = {}
    for run in grid.index:
        prev = run - pd.Timedelta(days=1)
        if prev not in grid.index:
            continue
        days = [run + pd.Timedelta(days=k) for k in LEADS]
        if any(d not in grid.columns for d in days):
            continue
        diff = grid.loc[run, days] - grid.loc[prev, days]
        if diff.notna().sum() >= len(days) - 1:       # the older run may not reach the last day
            out[run] = diff.mean() * len(days)
    return pd.Series(out, dtype=float)


def anomaly(fc: pd.DataFrame, observed: pd.DataFrame, leads=range(5, 10)) -> pd.Series:
    """Forecast degree days per day at `leads`, minus normal. Normal is the mean of the ten
    earlier years, rescaled to this station basket using past days only."""
    obs = observed["hdd"] + observed["cdd"]
    fc = fc.assign(dd=fc["hdd"] + fc["cdd"], run=fc["runtime"].dt.normalize())
    fc["lead"] = (fc["date"] - fc["run"]).dt.days
    smooth = obs.rolling(15, center=True, min_periods=8).mean()
    near = fc[fc["lead"] == 1].set_index("date")["dd"]
    pair = pd.concat([near, obs], axis=1, keys=["fc", "obs"]).dropna().rolling(365, min_periods=60).sum()
    scale = (pair["fc"] / pair["obs"]).shift(4)       # observed data lags a few days

    def normal(day):
        past = [smooth.get(day - pd.DateOffset(years=k), np.nan) for k in range(1, 11)]
        return np.nanmean(past)

    w = fc[fc["lead"].isin(leads)]
    w = w.assign(norm=w["date"].map({d: normal(d) for d in w["date"].unique()}))
    g = w.groupby("run").agg(dd=("dd", "mean"), norm=("norm", "mean"), n=("dd", "size"))
    g = g[g["n"] == len(leads)]
    k = scale.reindex(scale.index.union(g.index)).ffill(limit=7).reindex(g.index)
    return g["dd"] - k * g["norm"]


def storage_nowcast(storage: pd.DataFrame, observed: pd.DataFrame) -> pd.DataFrame:
    """Expected weekly storage change from degree days, fitted on the previous three years only.
    Returned per week with `gap` = expected change minus the five-year average change."""
    wk = observed.rolling(7).sum().reindex(storage.index)
    df = storage.join(wk)
    rows = []
    for i in range(160, len(df)):
        past, now = df.iloc[i - 157:i - 1].dropna(), df.iloc[i]
        if now[["hdd", "cdd", "avg5_change"]].isna().any() or len(past) < 100:
            continue
        X = np.column_stack([np.ones(len(past)), past["hdd"], past["cdd"]])
        b, *_ = np.linalg.lstsq(X, past["change"], rcond=None)
        exp = b @ [1, now["hdd"], now["cdd"]]
        rows.append({"week_ending": df.index[i], "expected": exp, "gap": exp - now["avg5_change"], "actual": now["change"]})
    return pd.DataFrame(rows).set_index("week_ending")


def daily_features(prices, storage, observed, fc) -> pd.DataFrame:
    f = pd.DataFrame(index=prices.index)
    f["ung"], f["ng"] = prices["ung_close"], prices["ng_front"].ffill(limit=2)
    ret = np.log(f["ung"]).diff()
    f["vol"] = ret.rolling(20).std()
    f["trend"] = ret.rolling(20).sum() / (f["vol"] * np.sqrt(20))
    rev = revision(fc)
    # Weekend and holiday runs count toward the next trading day.
    slot = pd.Series(prices.index.searchsorted(rev.index), index=rev.index)
    ok = slot < len(prices.index)
    summed = rev[ok].groupby(prices.index[slot[ok]]).agg(["sum", "size"])
    gap = pd.Series(prices.index, index=prices.index).diff().dt.days
    f["rev"] = summed["sum"].where(summed["size"] == gap.reindex(summed.index))
    f["rev_z"] = f["rev"] / f["rev"].rolling(250, min_periods=60).std().shift(1)
    f["anom"] = anomaly(fc, observed).reindex(f.index)
    st = storage.dropna(subset=["surplus_pct"]).set_index("release")["surplus_pct"]
    f["surplus"] = st.reindex(st.index.union(f.index)).ffill(limit=10).reindex(f.index)
    return f


def overnight_revision(morning: pd.DataFrame, midday: pd.DataFrame, sessions: pd.DatetimeIndex) -> pd.Series:
    """Per session: this morning's 07Z forecast minus the previous session's 13Z forecast, summed over
    the same calendar days (1-6 ahead). Everything in it is known before that session's open."""
    def table(d):
        d = d.assign(dd=d["hdd"] + d["cdd"], run=d["runtime"].dt.normalize())
        return d.pivot_table(index="run", columns="date", values="dd")
    am, mid, out = table(morning), table(midday), {}
    for prev, day in zip(sessions[:-1], sessions[1:]):
        days = [day + pd.Timedelta(days=k) for k in range(1, 7)]
        if day in am.index and prev in mid.index and all(d in am.columns and d in mid.columns for d in days):
            diff = am.loc[day, days] - mid.loc[prev, days]
            if diff.notna().all():
                out[day] = diff.sum()
    return pd.Series(out, dtype=float)
