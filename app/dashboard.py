"""Streamlit dashboard over the dbt marts.

Data source, in order of preference:
  1. data/prices.duckdb (read-only), when the pipeline has been run locally;
  2. data/published/<schema>__<table>.parquet, the committed snapshot refreshed weekly by
     GitHub Actions; used on Streamlit Community Cloud.

Run:  streamlit run app/dashboard.py
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

DATA = Path(__file__).resolve().parents[1] / "data"
DB = DATA / "prices.duckdb"
PUBLISHED = DATA / "published"

# One colour-blind-safe palette (validated categorical slots + blue<->red diverging)
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
GRAY_MID = "#f0efec"
DIVERGING = [[0.0, "#1c5cab"], [0.25, "#86b6ef"], [0.5, GRAY_MID], [0.75, "#f0a3a2"], [1.0, "#b8292a"]]
STATUS_COLORS = {"ok": "#0ca30c", "not_reported": "#8a8984"}

st.set_page_config(page_title="Pakistan Price Pipeline", layout="wide")


@st.cache_resource
def published_db() -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB with the same schemas/tables as the pipeline DB, as views over Parquet."""
    con = duckdb.connect(":memory:")
    for f in sorted(PUBLISHED.glob("*__*.parquet")):
        schema, table = f.stem.split("__", 1)
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        con.execute(f"CREATE VIEW {schema}.{table} AS SELECT * FROM read_parquet('{f.as_posix()}')")
    return con


@st.cache_data(ttl=600)
def q(sql: str) -> pd.DataFrame:
    if DB.exists():
        with duckdb.connect(str(DB), read_only=True) as con:
            return con.execute(sql).df()
    cur = published_db().cursor()  # one cursor per query: safe across Streamlit sessions
    try:
        return cur.execute(sql).df()
    finally:
        cur.close()


def layout(fig: go.Figure, height: int = 420) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=10, r=10, t=60, b=10),
        hovermode="x unified", legend=dict(orientation="h", y=-0.15),
        font=dict(size=13),
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="rgba(128,128,128,0.18)", zeroline=False)
    return fig


def pct(a: float, b: float) -> float:
    return 100.0 * (b / a - 1.0)


def short(name: str, n: int = 26) -> str:
    """Short item label for axes/titles; the full name stays in hovers and tables."""
    name = name.split(" (")[0] if len(name) > n else name
    return name if len(name) <= n else name[: n - 1].rstrip() + "…"


def with_gaps(df: pd.DataFrame, max_days: int = 14) -> pd.DataFrame:
    """Insert an empty row where weeks are missing, so lines break instead of bridging gaps."""
    d = df.copy()
    d["week_end"] = pd.to_datetime(d["week_end"])
    gaps = d["week_end"].diff().dt.days > max_days
    blanks = pd.DataFrame({"week_end": d.loc[gaps, "week_end"] - pd.Timedelta(days=1)})
    return pd.concat([d, blanks]).sort_values("week_end", kind="stable").reset_index(drop=True)


def verb(p: float, up: str = "rose", down: str = "fell") -> str:
    return f"{up} {abs(p):.1f}%" if p >= 0 else f"{down} {abs(p):.1f}%"


def footer() -> None:
    last = q("SELECT max(finished_at) AS t FROM analytics.mart_pipeline_health")["t"].iloc[0]
    wk = q("SELECT max(week_end) AS w FROM analytics.fct_city_price")["w"].iloc[0]
    st.caption(
        f"Source: PBS, SBP · Last updated {pd.Timestamp(last):%Y-%m-%d %H:%M} UTC "
        f"(latest price week {pd.Timestamp(wk):%d %b %Y})"
    )


def item_picker(key: str, default: str = "Tomatoes") -> tuple[int, str, str]:
    items = q("SELECT item_no, item, unit FROM analytics.dim_item ORDER BY item_no")
    labels = [f"{r.item_no:02d} · {r.item} ({r.unit})" for r in items.itertuples()]
    idx = next((i for i, r in enumerate(items.itertuples()) if r.item == default), 0)
    choice = st.selectbox("Item", labels, index=idx, key=key)
    row = items.iloc[labels.index(choice)]
    return int(row["item_no"]), str(row["item"]), str(row["unit"])


