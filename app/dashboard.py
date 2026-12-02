"""Streamlit dashboard over the dbt marts.

Data source, in order of preference:
  1. data/prices.duckdb (read-only), when the pipeline has been run locally;
  2. data/published/<schema>__<table>.parquet, the committed snapshot refreshed weekly by
     GitHub Actions; used on Streamlit Community Cloud.

Run:  streamlit run app/dashboard.py
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

DATA = Path(__file__).resolve().parents[1] / "data"
DB = DATA / "prices.duckdb"
PUBLISHED = DATA / "published"
REPO_URL = "https://github.com/tayyabrasheed1/pk-price-pipeline"

# One colour-blind-safe palette: validated categorical slots + a blue<->red diverging pair.
# Blue = cheaper / falling, red = dearer / rising, grey = neutral.
BLUE, ORANGE = "#2a78d6", "#eb6834"
RED, BLUE_DARK, RED_DARK = "#e34948", "#1c5cab", "#b8292a"
GRAY_MID, MUTED = "#f0efec", "#8a8984"
BAND = "rgba(42,120,214,0.16)"
# map label placement for cities that sit close together
LABEL_POS = {"Islamabad": "top right", "Rawalpindi": "bottom right", "Gujranwala": "middle right",
             "Sialkot": "top right", "Lahore": "bottom right", "Faisalabad": "bottom center",
             "Sargodha": "middle left", "Larkana": "bottom left", "Sukkur": "top right",
             "Hyderabad": "middle right", "Karachi": "bottom center"}
DIVERGING = [[0.0, BLUE_DARK], [0.25, "#86b6ef"], [0.5, GRAY_MID], [0.75, "#f0a3a2"], [1.0, RED_DARK]]

st.set_page_config(page_title="Pakistan Price Pipeline", page_icon="📈", layout="wide")


# --------------------------------------------------------------------------- data access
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


# --------------------------------------------------------------------------- helpers
def layout(fig: go.Figure, height: int = 420, hover: str = "x unified") -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=10, r=10, t=60, b=10), hovermode=hover,
        legend=dict(orientation="h", y=-0.15), font=dict(size=13),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="rgba(128,128,128,0.18)", zeroline=False)
    return fig


def signed(v: float, nd: int = 1) -> str:
    """'+1.2%' style label without a '-0.0%'."""
    v = 0.0 if abs(v) < 0.5 * 10 ** -nd else v
    return f"{v:+.{nd}f}%"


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


def header(kicker: str, title: str, blurb: str) -> None:
    st.markdown(
        f"<div style='color:{BLUE};font-weight:700;letter-spacing:.08em;font-size:.8rem;"
        f"text-transform:uppercase;margin-bottom:-.6rem'>{kicker}</div>",
        unsafe_allow_html=True,
    )
    st.title(title)
    st.caption(blurb)


def latest_week() -> pd.Timestamp:
    return pd.Timestamp(q("SELECT max(week_end) AS w FROM analytics.fct_city_price")["w"].iloc[0])


def footer() -> None:
    last = q("SELECT max(finished_at) AS t FROM analytics.mart_pipeline_health")["t"].iloc[0]
    st.divider()
    st.caption(
        f"Source: PBS, SBP · Last updated {pd.Timestamp(last):%Y-%m-%d %H:%M} UTC "
        f"(latest price week {latest_week():%d %b %Y}) · [Code on GitHub]({REPO_URL})"
    )


def item_picker(key: str, default: str = "Tomatoes") -> tuple[int, str, str]:
    items = q("SELECT item_no, item, unit FROM analytics.dim_item ORDER BY item_no")
    labels = [f"{r.item_no:02d} · {r.item} ({r.unit})" for r in items.itertuples()]
    idx = next((i for i, r in enumerate(items.itertuples()) if r.item == default), 0)
    choice = st.selectbox("Item", labels, index=idx, key=key)
    row = items.iloc[labels.index(choice)]
    return int(row["item_no"]), str(row["item"]), str(row["unit"])


def sidebar() -> None:
    with st.sidebar:
        st.markdown("### Pakistan Price Pipeline")
        st.caption("Weekly prices of 51 essential items in 17 cities (PBS), joined to the "
                   "rupee exchange rate (SBP). Refreshed every Saturday by GitHub Actions.")
        wk = latest_week()
        age = (pd.Timestamp(date.today()) - wk).days
        st.metric("Latest price week", f"{wk:%d %b %Y}", f"{age} days ago", delta_color="off", delta_arrow="off",
                  border=True)
        st.link_button("View the code on GitHub", REPO_URL, use_container_width=True)


# --------------------------------------------------------------------------- pages
def page_overview() -> None:
    header("Overview", "What essentials cost in Pakistan, week by week",
           "National average = mean of the 17 city averages; 'not reported' cells are excluded.")

    wk = latest_week()
    latest = q(f"""SELECT item_no, item, unit, national_avg_price, wow_pct_change
                   FROM analytics.mart_weekly_prices_fx WHERE week_end = DATE '{wk:%Y-%m-%d}'""")
    n_weeks = int(q("SELECT count(DISTINCT week_end) n FROM analytics.fct_city_price")["n"].iloc[0])
    up, down = int((latest.wow_pct_change > 0).sum()), int((latest.wow_pct_change < 0).sum())
    med = latest.wow_pct_change.median()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Weeks of data", n_weeks, "17 cities × 51 items", delta_color="off", delta_arrow="off", border=True)
    c2.metric("Items up this week", up, f"{up / len(latest):.0%} of items", delta_color="inverse", border=True)
    c3.metric("Items down this week", down, f"{down / len(latest):.0%} of items", delta_color="off", delta_arrow="off", border=True)
    c4.metric("Median weekly change", f"{med:+.2f}%", "across all 51 items", delta_color="off",
              delta_arrow="off", border=True)

    item_no, item, unit = item_picker("ov_item")
    df = q(f"""
        SELECT m.week_end, m.national_avg_price, m.wow_pct_change,
               min(f.price_avg) AS city_min, max(f.price_avg) AS city_max,
               arg_min(c.city, f.price_avg) AS cheapest, arg_max(c.city, f.price_avg) AS dearest
        FROM analytics.mart_weekly_prices_fx m
        JOIN analytics.fct_city_price f ON f.week_end = m.week_end AND f.item_no = m.item_no AND f.status = 'ok'
        JOIN analytics.dim_city c USING (city_code)
        WHERE m.item_no = {item_no}
        GROUP BY ALL ORDER BY m.week_end""")
    first, last = df.iloc[0], df.iloc[-1]
    change = pct(first.national_avg_price, last.national_avg_price)
    peak = df.loc[df.national_avg_price.idxmax()]
    spread = pct(last.city_min, last.city_max)
    title = (f"{short(item, 40)} {verb(change)} since {first.week_end:%b %Y} "
             f"(Rs {first.national_avg_price:,.0f} → Rs {last.national_avg_price:,.0f}); "
             f"peak Rs {peak.national_avg_price:,.0f} on {peak.week_end:%d %b %Y}")
    g = with_gaps(df)
    fig = go.Figure()
    seg_id = g.national_avg_price.isna().cumsum()
    for k, (_, seg) in enumerate(g.dropna(subset=["national_avg_price"]).groupby(seg_id)):
        fig.add_trace(go.Scatter(x=seg.week_end, y=seg.city_min, mode="lines", line=dict(width=0),
                                 showlegend=False, hoverinfo="skip", legendgroup="band"))
        fig.add_trace(go.Scatter(x=seg.week_end, y=seg.city_max, mode="lines", line=dict(width=0),
                                 fill="tonexty", fillcolor=BAND, legendgroup="band", showlegend=k == 0,
                                 name="Range across cities (cheapest – dearest)",
                                 customdata=seg[["cheapest", "dearest", "city_min"]],
                                 hovertemplate="Cities: Rs %{customdata[2]:,.0f} (%{customdata[0]}) – "
                                               "Rs %{y:,.0f} (%{customdata[1]})<extra></extra>"))
    fig.add_trace(go.Scatter(x=g.week_end, y=g.national_avg_price, mode="lines+markers",
                             name="National average", connectgaps=False,
                             line=dict(color=BLUE, width=2), marker=dict(size=8),
                             customdata=g.wow_pct_change,
                             hovertemplate="National Rs %{y:,.2f} (WoW %{customdata:+.2f}%)<extra></extra>"))
    fig.update_layout(title=title, yaxis_title=f"PKR per {unit}")
    st.plotly_chart(layout(fig, 440), use_container_width=True)
    st.caption(f"This week {short(item, 40)} costs {spread:.0f}% more in {last.dearest} "
               f"(Rs {last.city_max:,.0f}) than in {last.cheapest} (Rs {last.city_min:,.0f}). "
               "Gaps = weeks PBS published no Excel file.")

    # biggest movers this week
    mv = latest.dropna(subset=["wow_pct_change"]).sort_values("wow_pct_change")
    movers = pd.concat([mv.head(7), mv.tail(7)]).drop_duplicates("item_no")
    top, bottom = mv.iloc[-1], mv.iloc[0]
    fig = go.Figure(go.Bar(
        x=movers.wow_pct_change, y=[short(i, 30) for i in movers["item"]], orientation="h",
        marker_color=[RED if v > 0 else BLUE for v in movers.wow_pct_change],
        text=[signed(v) for v in movers.wow_pct_change], textposition="outside", cliponaxis=False,
        customdata=movers[["item", "national_avg_price"]],
        hovertemplate="%{customdata[0]}<br>%{x:+.2f}% week on week · Rs %{customdata[1]:,.2f}<extra></extra>",
    ))
    fig.update_layout(
        title=f"Biggest movers in the week of {wk:%d %b %Y}: {short(top['item'], 30)} "
              f"{top.wow_pct_change:+.1f}%, {short(bottom['item'], 30)} {bottom.wow_pct_change:+.1f}%",
        xaxis=dict(ticksuffix="%", zeroline=True, zerolinecolor=MUTED), bargap=0.25)
    st.plotly_chart(layout(fig, 470, hover="closest"), use_container_width=True)
    st.caption("Red = price rose, blue = price fell, versus the previous published week.")

    with st.expander("Data table"):
        st.dataframe(df, use_container_width=True, hide_index=True)


def page_cities_items() -> None:
    header("Cities & items", "Where is it cheaper to live?",
           "Each city's average price for each item, compared with the national average for the latest week.")
    df = q("""
        WITH latest AS (SELECT max(week_end) w FROM analytics.fct_city_price)
        SELECT c.city, c.province, c.lat, c.lon, i.item_no, i.item, f.price_avg, m.national_avg_price,
               100.0 * (f.price_avg / m.national_avg_price - 1) AS pct_vs_nat
        FROM analytics.fct_city_price f
        JOIN latest ON f.week_end = latest.w
        JOIN analytics.dim_city c USING (city_code)
        JOIN analytics.dim_item i USING (item_no)
        JOIN analytics.mart_weekly_prices_fx m ON m.week_end = f.week_end AND m.item_no = f.item_no
        WHERE f.status = 'ok'""")
    wk = latest_week()

    provinces = sorted(df.province.unique())
    chosen = st.multiselect("Provinces", provinces, default=provinces)
    df = df[df.province.isin(chosen)]
    if df.empty:
        st.info("Select at least one province.")
        return

    cities = (df.groupby(["city", "province", "lat", "lon"], as_index=False)["pct_vs_nat"].mean()
              .sort_values("pct_vs_nat"))
    dear, cheap = cities.iloc[-1], cities.iloc[0]
    st.subheader(f"{dear.city} is the most expensive city ({dear.pct_vs_nat:+.1f}% vs national average); "
                 f"{cheap.city} the cheapest ({cheap.pct_vs_nat:+.1f}%)")

    left, right = st.columns([3, 2])
    lim = max(10.0, float(cities.pct_vs_nat.abs().max()))
    geo = go.Figure(go.Scattergeo(
        lat=cities.lat, lon=cities.lon, text=cities.city, mode="markers+text",
        textposition=[LABEL_POS.get(c, "top center") for c in cities.city],
        textfont=dict(size=11),
        marker=dict(size=18, color=cities.pct_vs_nat, colorscale=DIVERGING, cmin=-lim, cmax=lim, cmid=0,
                    line=dict(width=2, color="white"),
                    colorbar=dict(title="% vs<br>national", ticksuffix="%", thickness=12)),
        customdata=cities[["province", "pct_vs_nat"]],
        hovertemplate="<b>%{text}</b> (%{customdata[0]})<br>%{customdata[1]:+.1f}% vs national average"
                      "<extra></extra>",
    ))
    geo.update_geos(fitbounds="locations", showcountries=True, countrycolor="rgba(128,128,128,0.6)",
                    showland=True, landcolor="rgba(128,128,128,0.10)", showocean=False,
                    showlakes=False, showcoastlines=True, coastlinecolor="rgba(128,128,128,0.5)",
                    bgcolor="rgba(0,0,0,0)", projection_type="mercator")
    geo.update_layout(title=f"City price index, week of {wk:%d %b %Y}", height=520,
                      margin=dict(l=0, r=0, t=50, b=0), paper_bgcolor="rgba(0,0,0,0)")
    left.plotly_chart(geo, use_container_width=True)

    rank = go.Figure(go.Bar(
        x=cities.pct_vs_nat, y=cities.city, orientation="h",
        marker_color=[RED if v > 0 else BLUE for v in cities.pct_vs_nat],
        text=[signed(v) for v in cities.pct_vs_nat], textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: %{x:+.1f}% vs national average<extra></extra>",
    ))
    pad = 0.45 * float(cities.pct_vs_nat.abs().max())
    rank.update_layout(title="Average across all items", bargap=0.25,
                       xaxis=dict(ticksuffix="%", zeroline=True, zerolinecolor=MUTED,
                                  range=[min(0.0, cities.pct_vs_nat.min()) - pad,
                                         max(0.0, cities.pct_vs_nat.max()) + pad]))
    right.plotly_chart(layout(rank, 520, hover="closest"), use_container_width=True)

    grid = df.pivot_table(index="city", columns="item", values="pct_vs_nat").reindex(
        cities.city.tolist()[::-1])
    order = df.drop_duplicates("item").sort_values("item_no")["item"]
    grid = grid[[c for c in order if c in grid.columns]]
    full = [[c] * len(grid.index) for c in grid.columns]
    labels = [f"{df.loc[df['item'] == c, 'item_no'].iloc[0]}. {short(c, 22)}" for c in grid.columns]
    fig = go.Figure(go.Heatmap(
        z=grid.values, x=labels, y=grid.index, colorscale=DIVERGING, zmid=0, zmin=-50, zmax=50,
        xgap=2, ygap=2, colorbar=dict(title="% vs<br>national", ticksuffix="%", thickness=12),
        customdata=list(map(list, zip(*full))),
        hovertemplate="%{y} · %{customdata}<br>%{z:+.1f}% vs national average<extra></extra>",
    ))
    fig.update_layout(title="Every item in every city (cities ordered by price index)",
                      xaxis=dict(tickangle=-60, tickfont=dict(size=10)))
    st.plotly_chart(layout(fig, 700, hover="closest"), use_container_width=True)
    st.caption("Blue = cheaper than the national average, red = dearer, grey = at the average. "
               "Colour is clipped at ±50%. Blank cells: price not reported that week.")

    idx = df.loc[df.groupby("item")["price_avg"].idxmin(), ["item_no", "item", "city", "price_avg"]]
    idx_max = df.loc[df.groupby("item")["price_avg"].idxmax(), ["item_no", "city", "price_avg"]]
    t = idx.merge(idx_max, on="item_no", suffixes=("_cheapest", "_dearest")).sort_values("item_no")
    t["spread_pct"] = (100 * (t.price_avg_dearest / t.price_avg_cheapest - 1)).round(1)
    widest = t.loc[t.spread_pct.idxmax()]
    st.subheader(f"Widest gap: {widest['item']} costs {widest.spread_pct:.0f}% more in "
                 f"{widest.city_dearest} than in {widest.city_cheapest}")
    st.dataframe(
        t.rename(columns={"item_no": "#", "item": "Item", "city_cheapest": "Cheapest city",
                          "price_avg_cheapest": "Rs (cheapest)", "city_dearest": "Most expensive city",
                          "price_avg_dearest": "Rs (dearest)", "spread_pct": "Gap"}),
        hide_index=True, use_container_width=True, height=420,
        column_config={"Gap": st.column_config.ProgressColumn(
            "Gap", format="%.0f%%", min_value=0, max_value=float(t.spread_pct.max()))},
    )


def page_rupee() -> None:
    header("Rupee vs prices", "Does the exchange rate show up in shop prices?",
           "USD/PKR is SBP's weighted-average customer selling rate on the price week's date "
           "(or the closest earlier working day).")
    item_no, item, unit = item_picker("fx_item", default="Cooking Oil DALDA or Other Similar Brand (SN), 5 Litre Tin")
    allw = q("SELECT week_end, item_no, item, national_avg_price, usd_sell_pkr "
             "FROM analytics.mart_weekly_prices_fx ORDER BY week_end")
    df = allw[allw.item_no == item_no].reset_index(drop=True)
    f, l = df.iloc[0], df.iloc[-1]
    fx_ch, px_ch = pct(f.usd_sell_pkr, l.usd_sell_pkr), pct(f.national_avg_price, l.national_avg_price)
    corr = df.usd_sell_pkr.corr(df.national_avg_price)
    rupee = "weakened" if fx_ch > 0 else "strengthened"
    name = short(item, 30)

    c1, c2, c3 = st.columns(3)
    c1.metric("USD/PKR now", f"{l.usd_sell_pkr:.2f}", f"{fx_ch:+.1f}% since {f.week_end:%b %Y}",
              delta_color="inverse", border=True)
    c2.metric(f"{name} now", f"Rs {l.national_avg_price:,.0f}", f"{px_ch:+.1f}% since {f.week_end:%b %Y}",
              delta_color="inverse", border=True)
    c3.metric("Correlation (r)", f"{corr:+.2f}", "weekly levels, same period", delta_color="off", delta_arrow="off", border=True)

    title = (f"Since {f.week_end:%b %Y} USD/PKR moved {fx_ch:+.1f}% (rupee {rupee}) "
             f"while {name} {verb(px_ch)}")
    g = with_gaps(df)
    tab1, tab2 = st.tabs(["Indexed (start = 100)", "Actual values"])
    with tab1:
        idx_px = 100 * g.national_avg_price / f.national_avg_price
        idx_fx = 100 * g.usd_sell_pkr / f.usd_sell_pkr
        fig = go.Figure()
        fig.add_hline(y=100, line=dict(color=MUTED, width=1, dash="dot"))
        fig.add_trace(go.Scatter(x=g.week_end, y=idx_px, name=name, mode="lines", connectgaps=False,
                                 line=dict(color=BLUE, width=2),
                                 hovertemplate="%{y:.1f}<extra>" + name + "</extra>"))
        fig.add_trace(go.Scatter(x=g.week_end, y=idx_fx, name="USD/PKR", mode="lines", connectgaps=False,
                                 line=dict(color=ORANGE, width=2),
                                 hovertemplate="%{y:.1f}<extra>USD/PKR</extra>"))
        for y, label, color in [(idx_px.dropna().iloc[-1], name, BLUE), (idx_fx.dropna().iloc[-1], "USD/PKR", ORANGE)]:
            fig.add_annotation(x=g.week_end.iloc[-1], y=y, text=f"{label} {y:.0f}", showarrow=False,
                               xanchor="left", xshift=6, font=dict(color=color, size=12))
        fig.update_layout(title=title, yaxis_title=f"index, {f.week_end:%d %b %Y} = 100",
                          showlegend=False, margin=dict(r=140))
        st.plotly_chart(layout(fig, 460), use_container_width=True)
    with tab2:
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.1,
                            subplot_titles=(f"{name}: national average (PKR per {unit})",
                                            "USD/PKR: SBP weighted-average customer selling rate"))
        fig.add_trace(go.Scatter(x=g.week_end, y=g.national_avg_price, name=name, mode="lines",
                                 line=dict(color=BLUE, width=2), connectgaps=False,
                                 hovertemplate="Rs %{y:,.2f}<extra>" + name + "</extra>"), 1, 1)
        fig.add_trace(go.Scatter(x=g.week_end, y=g.usd_sell_pkr, name="USD/PKR", mode="lines",
                                 line=dict(color=ORANGE, width=2), connectgaps=False,
                                 hovertemplate="%{y:.2f} PKR per USD<extra>USD/PKR</extra>"), 2, 1)
        fig.update_layout(title=title)
        st.plotly_chart(layout(fig, 560), use_container_width=True)

    # which items track the rupee?
    cor = (allw.groupby(["item_no", "item"])
           .apply(lambda d: d.national_avg_price.corr(d.usd_sell_pkr), include_groups=False)
           .rename("r").reset_index().dropna().sort_values("r"))
    n_with, n_against = int((cor.r > 0.5).sum()), int((cor.r < -0.5).sum())
    fig = go.Figure(go.Bar(
        x=[short(i, 22) for i in cor["item"]], y=cor.r,
        marker_color=[ORANGE if n == item_no else (RED if r > 0 else BLUE) for n, r in zip(cor.item_no, cor.r)],
        customdata=cor["item"], hovertemplate="%{customdata}<br>r = %{y:+.2f}<extra></extra>",
    ))
    fig.update_layout(
        title=f"{n_with} items move with the dollar (r > 0.5) and {n_against} move against it (r < −0.5); "
              f"{name} highlighted",
        yaxis=dict(range=[-1, 1], title="correlation with USD/PKR"),
        xaxis=dict(tickangle=-60, tickfont=dict(size=10)), bargap=0.2)
    st.plotly_chart(layout(fig, 480, hover="closest"), use_container_width=True)
    st.caption("Correlation only, not causation: over ~1.5 years both series mostly trend, and prices respond to "
               "fuel, taxes, harvests and seasons. Red = moves with USD/PKR, blue = moves against it.")
    with st.expander("Data table"):
        st.dataframe(df, use_container_width=True, hide_index=True)


def page_health() -> None:
    header("Pipeline health", "Can you trust this data?",
           "Every run is logged; bad rows are quarantined with a reason instead of being dropped.")
    runs = q("SELECT * FROM analytics.mart_pipeline_health ORDER BY started_at")
    last = runs.iloc[-1]
    quar = q("""SELECT 'prices' AS dataset, reason, count(*) n FROM main.quarantine GROUP BY ALL
                UNION ALL SELECT 'fx', reason, count(*) FROM main.quarantine_fx GROUP BY ALL""")
    n_quar = int(quar.n.sum()) if len(quar) else 0
    nr = q("""SELECT week_end, sum((status = 'not_reported')::INT) AS n, count(*) AS cells
              FROM analytics.fct_city_price GROUP BY ALL ORDER BY week_end""")
    nr["week_end"] = pd.to_datetime(nr["week_end"])

    wk = nr.week_end.max()
    age = (pd.Timestamp(date.today()) - wk).days
    if age <= 9:
        st.success(f"✓ Up to date: latest price week is {wk:%d %b %Y} ({age} days ago).")
    elif age <= 16:
        st.warning(f"⚠ One week behind: latest price week is {wk:%d %b %Y} ({age} days ago).")
    else:
        st.error(f"✕ Stale: latest price week is {wk:%d %b %Y} ({age} days ago).")

    st.markdown("**Last run, stage by stage**")
    cols = st.columns(5)
    cols[0].metric("1 · Files found", int(last.files_seen), border=True)
    cols[1].metric("2 · Files parsed", int(last.files_parsed), f"{last.parse_success_pct:.0f}% success",
                   delta_color="off", delta_arrow="off", border=True)
    cols[2].metric("3 · Rows loaded", f"{int(last.rows_loaded):,}", border=True)
    cols[3].metric("4 · Passed validation", f"{last.validation_pass_pct:.2f}%", f"{n_quar} quarantined",
                   delta_color="off", delta_arrow="off", border=True)
    cols[4].metric("5 · Price cells reported", f"{1 - nr.n.sum() / nr.cells.sum():.2%}",
                   f"{int(nr.n.sum())} not reported", delta_color="off", delta_arrow="off", border=True)

    # coverage calendar: every week between first and last, published or not
    weeks = pd.date_range(nr.week_end.min() - pd.Timedelta(days=3), wk + pd.Timedelta(days=3), freq="W-THU")
    have = set(nr.week_end.dt.to_period("W-SAT"))
    cal = pd.DataFrame({"week": weeks})
    cal["published"] = cal.week.dt.to_period("W-SAT").isin(have)
    cal["year"] = cal.week.dt.isocalendar().year.astype(int)
    cal["wk"] = cal.week.dt.isocalendar().week.astype(int)
    missing = int((~cal.published).sum())
    z = cal.pivot_table(index="year", columns="wk", values="published", aggfunc="max").astype(float)
    hover = cal.assign(t=cal.week.dt.strftime("week of %d %b %Y") + cal.published.map(
        {True: " · published", False: " · no Excel file"})).pivot_table(
        index="year", columns="wk", values="t", aggfunc="first")
    fig = go.Figure(go.Heatmap(
        z=z.values, x=z.columns, y=[str(y) for y in z.index], text=hover.values,
        colorscale=[[0, "rgba(128,128,128,0.22)"], [1, BLUE]], zmin=0, zmax=1, showscale=False,
        xgap=3, ygap=3, hovertemplate="%{text}<extra></extra>",
    ))
    fig.update_layout(title=f"PBS published an Excel file for {len(nr)} of {len(cal)} weeks since "
                            f"{nr.week_end.min():%b %Y} ({missing} weeks missing)",
                      xaxis=dict(title="ISO week of year", dtick=4), yaxis=dict(type="category", autorange="reversed"))
    st.plotly_chart(layout(fig, 240, hover="closest"), use_container_width=True)
    st.caption("Blue = published and loaded, grey = no Excel workbook that week.")

    worst = nr.loc[nr.n.idxmax()]
    fig = go.Figure(go.Bar(
        x=nr.week_end, y=nr.n, marker_color=BLUE,
        hovertemplate="%{x|%d %b %Y}<br>%{y} of 867 cells not reported<extra></extra>",
    ))
    fig.update_layout(bargap=0.2, title=f"Prices not reported in {int(nr.n.sum())} of {int(nr.cells.sum()):,} "
                                        f"cells (peak {int(worst.n)} in week of {worst.week_end:%d %b %Y})",
                      yaxis_title="cells not reported (0/0/0)", showlegend=False)
    st.plotly_chart(layout(fig, 340), use_container_width=True)

    if n_quar:
        fig = go.Figure(go.Bar(x=quar.n, y=quar.dataset + " · " + quar.reason, orientation="h",
                               marker_color=BLUE))
        fig.update_layout(title="Quarantined rows by reason")
        st.plotly_chart(layout(fig, 300, hover="closest"), use_container_width=True)
    else:
        st.info("No rows quarantined: every parsed row passed the numeric, min ≤ avg ≤ max and FX checks.")

    with st.expander("Run log, failed files and incomplete weeks"):
        st.markdown("**Runs**")
        st.dataframe(runs, hide_index=True, use_container_width=True)
        errs = q("SELECT source_file, error_type, message, logged_at FROM main.file_errors ORDER BY logged_at DESC")
        st.markdown("**Files that failed to parse**")
        st.write("None." if errs.empty else "")
        if not errs.empty:
            st.dataframe(errs, hide_index=True, use_container_width=True)
        comp = q("SELECT * FROM main.week_completeness WHERE NOT is_complete ORDER BY week_end")
        st.markdown("**Weeks with missing cities or items**")
        st.write("None: all weeks have 17 cities × 51 items." if comp.empty else "")
        if not comp.empty:
            st.dataframe(comp, hide_index=True, use_container_width=True)


def main() -> None:
    if not DB.exists() and not any(PUBLISHED.glob("*__*.parquet")):
        st.error(f"No data found: neither {DB.name} nor data/published/. Run the pipeline first (see README).")
        st.stop()
    nav = st.navigation([
        st.Page(page_overview, title="Overview", icon="📊", default=True),
        st.Page(page_cities_items, title="Cities & items", icon="🗺️", url_path="cities"),
        st.Page(page_rupee, title="Rupee vs prices", icon="💱", url_path="rupee"),
        st.Page(page_health, title="Pipeline health", icon="🩺", url_path="health"),
    ])
    sidebar()
    nav.run()
    footer()


if __name__ == "__main__":
    main()
