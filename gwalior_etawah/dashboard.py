"""
Dashboard for the Gwalior-Etawah Highway project — kept separate from the
Surat/Rajkot congestion tracker (own config.json, own traffic_data.db, own
Streamlit app). Only reuses traffic_api.py's Google Maps helper as a shared
utility; no data is shared with the other dashboard.

Run with (from the repo root):
    python -m streamlit run gwalior_etawah/dashboard.py --server.port 8502
"""

import os
import subprocess
import sys
from datetime import datetime, timezone

import pandas as pd
import plotly.express as px
import streamlit as st

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
sys.path.insert(0, REPO_ROOT)
import traffic_api  # noqa: E402
from collect import CONFIG_FILE, DB_FILE, get_connection, load_config, save_config  # noqa: E402

st.set_page_config(page_title="Gwalior-Etawah Highway", page_icon=":material/route:", layout="wide")

STATUS_BADGE_COLOR = {"Light": "green", "Moderate": "yellow", "Heavy": "orange", "Severe": "red"}


def pull_latest_data():
    try:
        subprocess.run(
            ["git", "pull", "--ff-only", "--quiet"],
            cwd=REPO_ROOT, timeout=15, capture_output=True, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def congestion_status(pct):
    if pct < 20:
        return "🟢", "Light"
    elif pct < 40:
        return "🟡", "Moderate"
    elif pct < 60:
        return "🟠", "Heavy"
    return "🔴", "Severe"


@st.cache_data(ttl=60)
def load_data():
    pull_latest_data()
    conn = get_connection()
    df = pd.read_sql_query("SELECT * FROM readings ORDER BY timestamp", conn, parse_dates=["timestamp"])
    conn.close()
    if not df.empty:
        df["timestamp"] = df["timestamp"].dt.tz_convert("Asia/Kolkata")
    return df


def fetch_and_insert_route(label, origin, dest):
    try:
        api_key = traffic_api.get_api_key()
        r = traffic_api.fetch_route_traffic(origin, dest, api_key)
    except Exception as e:
        st.warning(f"Added, but couldn't fetch a first reading yet: {e}")
        return
    conn = get_connection()
    conn.execute(
        """
        INSERT INTO readings (timestamp, route, distance_m, duration_s, duration_in_traffic_s, congestion_ratio)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            datetime.now(timezone.utc).isoformat(), label,
            r["distance_m"], r["duration_s"], r["duration_in_traffic_s"], r["congestion_ratio"],
        ),
    )
    conn.commit()
    conn.close()


st.title("Gwalior-Etawah Highway")
st.caption(
    "Separate from the Surat/Rajkot dashboard — its own config and database, "
    f"`{os.path.relpath(DB_FILE, REPO_ROOT)}`."
)

df = load_data()

if st.button("🔄 Refresh", help="Pull the latest data and refresh charts"):
    st.cache_data.clear()
    st.rerun()

if df.empty:
    st.info("No readings yet. Either wait for the scheduled collector to run, or click **Add this route** below.")
else:
    routes = sorted(df["route"].unique())
    selected_routes = st.multiselect("Routes", routes, default=routes)
    view = df[df["route"].isin(selected_routes)] if selected_routes else df

    st.subheader("Latest reading")
    cols = st.columns(len(selected_routes) or 1)
    for col, route in zip(cols, selected_routes or routes):
        latest = df[df["route"] == route].sort_values("timestamp").iloc[-1]
        pct = latest["congestion_ratio"] * 100 if pd.notna(latest["congestion_ratio"]) else None
        with col:
            st.markdown(f"**{route}**")
            if pct is None:
                st.metric("Congestion", "n/a")
            else:
                emoji, status = congestion_status(pct)
                st.metric(f"Congestion {emoji} {status}", f"{pct:+.1f}%")
            st.caption(
                f"{latest['distance_m'] / 1000:.1f} km · "
                f"{latest['duration_in_traffic_s'] / 60:.0f} min now vs "
                f"{latest['duration_s'] / 60:.0f} min typical · "
                f"as of {latest['timestamp'].strftime('%d %b %H:%M IST')}"
            )

    st.subheader("Congestion trend")
    plot_df = view.dropna(subset=["congestion_ratio"]).copy()
    plot_df["Congestion %"] = plot_df["congestion_ratio"] * 100
    if plot_df.empty:
        st.info("No readings with a valid congestion % yet.")
    else:
        fig = px.line(plot_df, x="timestamp", y="Congestion %", color="route", markers=True)
        fig.update_layout(legend_title_text="Route", xaxis_title="Time (IST)", yaxis_title="Congestion (%)")
        st.plotly_chart(fig, use_container_width=True)

    st.subheader("Raw data")
    st.dataframe(view.sort_values("timestamp", ascending=False), use_container_width=True, hide_index=True)
    st.download_button(
        "Download CSV",
        view.to_csv(index=False).encode("utf-8"),
        file_name="gwalior_etawah_readings.csv",
        mime="text/csv",
    )

st.divider()
with st.expander("Manage routes"):
    cfg = load_config()
    st.write("Current routes:")
    for label, origin, dest in cfg.get("routes", []):
        st.write(f"- **{label}**: {origin} → {dest}")

    st.markdown("**Add a route by place name**")
    c1, c2 = st.columns(2)
    origin_query = c1.text_input("Origin place", key="ge_origin_query")
    dest_query = c2.text_input("Destination place", key="ge_dest_query")
    if st.button("Search") and origin_query and dest_query:
        try:
            api_key = traffic_api.get_api_key()
            origin_hits = traffic_api.search_places(origin_query, api_key, max_results=3)
            dest_hits = traffic_api.search_places(dest_query, api_key, max_results=3)
        except Exception as e:
            st.error(f"Search failed: {e}")
        else:
            st.session_state["ge_origin_hits"] = origin_hits
            st.session_state["ge_dest_hits"] = dest_hits

    if st.session_state.get("ge_origin_hits") and st.session_state.get("ge_dest_hits"):
        origin_hits = st.session_state["ge_origin_hits"]
        dest_hits = st.session_state["ge_dest_hits"]
        origin_choice = st.selectbox("Origin result", [h["address"] or h["name"] for h in origin_hits], key="ge_origin_choice")
        dest_choice = st.selectbox("Destination result", [h["address"] or h["name"] for h in dest_hits], key="ge_dest_choice")
        new_label = st.text_input("Route label", value=f"{origin_query} -> {dest_query}", key="ge_new_label")
        if st.button("Add this route", type="primary"):
            o = origin_hits[[h["address"] or h["name"] for h in origin_hits].index(origin_choice)]
            d = dest_hits[[h["address"] or h["name"] for h in dest_hits].index(dest_choice)]
            origin_pt = [o["lat"], o["lng"]]
            dest_pt = [d["lat"], d["lng"]]
            existing_labels = {r[0] for r in cfg.get("routes", [])}
            if new_label in existing_labels:
                st.error("A route with that label already exists.")
            else:
                cfg.setdefault("routes", []).append([new_label, origin_pt, dest_pt])
                save_config(cfg)
                fetch_and_insert_route(new_label, origin_pt, dest_pt)
                st.session_state.pop("ge_origin_hits", None)
                st.session_state.pop("ge_dest_hits", None)
                st.cache_data.clear()
                st.success(f"Added '{new_label}'.")
                st.rerun()

    st.markdown("**Remove a route**")
    labels = [r[0] for r in cfg.get("routes", [])]
    if labels:
        rm_label = st.selectbox("Route to remove", labels, key="ge_rm_label")
        if st.button("Remove this route"):
            cfg["routes"] = [r for r in cfg["routes"] if r[0] != rm_label]
            save_config(cfg)
            st.cache_data.clear()
            st.success(f"Removed '{rm_label}' (past readings are kept).")
            st.rerun()
    else:
        st.caption("No routes configured yet.")