# --------------------------------------------------------------------------- pages
def page_overview() -> None:
    st.title("Overview")
    k = q("""SELECT count(DISTINCT week_end) AS n_weeks, min(week_end) AS first_week,
                    max(week_end) AS last_week, count(DISTINCT item_no) AS n_items,
                    count(DISTINCT city_code) AS n_cities
             FROM analytics.fct_city_price""").iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Weeks covered", int(k.n_weeks), help=f"{k.first_week:%d %b %Y} – {k.last_week:%d %b %Y}")
    c2.metric("Latest week", f"{k.last_week:%d %b %Y}")
    c3.metric("Items", int(k.n_items))
    c4.metric("Cities", int(k.n_cities))

    item_no, item, unit = item_picker("ov_item")
    df = q(f"""SELECT week_end, national_avg_price, wow_pct_change
               FROM analytics.mart_weekly_prices_fx WHERE item_no = {item_no} ORDER BY week_end""")
    first, last = df.iloc[0], df.iloc[-1]
    change = pct(first.national_avg_price, last.national_avg_price)
    peak = df.loc[df.national_avg_price.idxmax()]
    title = (f"{short(item, 40)} {verb(change)} since {first.week_end:%b %Y} "
             f"(Rs {first.national_avg_price:,.0f} → Rs {last.national_avg_price:,.0f}); "
             f"peak Rs {peak.national_avg_price:,.0f} on {peak.week_end:%d %b %Y}")
    g = with_gaps(df)
    fig = go.Figure(go.Scatter(
        x=g.week_end, y=g.national_avg_price, mode="lines+markers", name=item, connectgaps=False,
        line=dict(color=BLUE, width=2), marker=dict(size=8),
        customdata=g.wow_pct_change,
        hovertemplate="%{x|%d %b %Y}<br>Rs %{y:,.2f}<br>WoW %{customdata:+.2f}%<extra></extra>",
    ))
    fig.update_layout(title=title, yaxis_title=f"PKR per {unit}")
    st.plotly_chart(layout(fig), use_container_width=True)
    with st.expander("Data table"):
        st.dataframe(df, use_container_width=True, hide_index=True)


