"""
GUI dashboard for the Surat vs Rajkot traffic congestion database.

Run with:
    streamlit run dashboard.py

Opens in your browser automatically. Reads traffic_data.db, which the
collector (traffic_congestion.py / the scheduled task) fills in over time.
The "Manage monitored routes" section needs an API key (for geocoding
addresses) — it reads the same key as the collector.
"""

import os
import subprocess

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import db
import traffic_api

WEEKDAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

st.set_page_config(page_title="Traffic congestion dashboard", page_icon=":material/traffic:", layout="wide")

STATUS_BADGE_COLOR = {"Light": "green", "Moderate": "yellow", "Heavy": "orange", "Severe": "red"}
STATUS_ICON = {"Light": ":material/trending_down:", "Moderate": ":material/remove:", "Heavy": ":material/trending_up:", "Severe": ":material/priority_high:"}


def pull_latest_data():
    """Best-effort: pull whatever the GitHub Actions collector has pushed since
    we last checked. Silently does nothing if there's no internet, no git, or
    local changes in the way — the dashboard just shows what it already has."""
    try:
        subprocess.run(
            ["git", "pull", "--ff-only", "--quiet"],
            cwd=PROJECT_DIR, timeout=15, capture_output=True, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


@st.cache_data(ttl=60)
def load_data():
    pull_latest_data()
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

st.title("Traffic congestion dashboard — Surat vs Rajkot", icon=":material/traffic:")

if df.empty:
    st.warning(
        "No data yet. Run `python traffic_congestion.py snapshot` at least once, "
        "or set up the scheduled task, then reload this page."
    )
else:
    df["congestion_pct"] = df["congestion_ratio"] * 100
    df["date"] = df["timestamp"].dt.date
    df["hour"] = df["timestamp"].dt.hour
    df["weekday"] = df["timestamp"].dt.day_name()
    city_colors = traffic_api.assign_colors(df["city"].unique())

    # --- Top status cards: current reading per city, independent of filters ---
    latest_ts = df["timestamp"].max()
    latest = df[df["timestamp"] == latest_ts]
    days_collected = (df["date"].max() - df["date"].min()).days + 1
    all_cities = sorted(city_colors)

    card_cols = st.columns(len(all_cities) + 2)
    card_cols[0].metric("Days of data collected", f"{days_collected} / 100", border=True)
    card_cols[1].metric("Total readings", f"{len(df):,}", border=True)
    for i, city in enumerate(all_cities):
        city_latest = latest.loc[latest["city"] == city, "congestion_pct"]
        col = card_cols[i + 2]
        if city_latest.empty:
            col.metric(city, "no data")
            continue
        pct = city_latest.mean()
        _, label = congestion_status(pct)
        col.metric(city, f"{pct:.0f}%", border=True)
        col.badge(f"{label} traffic", icon=STATUS_ICON[label], color=STATUS_BADGE_COLOR[label])
        col.caption(f"as of {latest_ts.strftime('%d %b, %H:%M')} IST")

    # --- Junction status overview: every monitored route, one row each ---
    st.subheader("Junction status overview", icon=":material/signpost:")
    st.caption(
        "Current congestion status for every monitored route and junction — for reporting and quick review. "
        "To add a new one, see \"Manage monitored locations\" further down this page."
    )

    latest_per_route = df.loc[df.groupby(["city", "route"])["timestamp"].idxmax()].copy()
    latest_per_route["Status"] = latest_per_route["congestion_pct"].map(
        lambda p: "{} {}".format(*congestion_status(p))
    )
    status_table = (
        latest_per_route[["city", "route", "congestion_pct", "Status", "timestamp"]]
        .rename(columns={"city": "City", "route": "Junction / route", "congestion_pct": "Congestion (%)", "timestamp": "As of"})
        .sort_values(["City", "Junction / route"])
    )

    st.dataframe(
        status_table,
        hide_index=True,
        width="stretch",
        column_config={
            "Congestion (%)": st.column_config.NumberColumn(format="%.1f%%"),
            "As of": st.column_config.DatetimeColumn(format="DD MMM, HH:mm"),
        },
        alt="Current congestion status for every monitored junction",
    )
    st.download_button(
        "Download junction status as CSV",
        status_table.to_csv(index=False),
        file_name="junction_status_overview.csv",
        icon=":material/download:",
    )

    # --- Filters ---
    f1, f2, f3 = st.columns([1, 1.4, 1.6])
    with f1:
        cities = st.multiselect("City", all_cities, default=all_cities)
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
    else:
        # --- Chart 1: congestion trend over time ---
        st.subheader("Congestion trend over time", icon=":material/show_chart:")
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
                    line=dict(color=city_colors.get(city, "#666666"), width=2),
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
        st.plotly_chart(fig1, width="stretch", alt="Average daily congestion over time, by city")

        # --- Chart 2: average congestion by route ---
        st.subheader("Average congestion by route", icon=":material/bar_chart:")
        by_route = filtered.groupby(["city", "route"])["congestion_pct"].mean().reset_index()
        fig2 = px.bar(
            by_route.sort_values("congestion_pct"),
            x="congestion_pct",
            y="route",
            color="city",
            barmode="group",
            orientation="h",
            color_discrete_map=city_colors,
        )
        fig2.update_layout(
            template="simple_white",
            xaxis_title="Avg congestion (%)",
            yaxis_title=None,
            legend_title=None,
            margin=dict(t=10, r=10),
        )
        st.plotly_chart(fig2, width="stretch", alt="Average congestion by route, grouped by city")

        # --- Chart 3: congestion heatmap by hour and day of week ---
        st.subheader("Congestion by hour and day of week", icon=":material/calendar_view_week:")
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
        st.plotly_chart(fig3, width="stretch", alt=f"Congestion heatmap by hour and weekday for {heat_city}")

        # --- Chart 4: hourly profile for one route/junction ---
        st.subheader("When is a specific junction congested?", icon=":material/schedule:")
        hc1, hc2 = st.columns(2)
        with hc1:
            profile_city = st.selectbox("City", sorted(filtered["city"].unique()), key="profile_city")
        with hc2:
            profile_routes = sorted(filtered.loc[filtered["city"] == profile_city, "route"].unique())
            profile_route = st.selectbox("Route", profile_routes, key="profile_route")

        route_df = filtered[(filtered["city"] == profile_city) & (filtered["route"] == profile_route)]
        hourly = route_df.groupby("hour")["congestion_pct"].mean().reindex(range(24))

        fig4 = go.Figure(go.Bar(x=hourly.index, y=hourly.values, marker_color="#257de0"))
        fig4.update_layout(
            template="simple_white",
            xaxis_title="Hour of day",
            yaxis_title="Avg congestion (%)",
            margin=dict(t=10, r=10),
            xaxis=dict(dtick=1),
        )
        st.plotly_chart(
            fig4, width="stretch",
            alt=f"Average congestion by hour of day for {profile_route} in {profile_city}",
        )

        hourly_known = hourly.dropna()
        if hourly_known.empty:
            st.info("Not enough data yet for this route to show an hourly pattern.")
        else:
            free_hours = sorted(h for h, v in hourly_known.items() if v < 20)
            congested_hours = sorted(h for h, v in hourly_known.items() if v >= 40)

            def format_hours(hours):
                return ", ".join(f"{h:02d}:00" for h in hours) if hours else "none observed so far"

            st.markdown(f":green-badge[Free-flowing] under 20% congestion — {format_hours(free_hours)}")
            st.markdown(f":red-badge[Congested] 40%+ congestion — {format_hours(congested_hours)}")

        # --- Raw data + export ---
        st.subheader("Raw data", icon=":material/table_chart:")
        st.dataframe(
            filtered.sort_values("timestamp", ascending=False).drop(columns=["date", "hour", "weekday"]),
            width="stretch",
            height=300,
            alt="Filtered traffic readings, most recent first",
        )
        dl1, dl2 = st.columns(2)
        with dl1:
            st.download_button(
                "Download filtered data as CSV",
                filtered.to_csv(index=False),
                file_name="traffic_data_export.csv",
                icon=":material/download:",
            )
        with dl2:
            st.download_button(
                "Download complete dataset as CSV",
                df.to_csv(index=False),
                file_name="traffic_data_complete.csv",
                icon=":material/download:",
                help="Every reading ever collected, ignoring the filters above — nothing is ever deleted from the database.",
            )

# --- Manage monitored locations (routes and junctions) ---
st.subheader("Manage monitored locations", icon=":material/edit_road:")
st.caption(
    "Add or remove what the collector checks. Save here, then push to GitHub "
    "so the scheduled collector picks up the change too."
)

cities_config = traffic_api.load_cities()
for _cfg in cities_config.values():
    _cfg.setdefault("routes", [])
    _cfg.setdefault("junctions", [])

st.markdown("**Routes** — congestion between two points (via Google)")

with st.expander("Add a route by place name", icon=":material/add_location:"):
    with st.form("search_route_form", border=False):
        new_city = st.text_input("City", key="new_route_city")
        new_route = st.text_input("Route label", placeholder="e.g. Ring Road -> Station", key="new_route_label")
        origin_query = st.text_input("Origin — place name", key="new_route_origin_query")
        dest_query = st.text_input("Destination — place name", key="new_route_dest_query")
        search_submitted = st.form_submit_button("Search", icon=":material/search:")

    if search_submitted:
        if not (new_city and new_route and origin_query and dest_query):
            st.error("Fill in all four fields.")
            st.session_state.pop("route_candidates", None)
        else:
            try:
                api_key = traffic_api.get_api_key()
                origin_results = traffic_api.search_places(f"{origin_query}, {new_city}", api_key)
                dest_results = traffic_api.search_places(f"{dest_query}, {new_city}", api_key)
            except (RuntimeError, SystemExit) as e:
                st.error(f"Search failed: {e}")
                st.session_state.pop("route_candidates", None)
            else:
                if not origin_results or not dest_results:
                    st.error("No matching places found for one of them — try a more specific name.")
                    st.session_state.pop("route_candidates", None)
                else:
                    st.session_state["route_candidates"] = {
                        "city": new_city,
                        "route": new_route,
                        "origin_results": origin_results,
                        "dest_results": dest_results,
                    }

    candidates = st.session_state.get("route_candidates")
    if candidates:
        st.caption(f"Pick the correct match for **{candidates['route']}** in {candidates['city']}:")
        origin_options = [f"{r['name']} — {r['address']}" for r in candidates["origin_results"]]
        dest_options = [f"{r['name']} — {r['address']}" for r in candidates["dest_results"]]
        origin_choice = st.selectbox("Origin match", origin_options, key="origin_choice")
        dest_choice = st.selectbox("Destination match", dest_options, key="dest_choice")
        if st.button("Add this route", icon=":material/add:", type="primary"):
            origin_pick = candidates["origin_results"][origin_options.index(origin_choice)]
            dest_pick = candidates["dest_results"][dest_options.index(dest_choice)]
            cities_config.setdefault(candidates["city"], {"routes": []})
            cities_config[candidates["city"]]["routes"].append(
                [candidates["route"], [origin_pick["lat"], origin_pick["lng"]], [dest_pick["lat"], dest_pick["lng"]]]
            )
            traffic_api.save_cities(cities_config)
            st.session_state.pop("route_candidates", None)
            st.success(f"Added '{candidates['route']}' in {candidates['city']}.")
            st.rerun()

    st.caption(
        "Can't find a place? Open it on [Google Maps](https://maps.google.com), right-click the exact spot, "
        "click the lat/lon shown at the top of the menu to copy it, then paste the numbers into the table below."
    )

st.caption("Or edit coordinates directly (add/remove rows with the table's own controls):")

route_records = [
    {
        "city": city,
        "route": label,
        "origin_lat": origin[0],
        "origin_lon": origin[1],
        "dest_lat": dest[0],
        "dest_lon": dest[1],
    }
    for city, cfg in cities_config.items()
    for label, origin, dest in cfg.get("routes", [])
]
routes_df = pd.DataFrame(
    route_records,
    columns=["city", "route", "origin_lat", "origin_lon", "dest_lat", "dest_lon"],
)

edited_routes = st.data_editor(
    routes_df,
    key="routes_editor",
    num_rows="dynamic",
    hide_index=True,
    column_config={
        "city": st.column_config.TextColumn("City"),
        "route": st.column_config.TextColumn("Route"),
        "origin_lat": st.column_config.NumberColumn("Origin lat", format="%.4f"),
        "origin_lon": st.column_config.NumberColumn("Origin lon", format="%.4f"),
        "dest_lat": st.column_config.NumberColumn("Dest lat", format="%.4f"),
        "dest_lon": st.column_config.NumberColumn("Dest lon", format="%.4f"),
    },
    alt="Editable table of monitored city routes and their coordinates",
)

if st.button("Save routes", icon=":material/save:", type="primary", key="save_routes"):
    new_cities = {city: {"routes": [], "junctions": cfg.get("junctions", [])} for city, cfg in cities_config.items()}
    for _, row in edited_routes.iterrows():
        if not row["city"] or not row["route"]:
            continue
        new_cities.setdefault(row["city"], {"routes": [], "junctions": []})
        new_cities[row["city"]]["routes"].append(
            [row["route"], [row["origin_lat"], row["origin_lon"]], [row["dest_lat"], row["dest_lon"]]]
        )
    traffic_api.save_cities(new_cities)
    st.cache_data.clear()
    st.success("Saved routes to routes_config.json.")
    st.rerun()

st.markdown("**Junctions** — congestion at a single point (via TomTom)")

with st.expander("Add a junction by place name", icon=":material/add_location:"):
    with st.form("search_junction_form", border=False):
        jn_city = st.text_input("City", key="new_junction_city")
        jn_label = st.text_input("Junction label", placeholder="e.g. Ayodhya Chowk", key="new_junction_label")
        jn_query = st.text_input("Place name", key="new_junction_query")
        jn_search_submitted = st.form_submit_button("Search", icon=":material/search:")

    if jn_search_submitted:
        if not (jn_city and jn_label and jn_query):
            st.error("Fill in all three fields.")
            st.session_state.pop("junction_candidates", None)
        else:
            try:
                api_key = traffic_api.get_api_key()
                jn_results = traffic_api.search_places(f"{jn_query}, {jn_city}", api_key)
            except (RuntimeError, SystemExit) as e:
                st.error(f"Search failed: {e}")
                st.session_state.pop("junction_candidates", None)
            else:
                if not jn_results:
                    st.error("No matching places found — try a more specific name.")
                    st.session_state.pop("junction_candidates", None)
                else:
                    st.session_state["junction_candidates"] = {
                        "city": jn_city,
                        "label": jn_label,
                        "results": jn_results,
                    }

    jn_candidates = st.session_state.get("junction_candidates")
    if jn_candidates:
        st.caption(f"Pick the correct match for **{jn_candidates['label']}** in {jn_candidates['city']}:")
        jn_options = [f"{r['name']} — {r['address']}" for r in jn_candidates["results"]]
        jn_choice = st.selectbox("Match", jn_options, key="junction_choice")
        if st.button("Add this junction", icon=":material/add:", type="primary", key="add_junction"):
            jn_pick = jn_candidates["results"][jn_options.index(jn_choice)]
            cities_config.setdefault(jn_candidates["city"], {"routes": [], "junctions": []})
            cities_config[jn_candidates["city"]].setdefault("junctions", [])
            cities_config[jn_candidates["city"]]["junctions"].append(
                [jn_candidates["label"], [jn_pick["lat"], jn_pick["lng"]]]
            )
            traffic_api.save_cities(cities_config)
            st.session_state.pop("junction_candidates", None)
            st.success(f"Added '{jn_candidates['label']}' in {jn_candidates['city']}.")
            st.rerun()

    st.caption(
        "Can't find a place? Open it on [Google Maps](https://maps.google.com), right-click the exact spot, "
        "click the lat/lon shown at the top of the menu to copy it, then paste the numbers into the table below."
    )

junction_records = [
    {"city": city, "junction": label, "lat": point[0], "lon": point[1]}
    for city, cfg in cities_config.items()
    for label, point in cfg.get("junctions", [])
]
junctions_df = pd.DataFrame(junction_records, columns=["city", "junction", "lat", "lon"])

edited_junctions = st.data_editor(
    junctions_df,
    key="junctions_editor",
    num_rows="dynamic",
    hide_index=True,
    column_config={
        "city": st.column_config.TextColumn("City"),
        "junction": st.column_config.TextColumn("Junction"),
        "lat": st.column_config.NumberColumn("Latitude", format="%.4f"),
        "lon": st.column_config.NumberColumn("Longitude", format="%.4f"),
    },
    alt="Editable table of monitored junctions and their coordinates",
)

if st.button("Save junctions", icon=":material/save:", type="primary", key="save_junctions"):
    new_cities = {city: {"routes": cfg.get("routes", []), "junctions": []} for city, cfg in cities_config.items()}
    for _, row in edited_junctions.iterrows():
        if not row["city"] or not row["junction"]:
            continue
        new_cities.setdefault(row["city"], {"routes": [], "junctions": []})
        new_cities[row["city"]]["junctions"].append([row["junction"], [row["lat"], row["lon"]]])
    traffic_api.save_cities(new_cities)
    st.cache_data.clear()
    st.success("Saved junctions to routes_config.json.")
    st.rerun()
