"""
GUI dashboard for the Surat vs Rajkot traffic congestion database.

Run with:
    streamlit run dashboard.py

Opens in your browser automatically. Reads traffic_data.db, which the
collector (traffic_congestion.py / the scheduled task) fills in over time —
no API key needed here, this only reads data that's already been collected.
"""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import db

CITY_COLORS = {"Surat": "#257de0", "Rajkot": "#f47230"}
WEEKDAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

st.set_page_config(page_title="Traffic Congestion Dashboard", layout="wide")


@st.cache_data(ttl=60)
def load_data():
    return db.load_dataframe()


def congestion_status(pct):
    if pct < 20:
        return "🟢", "Light"
    elif pct < 40:
        return "🟡", "Moderate"
    elif pct < 60:
        return "🟠", "Heavy"
    return "🔴", "Severe"


df = load_data()

st.title("Traffic Congestion Dashboard — Surat vs Rajkot")

if df.empty:
    st.warning(
        "No data yet. Run `python traffic_congestion.py snapshot` at least once, "
        "or set up the scheduled task, then reload this page."
    )
    st.stop()

df["congestion_pct"] = df["congestion_ratio"] * 100
df["date"] = df["timestamp"].dt.date
df["hour"] = df["timestamp"].dt.hour
df["weekday"] = df["timestamp"].dt.day_name()

# --- Top status cards: current reading per city, independent of filters ---
latest_ts = df["timestamp"].max()
latest = df[df["timestamp"] == latest_ts]
days_collected = (df["date"].max() - df["date"].min()).days + 1

card_cols = st.columns(len(CITY_COLORS) + 2)
card_cols[0].metric("Days of data collected", f"{days_collected} / 100")
card_cols[1].metric("Total readings", f"{len(df):,}")
for i, city in enumerate(sorted(CITY_COLORS)):
    city_latest = latest.loc[latest["city"] == city, "congestion_pct"]
    col = card_cols[i + 2]
    if city_latest.empty:
        col.metric(city, "no data")
        continue
    pct = city_latest.mean()
    icon, label = congestion_status(pct)
    col.markdown(f"**{city}**")
    col.markdown(f"## {icon} {pct:.0f}%")
    col.caption(f"{label} traffic — as of {latest_ts.strftime('%d %b, %H:%M')} IST")

st.divider()

# --- Filters ---
f1, f2, f3 = st.columns([1, 1.4, 1.6])
with f1:
    cities = st.multiselect("City", sorted(df["city"].unique()), default=sorted(df["city"].unique()))
with f2:
    available_routes = sorted(df[df["city"].isin(cities)]["route"].unique()) if cities else []
    routes = st.multiselect("Route (optional)", available_routes, default=[])
with f3:
    min_date, max_date = df["date"].min(), df["date"].max()
    date_range = st.date_input("Date range", (min_date, max_date), min_value=min_date, max_value=max_date)

filtered = df[df["city"].isin(cities)] if cities else df.iloc[0:0]
if routes:
    filtered = filtered[filtered["route"].isin(routes)]
if isinstance(date_range, tuple) and len(date_range) == 2:
    start, end = date_range
    filtered = filtered[(filtered["date"] >= start) & (filtered["date"] <= end)]

if filtered.empty:
    st.info("No data for the selected filters.")
    st.stop()

# --- Chart 1: congestion trend over time ---
st.subheader("Congestion trend over time")
trend = (
    filtered.groupby([pd.Grouper(key="timestamp", freq="D"), "city"])["congestion_pct"]
    .mean()
    .reset_index()
)
fig1 = go.Figure()
for city in sorted(trend["city"].unique()):
    sub = trend[trend["city"] == city]
    fig1.add_trace(
        go.Scatter(
            x=sub["timestamp"],
            y=sub["congestion_pct"],
            mode="lines+markers",
            name=city,
            line=dict(color=CITY_COLORS.get(city, "#666666"), width=2),
            marker=dict(size=6),
        )
    )
fig1.update_layout(
    template="simple_white",
    yaxis_title="Avg congestion (%)",
    legend_title=None,
    margin=dict(t=10, r=10),
    hovermode="x unified",
)
st.plotly_chart(fig1, use_container_width=True)

# --- Chart 2: average congestion by route ---
st.subheader("Average congestion by route")
by_route = filtered.groupby(["city", "route"])["congestion_pct"].mean().reset_index()
fig2 = px.bar(
    by_route.sort_values("congestion_pct"),
    x="congestion_pct",
    y="route",
    color="city",
    barmode="group",
    orientation="h",
    color_discrete_map=CITY_COLORS,
)
fig2.update_layout(
    template="simple_white",
    xaxis_title="Avg congestion (%)",
    yaxis_title=None,
    legend_title=None,
    margin=dict(t=10, r=10),
)
st.plotly_chart(fig2, use_container_width=True)

# --- Chart 3: congestion heatmap by hour and day of week ---
st.subheader("Congestion by hour and day of week")
heat_city = st.selectbox("City", sorted(filtered["city"].unique()))
heat_df = filtered[filtered["city"] == heat_city]
pivot = heat_df.pivot_table(index="weekday", columns="hour", values="congestion_pct", aggfunc="mean")
pivot = pivot.reindex([d for d in WEEKDAY_ORDER if d in pivot.index])
fig3 = go.Figure(
    data=go.Heatmap(
        z=pivot.values,
        x=pivot.columns,
        y=pivot.index,
        colorscale="Blues",
        colorbar=dict(title="%"),
    )
)
fig3.update_layout(template="simple_white", margin=dict(t=10, r=10), xaxis_title="Hour of day")
st.plotly_chart(fig3, use_container_width=True)

# --- Raw data + export ---
st.subheader("Raw data")
st.dataframe(
    filtered.sort_values("timestamp", ascending=False).drop(columns=["date", "hour", "weekday"]),
    use_container_width=True,
    height=300,
)
st.download_button(
    "Download filtered data as CSV",
    filtered.to_csv(index=False),
    file_name="traffic_data_export.csv",
)