def page_cities_items() -> None:
    st.title("Cities & items")
    df = q("""
        WITH latest AS (SELECT max(week_end) w FROM analytics.fct_city_price)
        SELECT c.city, c.province, i.item_no, i.item, f.price_avg, m.national_avg_price,
               100.0 * (f.price_avg / m.national_avg_price - 1) AS pct_vs_nat
        FROM analytics.fct_city_price f
        JOIN latest ON f.week_end = latest.w
        JOIN analytics.dim_city c USING (city_code)
        JOIN analytics.dim_item i USING (item_no)
        JOIN analytics.mart_weekly_prices_fx m ON m.week_end = f.week_end AND m.item_no = f.item_no
        WHERE f.status = 'ok'""")
    wk = q("SELECT max(week_end) w FROM analytics.fct_city_price")["w"].iloc[0]

    city_idx = df.groupby("city")["pct_vs_nat"].mean().sort_values()
    dear, cheap = city_idx.index[-1], city_idx.index[0]
    title = (f"{dear} is the most expensive city ({city_idx.iloc[-1]:+.1f}% vs national average, "
             f"averaged over items); {cheap} the cheapest ({city_idx.iloc[0]:+.1f}%) — week of {wk:%d %b %Y}")

    grid = df.pivot_table(index="city", columns="item", values="pct_vs_nat").reindex(city_idx.index[::-1])
    order = df.drop_duplicates("item").sort_values("item_no")["item"]
    grid = grid[[c for c in order if c in grid.columns]]
    full = [[c] * len(grid.index) for c in grid.columns]
    labels = [f"{i + 1}. {short(c, 22)}" for i, c in enumerate(grid.columns)]
    fig = go.Figure(go.Heatmap(
        z=grid.values, x=labels, y=grid.index, colorscale=DIVERGING, zmid=0, zmin=-50, zmax=50,
        xgap=2, ygap=2, colorbar=dict(title="% vs<br>national", ticksuffix="%"),
        customdata=list(map(list, zip(*full))),
        hovertemplate="%{y} · %{customdata}<br>%{z:+.1f}% vs national average<extra></extra>",
    ))
    fig.update_layout(title=title, xaxis=dict(tickangle=-60, tickfont=dict(size=10)))
    st.plotly_chart(layout(fig, 700), use_container_width=True)
    st.caption("Blue = cheaper than the national average, red = dearer, grey = at the average. "
               "Colour is clipped at ±50%. Blank cells: price not reported that week.")

    idx = df.loc[df.groupby("item")["price_avg"].idxmin(), ["item_no", "item", "city", "price_avg"]]
    idx_max = df.loc[df.groupby("item")["price_avg"].idxmax(), ["item_no", "city", "price_avg"]]
    t = idx.merge(idx_max, on="item_no", suffixes=("_cheapest", "_dearest")).sort_values("item_no")
    t["spread_pct"] = (100 * (t.price_avg_dearest / t.price_avg_cheapest - 1)).round(1)
    widest = t.loc[t.spread_pct.idxmax()]
    st.subheader(f"Widest gap: {widest['item']} costs {widest.spread_pct:.0f}% more in "
                 f"{widest.city_dearest} than in {widest.city_cheapest}")
    c1, c2 = st.columns(2)
    c1.markdown("**City price index** (mean % vs national average, all items)")
    c1.dataframe(city_idx.round(1).rename("% vs national").reset_index()
                 .rename(columns={"city": "City"}), hide_index=True, use_container_width=True)
    c2.markdown("**Cheapest and most expensive city per item**")
    c2.dataframe(t.rename(columns={
        "item_no": "#", "item": "Item", "city_cheapest": "Cheapest", "price_avg_cheapest": "Rs",
        "city_dearest": "Most expensive", "price_avg_dearest": "Rs ", "spread_pct": "Gap %"}),
        hide_index=True, use_container_width=True, height=560)


def page_rupee() -> None:
    st.title("Rupee vs prices")
    item_no, item, unit = item_picker("fx_item", default="Cooking Oil DALDA or Other Similar Brand (SN), 5 Litre Tin")
    df = q(f"""SELECT week_end, national_avg_price, usd_sell_pkr, fx_rate_date
               FROM analytics.mart_weekly_prices_fx WHERE item_no = {item_no} ORDER BY week_end""")
    f, l = df.iloc[0], df.iloc[-1]
    fx_ch, px_ch = pct(f.usd_sell_pkr, l.usd_sell_pkr), pct(f.national_avg_price, l.national_avg_price)
    corr = df.usd_sell_pkr.corr(df.national_avg_price)
    rupee = "weakened" if fx_ch > 0 else "strengthened"
    name = short(item, 30)
    title = (f"Since {f.week_end:%b %Y} USD/PKR moved {fx_ch:+.1f}% (rupee {rupee}) "
             f"while {name} {verb(px_ch)}; r = {corr:.2f}")

    g = with_gaps(df)
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.1,
                        subplot_titles=(f"{name}: national average (PKR per {unit})",
                                        "USD/PKR: SBP weighted-average customer selling rate"))
    fig.add_trace(go.Scatter(x=g.week_end, y=g.national_avg_price, name=name, mode="lines",
                             line=dict(color=BLUE, width=2), connectgaps=False,
                             hovertemplate="Rs %{y:,.2f}<extra>" + name + "</extra>"), 1, 1)
    fig.add_trace(go.Scatter(x=g.week_end, y=g.usd_sell_pkr, name="USD/PKR", mode="lines",
                             connectgaps=False,
                             line=dict(color=ORANGE, width=2),
                             hovertemplate="%{y:.2f} PKR per USD<extra>USD/PKR</extra>"), 2, 1)
    fig.update_layout(title=title)
    st.plotly_chart(layout(fig, 600), use_container_width=True)
    st.caption("This shows correlation only, not causation: prices respond to many things "
               "(fuel, taxes, harvests, seasons) besides the exchange rate. "
               "FX is taken on the price week's date, or the closest earlier working day.")
    with st.expander("Data table"):
        st.dataframe(df, use_container_width=True, hide_index=True)


