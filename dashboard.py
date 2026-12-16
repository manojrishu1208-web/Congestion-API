"""
GUI dashboard for the Surat vs Rajkot traffic congestion database.

Run with:
    streamlit run dashboard.py

Opens in your browser automatically. Reads traffic_data.db, which the
collector (traffic_congestion.py / the scheduled GitHub Action) fills in
over time. The "Manage" sections need a Google Maps API key (routes and
junctions alike) — they read the same key as the collector.
"""

import os
import subprocess
from datetime import datetime, timezone

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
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


def _insert_reading(city, label, kind, r):
    conn = db.get_connection()
    db.insert_readings(conn, [{
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "city": city, "route": label, "kind": kind,
        "distance_m": r["distance_m"], "duration_s": r["duration_s"],
        "duration_in_traffic_s": r["duration_in_traffic_s"], "congestion_ratio": r["congestion_ratio"],
    }])
    conn.close()


def fetch_and_insert_route(city, label, origin, dest):
    """Best-effort immediate reading for a newly added route, so it shows up
    right away instead of waiting for the next scheduled collector run."""
    try:
        api_key = traffic_api.get_api_key()
        r = traffic_api.fetch_route_traffic(origin, dest, api_key)
    except (requests.RequestException, RuntimeError, SystemExit):
        return False
    _insert_reading(city, label, "route", r)
    return True


def fetch_and_insert_junction(city, label, point_a, point_b):
    """Best-effort immediate reading for a newly added junction (measured as a
    short Google route straddling it)."""
    try:
        api_key = traffic_api.get_api_key()
        r = traffic_api.fetch_route_traffic(point_a, point_b, api_key)
    except (requests.RequestException, RuntimeError, SystemExit):
        return False
    _insert_reading(city, label, "junction", r)
    return True


def render_location_section(sub_df, city_colors, kind, noun):
    """Renders the full set of views (status table, filters, charts, raw data)
    for one kind of monitored location ('route' or 'junction') inside its tab."""
    noun_plural = f"{noun.lower()}s"

    if sub_df.empty:
        st.info(f"No {noun_plural} data collected yet. Add one below to get started.")
        return

    cities_here = sorted(sub_df["city"].unique())
    # Each city's own most recent reading, independent of the others — a single
    # ad-hoc "add now" reading for one city must not make another city with
    # slightly older (but perfectly fine) data look like it has "no data".
    latest_per_city = sub_df.loc[sub_df.groupby("city")["timestamp"].idxmax()].set_index("city")

    # --- Per-city current status cards ---
    card_cols = st.columns(len(cities_here))
    for i, city in enumerate(cities_here):
        col = card_cols[i]
        if city not in latest_per_city.index:
            col.metric(city, "no data")
            continue
        row = latest_per_city.loc[city]
        pct = row["congestion_pct"]
        _, label = congestion_status(pct)
        col.metric(city, f"{pct:.0f}%", border=True)
        col.badge(f"{label} traffic", icon=STATUS_ICON[label], color=STATUS_BADGE_COLOR[label])
        col.caption(f"as of {row['timestamp'].strftime('%d %b, %H:%M')} IST")

    # --- Status overview: every monitored location, one row each ---
    st.subheader(f"{noun} status overview", icon=":material/signpost:")
    st.caption(f"Current congestion status for every monitored {noun_plural[:-1]} — for reporting and quick review.")

    latest_per_loc = sub_df.loc[sub_df.groupby(["city", "route"])["timestamp"].idxmax()].copy()
    latest_per_loc["Status"] = latest_per_loc["congestion_pct"].map(lambda p: "{} {}".format(*congestion_status(p)))
    status_table = (
        latest_per_loc[["city", "route", "congestion_pct", "Status", "timestamp"]]
        .rename(columns={"city": "City", "route": noun, "congestion_pct": "Congestion (%)", "timestamp": "As of"})
        .sort_values(["City", noun])
    )
    st.dataframe(
        status_table,
        hide_index=True,
        width="stretch",
        column_config={
            "Congestion (%)": st.column_config.NumberColumn(format="%.1f%%"),
            "As of": st.column_config.DatetimeColumn(format="DD MMM, HH:mm"),
        },
        alt=f"Current congestion status for every monitored {noun_plural[:-1]}",
        key=f"status_table_{kind}",
    )
    st.download_button(
        f"Download {noun_plural} status as CSV",
        status_table.to_csv(index=False),
        file_name=f"{kind}_status_overview.csv",
        icon=":material/download:",
        key=f"dl_status_{kind}",
    )

    # --- Filters ---
    f1, f2, f3 = st.columns([1, 1.4, 1.6])
    with f1:
        cities_sel = st.multiselect("City", cities_here, default=cities_here, key=f"city_filter_{kind}")
    with f2:
        available = sorted(sub_df[sub_df["city"].isin(cities_sel)]["route"].unique()) if cities_sel else []
        locs_sel = st.multiselect(f"{noun} (optional)", available, default=[], key=f"loc_filter_{kind}")
    with f3:
        min_date, max_date = sub_df["date"].min(), sub_df["date"].max()
        date_range = st.date_input("Date range", (min_date, max_date), min_value=min_date, max_value=max_date, key=f"date_filter_{kind}")

    filtered = sub_df[sub_df["city"].isin(cities_sel)] if cities_sel else sub_df.iloc[0:0]
    if locs_sel:
        filtered = filtered[filtered["route"].isin(locs_sel)]
    if isinstance(date_range, tuple) and len(date_range) == 2:
        start, end = date_range
        filtered = filtered[(filtered["date"] >= start) & (filtered["date"] <= end)]

    if filtered.empty:
        st.info("No data for the selected filters.")
        return

    # --- Chart 1: congestion trend over time ---
    st.subheader("Congestion trend over time", icon=":material/show_chart:")
    trend_mode = st.segmented_control(
        "Granularity", ["By day", "By time of day"], default="By day", key=f"trend_mode_{kind}"
    ) or "By day"
    if trend_mode == "By day":
        trend = (
            filtered.groupby([pd.Grouper(key="timestamp", freq="D"), "city"])["congestion_pct"]
            .mean()
            .reset_index()
        )
        trend_mode_line = "lines+markers"
    else:
        trend = filtered[["timestamp", "city", "congestion_pct"]].sort_values("timestamp")
        trend_mode_line = "lines+markers" if len(filtered) < 500 else "lines"
    fig1 = go.Figure()
    for city in sorted(trend["city"].unique()):
        sub = trend[trend["city"] == city]
        fig1.add_trace(
            go.Scatter(
                x=sub["timestamp"],
                y=sub["congestion_pct"],
                mode=trend_mode_line,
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
    trend_alt = "Average daily congestion" if trend_mode == "By day" else "Congestion at each reading, over time of day"
    st.plotly_chart(fig1, width="stretch", alt=f"{trend_alt}, by city, for {noun_plural}", key=f"chart_trend_{kind}")

    # --- Chart 2: average congestion by location ---
    st.subheader(f"Average congestion by {noun.lower()}", icon=":material/bar_chart:")
    by_loc = filtered.groupby(["city", "route"])["congestion_pct"].mean().reset_index()
    fig2 = px.bar(
        by_loc.sort_values("congestion_pct"),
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
    st.plotly_chart(fig2, width="stretch", alt=f"Average congestion by {noun.lower()}, grouped by city", key=f"chart_bar_{kind}")

    # --- Chart 3: congestion heatmap by hour and day of week ---
    st.subheader(f"{noun} congestion by hour and day of week", icon=":material/calendar_view_week:")
    heat_city = st.selectbox("City", sorted(filtered["city"].unique()), key=f"heat_city_{kind}")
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
    st.plotly_chart(fig3, width="stretch", alt=f"Congestion heatmap by hour and weekday for {heat_city} ({noun_plural})", key=f"chart_heat_{kind}")

    # --- Chart 4: hourly profile for one location ---
    st.subheader(f"When is a specific {noun.lower()} congested?", icon=":material/schedule:")
    hc1, hc2 = st.columns(2)
    with hc1:
        profile_city = st.selectbox("City", sorted(filtered["city"].unique()), key=f"profile_city_{kind}")
    with hc2:
        profile_locs = sorted(filtered.loc[filtered["city"] == profile_city, "route"].unique())
        profile_loc = st.selectbox(noun, profile_locs, key=f"profile_loc_{kind}")

    loc_df = filtered[(filtered["city"] == profile_city) & (filtered["route"] == profile_loc)]
    hourly = loc_df.groupby("hour")["congestion_pct"].mean().reindex(range(24))

    fig4 = go.Figure(
        go.Scatter(
            x=hourly.index, y=hourly.values,
            mode="lines+markers",
            line=dict(color="#257de0", width=2),
            marker=dict(size=6),
            connectgaps=False,
        )
    )
    fig4.update_layout(
        template="simple_white",
        xaxis_title="Hour of day",
        yaxis_title="Avg congestion (%)",
        margin=dict(t=10, r=10),
        xaxis=dict(dtick=1),
    )
    st.plotly_chart(
        fig4, width="stretch",
        alt=f"Average congestion by hour of day for {profile_loc} in {profile_city}",
        key=f"chart_profile_{kind}",
    )

    hourly_known = hourly.dropna()
    if hourly_known.empty:
        st.info(f"Not enough data yet for this {noun.lower()} to show an hourly pattern.")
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
        filtered.sort_values("timestamp", ascending=False).drop(columns=["date", "hour", "weekday", "kind"]),
        width="stretch",
        height=300,
        alt=f"Filtered {noun_plural} readings, most recent first",
        key=f"raw_{kind}",
    )
    st.download_button(
        f"Download filtered {noun_plural} as CSV",
        filtered.to_csv(index=False),
        file_name=f"{kind}_data_export.csv",
        icon=":material/download:",
        key=f"dl_filtered_{kind}",
    )


def render_manage_routes(cities_config):
    st.subheader("Manage routes", icon=":material/edit_road:")
    st.caption(
        "Add or remove the road segments the collector checks (origin → destination, via Google). "
        "Save here, then push to GitHub so the cloud collector picks up the change too."
    )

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
            if st.button("Add this route", icon=":material/add:", type="primary", key="add_route_btn"):
                origin_pick = candidates["origin_results"][origin_options.index(origin_choice)]
                dest_pick = candidates["dest_results"][dest_options.index(dest_choice)]
                origin_pt = [origin_pick["lat"], origin_pick["lng"]]
                dest_pt = [dest_pick["lat"], dest_pick["lng"]]
                cities_config.setdefault(candidates["city"], {"routes": [], "junctions": []})
                cities_config[candidates["city"]]["routes"].append([candidates["route"], origin_pt, dest_pt])
                traffic_api.save_cities(cities_config)
                st.session_state.pop("route_candidates", None)
                st.cache_data.clear()
                if fetch_and_insert_route(candidates["city"], candidates["route"], origin_pt, dest_pt):
                    st.success(f"Added '{candidates['route']}' in {candidates['city']} — first reading collected.")
                else:
                    st.success(f"Added '{candidates['route']}' in {candidates['city']}.")
                    st.warning("Couldn't fetch an immediate reading — it'll be collected on the next scheduled run instead.")
                st.rerun()

        st.caption(
            "Can't find a place? Open it on [Google Maps](https://maps.google.com), right-click the exact spot, "
            "click the lat/lon shown at the top of the menu to copy it, then paste the numbers into the table below."
        )

    with st.expander("Remove a route", icon=":material/delete:"):
        all_routes = [
            (city, label) for city, cfg in cities_config.items() for label, _, _ in cfg.get("routes", [])
        ]
        if not all_routes:
            st.caption("No routes to remove.")
        else:
            route_options = [f"{city} — {label}" for city, label in all_routes]
            route_to_remove = st.selectbox("Route to remove", route_options, key="remove_route_choice")
            if st.button("Remove this route", icon=":material/delete:", key="remove_route_btn"):
                rm_city, rm_label = all_routes[route_options.index(route_to_remove)]
                cities_config[rm_city]["routes"] = [
                    r for r in cities_config[rm_city]["routes"] if r[0] != rm_label
                ]
                traffic_api.save_cities(cities_config)
                st.cache_data.clear()
                st.success(f"Removed '{rm_label}' from {rm_city}. Past readings are kept — only future collection stops.")
                st.rerun()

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
        existing = {(city, label) for city, cfg in cities_config.items() for label, _, _ in cfg.get("routes", [])}
        new_cities = {city: {"routes": [], "junctions": cfg.get("junctions", [])} for city, cfg in cities_config.items()}
        newly_added = []
        for _, row in edited_routes.iterrows():
            if not row["city"] or not row["route"]:
                continue
            origin_pt = [row["origin_lat"], row["origin_lon"]]
            dest_pt = [row["dest_lat"], row["dest_lon"]]
            new_cities.setdefault(row["city"], {"routes": [], "junctions": []})
            new_cities[row["city"]]["routes"].append([row["route"], origin_pt, dest_pt])
            if (row["city"], row["route"]) not in existing:
                newly_added.append((row["city"], row["route"], origin_pt, dest_pt))
        traffic_api.save_cities(new_cities)
        st.cache_data.clear()
        for city, label, origin_pt, dest_pt in newly_added:
            fetch_and_insert_route(city, label, origin_pt, dest_pt)
        st.success(f"Saved routes to routes_config.json ({len(newly_added)} new reading(s) collected).")
        st.rerun()


def render_manage_junctions(cities_config):
    st.subheader("Manage junctions", icon=":material/edit_road:")
    st.caption(
        "Add or remove junctions. Each is measured as a short Google-traffic segment "
        "straddling the point (Google has no single-point congestion measure). "
        "Save here, then push to GitHub so the cloud collector picks up the change too."
    )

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
            if st.button("Add this junction", icon=":material/add:", type="primary", key="add_junction_btn"):
                jn_pick = jn_candidates["results"][jn_options.index(jn_choice)]
                try:
                    api_key = traffic_api.get_api_key()
                    jn_pt_a, jn_pt_b, direction, r, is_sane = traffic_api.calibrate_junction_points(
                        [jn_pick["lat"], jn_pick["lng"]], api_key
                    )
                except (requests.RequestException, RuntimeError, SystemExit) as e:
                    st.error(f"Couldn't measure this junction: {e}")
                else:
                    cities_config.setdefault(jn_candidates["city"], {"routes": [], "junctions": []})
                    cities_config[jn_candidates["city"]].setdefault("junctions", [])
                    cities_config[jn_candidates["city"]]["junctions"].append([jn_candidates["label"], jn_pt_a, jn_pt_b])
                    traffic_api.save_cities(cities_config)
                    st.session_state.pop("junction_candidates", None)
                    st.cache_data.clear()
                    _insert_reading(jn_candidates["city"], jn_candidates["label"], "junction", r)
                    st.success(
                        f"Added '{jn_candidates['label']}' in {jn_candidates['city']} "
                        f"(measured along {direction}) — first reading collected."
                    )
                    if not is_sane:
                        st.warning(
                            "Every direction detoured around this junction instead of a short direct path — "
                            "the reading may not be representative. Worth checking manually on a map."
                        )
                    st.rerun()

        st.caption(
            "Can't find a place? Open it on [Google Maps](https://maps.google.com), right-click the exact spot, "
            "click the lat/lon shown at the top of the menu to copy it, then paste the numbers into the table below."
        )

    with st.expander("Remove a junction", icon=":material/delete:"):
        all_junctions = [
            (city, label) for city, cfg in cities_config.items() for label, _, _ in cfg.get("junctions", [])
        ]
        if not all_junctions:
            st.caption("No junctions to remove.")
        else:
            junction_options = [f"{city} — {label}" for city, label in all_junctions]
            junction_to_remove = st.selectbox("Junction to remove", junction_options, key="remove_junction_choice")
            if st.button("Remove this junction", icon=":material/delete:", key="remove_junction_btn"):
                rm_city, rm_label = all_junctions[junction_options.index(junction_to_remove)]
                cities_config[rm_city]["junctions"] = [
                    j for j in cities_config[rm_city]["junctions"] if j[0] != rm_label
                ]
                traffic_api.save_cities(cities_config)
                st.cache_data.clear()
                st.success(f"Removed '{rm_label}' from {rm_city}. Past readings are kept — only future collection stops.")
                st.rerun()

    st.caption("Or edit coordinates directly (add/remove rows with the table's own controls):")

    junction_records = [
        {
            "city": city,
            "junction": label,
            "pt_a_lat": pt_a[0],
            "pt_a_lon": pt_a[1],
            "pt_b_lat": pt_b[0],
            "pt_b_lon": pt_b[1],
        }
        for city, cfg in cities_config.items()
        for label, pt_a, pt_b in cfg.get("junctions", [])
    ]
    junctions_df = pd.DataFrame(
        junction_records,
        columns=["city", "junction", "pt_a_lat", "pt_a_lon", "pt_b_lat", "pt_b_lon"],
    )

    edited_junctions = st.data_editor(
        junctions_df,
        key="junctions_editor",
        num_rows="dynamic",
        hide_index=True,
        column_config={
            "city": st.column_config.TextColumn("City"),
            "junction": st.column_config.TextColumn("Junction"),
            "pt_a_lat": st.column_config.NumberColumn("Point A lat", format="%.4f"),
            "pt_a_lon": st.column_config.NumberColumn("Point A lon", format="%.4f"),
            "pt_b_lat": st.column_config.NumberColumn("Point B lat", format="%.4f"),
            "pt_b_lon": st.column_config.NumberColumn("Point B lon", format="%.4f"),
        },
        alt="Editable table of monitored junctions and the two points straddling each one",
    )

    if st.button("Save junctions", icon=":material/save:", type="primary", key="save_junctions"):
        existing = {(city, label) for city, cfg in cities_config.items() for label, _, _ in cfg.get("junctions", [])}
        new_cities = {city: {"routes": cfg.get("routes", []), "junctions": []} for city, cfg in cities_config.items()}
        newly_added = []
        for _, row in edited_junctions.iterrows():
            if not row["city"] or not row["junction"]:
                continue
            pt_a = [row["pt_a_lat"], row["pt_a_lon"]]
            pt_b = [row["pt_b_lat"], row["pt_b_lon"]]
            new_cities.setdefault(row["city"], {"routes": [], "junctions": []})
            new_cities[row["city"]]["junctions"].append([row["junction"], pt_a, pt_b])
            if (row["city"], row["junction"]) not in existing:
                newly_added.append((row["city"], row["junction"], pt_a, pt_b))
        traffic_api.save_cities(new_cities)
        st.cache_data.clear()
        for city, label, pt_a, pt_b in newly_added:
            fetch_and_insert_junction(city, label, pt_a, pt_b)
        st.success(f"Saved junctions to routes_config.json ({len(newly_added)} new reading(s) collected).")
        st.rerun()


df = load_data()

st.title("Traffic congestion dashboard — Surat vs Rajkot", icon=":material/traffic:")

if df.empty:
    st.warning(
        "No data yet. Run `python traffic_congestion.py snapshot` at least once, "
        "or set up the scheduled collector, then reload this page."
    )
else:
    df["congestion_pct"] = df["congestion_ratio"] * 100
    df["date"] = df["timestamp"].dt.date
    df["hour"] = df["timestamp"].dt.hour
    df["weekday"] = df["timestamp"].dt.day_name()
    city_colors = traffic_api.assign_colors(df["city"].unique())
    days_collected = (df["date"].max() - df["date"].min()).days + 1

    # --- Shared summary, independent of the Routes/Junctions split ---
    s1, s2 = st.columns(2)
    s1.metric("Days of data collected", f"{days_collected} / 100", border=True)
    s2.metric("Total readings", f"{len(df):,}", border=True)
    st.download_button(
        "Download complete dataset as CSV",
        df.to_csv(index=False),
        file_name="traffic_data_complete.csv",
        icon=":material/download:",
        help="Every reading ever collected (routes and junctions, unfiltered) — nothing is ever deleted from the database.",
    )

    routes_df_all = df[df["kind"] == "route"]
    junctions_df_all = df[df["kind"] == "junction"]

    cities_config = traffic_api.load_cities()
    for _cfg in cities_config.values():
        _cfg.setdefault("routes", [])
        _cfg.setdefault("junctions", [])

    tab_routes, tab_junctions = st.tabs([":material/edit_road: Routes", ":material/signpost: Junctions"])

    with tab_routes:
        render_location_section(routes_df_all, city_colors, kind="route", noun="Route")
        render_manage_routes(cities_config)

    with tab_junctions:
        render_location_section(junctions_df_all, city_colors, kind="junction", noun="Junction")
        render_manage_junctions(cities_config)