def page_health() -> None:
    st.title("Pipeline health")
    runs = q("SELECT * FROM analytics.mart_pipeline_health ORDER BY started_at")
    last = runs.iloc[-1]
    quar = q("""SELECT 'prices' AS dataset, reason, count(*) n FROM main.quarantine GROUP BY ALL
                UNION ALL SELECT 'fx', reason, count(*) FROM main.quarantine_fx GROUP BY ALL""")
    n_quar = int(quar.n.sum()) if len(quar) else 0
    st.subheader(f"Last run parsed {int(last.files_parsed)} of {int(last.files_seen)} files "
                 f"({last.parse_success_pct:.0f}%), {n_quar} rows quarantined")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Files processed", int(last.files_seen))
    c2.metric("Parse success", f"{last.parse_success_pct:.1f}%")
    c3.metric("Rows loaded", f"{int(last.rows_loaded):,}")
    c4.metric("Rows passing validation", f"{last.validation_pass_pct:.2f}%")

    st.markdown("**Quarantined rows by reason**")
    if n_quar:
        fig = go.Figure(go.Bar(x=quar.n, y=quar.dataset + " · " + quar.reason, orientation="h",
                               marker_color=BLUE))
        st.plotly_chart(layout(fig, 300), use_container_width=True)
    else:
        st.success("No rows quarantined: every parsed row passed the min ≤ avg ≤ max and numeric checks.")

    nr = q("""SELECT week_end, sum((status = 'not_reported')::INT) AS n, count(*) AS cells
              FROM analytics.fct_city_price GROUP BY ALL ORDER BY week_end""")
    worst = nr.loc[nr.n.idxmax()]
    title = (f"All {len(nr)} weeks have the full 17 cities × 51 items; prices not reported in "
             f"{int(nr.n.sum())} of {int(nr.cells.sum()):,} cells (peak {int(worst.n)} in week of "
             f"{worst.week_end:%d %b %Y})")
    fig = go.Figure(go.Bar(
        x=nr.week_end, y=nr.n, name="not reported", marker_color=BLUE,
        hovertemplate="%{x|%d %b %Y}<br>%{y} of 867 cells not reported<extra></extra>",
    ))
    fig.update_layout(bargap=0.2, title=title, yaxis_title="cells not reported (0/0/0)",
                      showlegend=False)
    st.plotly_chart(layout(fig, 380), use_container_width=True)
    st.caption("Gaps in the bars are weeks PBS did not publish an Excel workbook (e.g. Aug–Sep 2025).")

    comp = q("SELECT * FROM main.week_completeness WHERE NOT is_complete ORDER BY week_end")
    st.markdown("**Weeks with missing cities or items**")
    if comp.empty:
        st.write("None — all weeks are complete (17 cities × 51 items).")
    else:
        st.dataframe(comp, hide_index=True, use_container_width=True)
    errs = q("SELECT source_file, error_type, message, logged_at FROM main.file_errors ORDER BY logged_at DESC")
    st.markdown("**Files that failed to parse**")
    st.write("None." if errs.empty else "")
    if not errs.empty:
        st.dataframe(errs, hide_index=True, use_container_width=True)
    st.markdown("**Runs**")
    st.dataframe(runs, hide_index=True, use_container_width=True)


def main() -> None:
    if not DB.exists() and not any(PUBLISHED.glob("*__*.parquet")):
        st.error(f"No data found: neither {DB.name} nor data/published/. Run the pipeline first (see README).")
        st.stop()
    nav = st.navigation([
        st.Page(page_overview, title="Overview", default=True),
        st.Page(page_cities_items, title="Cities & items", url_path="cities"),
        st.Page(page_rupee, title="Rupee vs prices", url_path="rupee"),
        st.Page(page_health, title="Pipeline health", url_path="health"),
    ])
    nav.run()
    footer()


if __name__ == "__main__":
    main()
