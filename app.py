"""Streamlit entry point for the Gridlines explorer."""

from datetime import timedelta

import pandas as pd
import streamlit as st

from grid_data import ENERGY_FIELDS, FREQUENCY_FIELDS, GENERATION_FIELDS, report_dates
from grid_repository import DataUnavailable, load_catalog, load_daily, refresh_data
from grid_state import initial_state, query_values
from grid_views import ViewContext, daily_explorer, grid_conditions, note_filter_edit, overview, power_plants


PRESET_DAYS = {"7 days": 7, "30 days": 30, "90 days": 90, "1 year": 365}
DEFAULT_PRESET = "30 days"


def initialize_filters(earliest, latest, hourly_dates):
    parameters = {key: st.query_params.get_all(key) if key == "plant" else st.query_params[key] for key in st.query_params}
    # A widget rerun can arrive before the browser has received the latest URL.
    widget_edit = st.session_state.pop("_filter_edited", False)
    external_change = bool(parameters) and not widget_edit and parameters != st.session_state.get("_last_query")
    default_window = False
    if "window" not in st.session_state or external_change:
        values, notices = initial_state(parameters, earliest, latest)
        available = [day for day in hourly_dates if values["window"][0] <= day <= values["window"][1]]
        if "day" not in parameters and available:
            values["day"] = available[-1]
        for key, value in values.items():
            st.session_state[key] = value
        if parameters.get("plant"):
            st.session_state["_plants_initialized"] = True
        st.session_state["_filter_notices"] = notices
        default_window = not any(key in parameters for key in ("start", "end", "day", "compare_day"))
        if default_window:
            st.session_state["preset"] = DEFAULT_PRESET
        elif values["window"] == (earliest, latest):
            st.session_state["preset"] = "All history"
        else:
            st.session_state["preset"] = "Custom"
        st.session_state["_last_query"] = parameters
    if len(st.session_state["window"]) == 2:
        start, end = st.session_state["window"]
        st.session_state["window"] = (max(earliest, min(start, latest)), max(earliest, min(end, latest)))
    return default_window


def apply_preset(history_bounds, recent_bounds):
    preset = st.session_state["preset"]
    if preset == "All history":
        st.session_state["window"] = history_bounds
    elif preset in PRESET_DAYS:
        first_report, last_report = recent_bounds
        start = max(first_report, last_report - timedelta(days=PRESET_DAYS[preset] - 1))
        st.session_state["window"] = (start, last_report)


def custom_interval():
    note_filter_edit()
    st.session_state["preset"] = "Custom"


def choose_preset(history_bounds, recent_bounds):
    note_filter_edit()
    apply_preset(history_bounds, recent_bounds)


def all_history_bounds(earliest, latest, daily, view="", metric="Generation"):
    if view == "conditions":
        fields = FREQUENCY_FIELDS
    elif view == "" and metric == "Energy":
        fields = ENERGY_FIELDS
    else:
        return earliest, latest

    available = report_dates(daily, fields)
    return (available.min(), available.max()) if not available.empty else (earliest, latest)


def recent_report_bounds(daily, hourly_dates, history_bounds, view, metric):
    if view in ("daily", "plants") and hourly_dates:
        return hourly_dates[0], hourly_dates[-1]
    if view == "" and metric != "Energy":
        available = report_dates(daily, GENERATION_FIELDS)
        if not available.empty:
            return available.min(), available.max()
    return history_bounds


def date_filters(earliest, latest, hourly_dates, history_bounds, recent_bounds):
    presets, dates = st.columns([3, 2], vertical_alignment="center")
    with presets:
        st.segmented_control(
            "Date range", [*PRESET_DAYS, "All history", "Custom"], key="preset",
            required=True, wrap=True, on_change=choose_preset, args=(history_bounds, recent_bounds),
            persist_state="session",
        )
    with dates:
        window = st.date_input(
            "Dates shown", min_value=earliest, max_value=latest, key="window",
            on_change=custom_interval, format="DD/MM/YYYY", persist_state="session",
        )
    if not isinstance(window, tuple) or len(window) != 2:
        st.info("Select an end date to complete the date range.")
        st.stop()
    start, end = window
    if start > end:
        st.error("Choose an end date on or after the start date.")
        st.stop()
    if not start <= st.session_state["day"] <= end:
        available = [day for day in hourly_dates if start <= day <= end]
        st.session_state["day"] = available[-1] if available else end
    comparison = st.session_state.get("compare_day")
    if comparison is not None and not start <= comparison <= end:
        st.session_state["compare_day"] = None
    return start, end


def refresh_reports():
    note_filter_edit()
    refresh_data()


def dashboard_header(title, show_tagline=False):
    with st.container(gap="xxsmall"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.title(title, width="content")
            st.button(
                "Refresh reports", key="refresh_reports", icon=":material/refresh:",
                help="Check for the latest reports.", on_click=refresh_reports,
            )
        if show_tagline:
            st.caption("A view of the Nigerian grid's performance through lines (read time).")


def report_details(earliest, latest, daily, hourly_dates, daily_fetched, catalog_fetched):
    with st.expander("Report details"):
        summaries = daily.loc[daily["report_count"].gt(0), "date"]
        st.caption(f"Daily summaries · {summaries.max().strftime('%d %b %Y') if not summaries.empty else 'Unavailable'}")
        st.caption(f"Hourly profiles · {hourly_dates[-1].strftime('%d %b %Y') if hourly_dates else 'Unavailable'}")
        st.caption(f"Available history · {earliest.strftime('%d %b %Y')} – {latest.strftime('%d %b %Y')}")
        st.caption(f"Daily reports fetched · {pd.Timestamp(daily_fetched).strftime('%d %b, %H:%M WAT')}")
        st.caption(f"Hourly index fetched · {pd.Timestamp(catalog_fetched).strftime('%d %b, %H:%M WAT')}")
        st.caption("Reporting times use West Africa Time (Africa/Lagos).")
        st.caption("The address bar contains a shareable link to your current view and filters.")


def sync_url():
    values = query_values(st.session_state)
    current = {key: st.query_params.get_all(key) if key == "plant" else st.query_params[key] for key in st.query_params}
    if current != values:
        st.query_params.from_dict(values)
    st.session_state["_last_query"] = values


def run_app():
    st.set_page_config(page_title="GRIDLINES · Nigerian grid explorer", page_icon="⚡", layout="wide", initial_sidebar_state="collapsed")
    st.html("""
        <style>
        .stMainBlockContainer { max-width: 1540px; padding-bottom: 3rem; }
        h1 { letter-spacing: -0.045em; font-weight: 650; }
        h3 { letter-spacing: -0.025em; }
        [data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; font-size: clamp(1.3rem, 2.1vw, 2.3rem); }
        [data-testid="stMetricLabel"] { color: #A9BACB; }
        [data-testid="stVerticalBlockBorderWrapper"] { border-radius: 12px; }
        [data-testid="stMultiSelect"] [data-tag],
        [data-testid="stMultiSelect"] [data-tag] button { color: #0D131B; }
        @media (max-width: 700px) {
            .stMainBlockContainer { padding-inline: 1rem; padding-bottom: 1rem; }
            [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
            [data-testid="stColumn"] { min-width: min(100%, 280px); }
        }
        </style>
    """)
    context: ViewContext
    pages = [
        st.Page(lambda: overview(context), title="Overview", icon=":material/monitoring:", default=True),
        st.Page(lambda: daily_explorer(context), title="Daily explorer", icon=":material/schedule:", url_path="daily"),
        st.Page(lambda: power_plants(context), title="Power plants", icon=":material/factory:", url_path="plants"),
        st.Page(lambda: grid_conditions(context), title="Grid conditions", icon=":material/waves:", url_path="conditions"),
    ]
    page = st.navigation(pages, position="top")
    view = page.url_path
    dashboard_header("Gridlines" if view == "" else page.title, show_tagline=view == "")
    try:
        with st.spinner("Loading grid reports…"):
            daily, daily_fetched, invalid_dates = load_daily()
            hourly_dates, catalog_fetched = load_catalog()
        dates = sorted(set(daily["date"]) | set(hourly_dates))
        if not dates:
            st.info("The connected collections have no reports with readable dates yet.")
            return
        earliest, latest = dates[0], dates[-1]
        new_window = initialize_filters(earliest, latest, hourly_dates)
        context = ViewContext(daily, hourly_dates, earliest, latest, daily_page=pages[1])
        metric = st.session_state["overview_metric"]
        history_bounds = all_history_bounds(earliest, latest, daily, view, metric)
        recent_bounds = recent_report_bounds(daily, hourly_dates, history_bounds, view, metric)
        if new_window or st.session_state["preset"] == "All history" or view == "":
            apply_preset(history_bounds, recent_bounds)
        context.start, context.end = date_filters(
            earliest, latest, hourly_dates, history_bounds, recent_bounds,
        )
        for notice in st.session_state.pop("_filter_notices", []):
            st.info(notice)
        if invalid_dates:
            st.warning(f"{invalid_dates:,} daily records have unreadable dates. Coverage reflects the readable reports.")
        page.run()
        report_details(earliest, latest, daily, hourly_dates, daily_fetched, catalog_fetched)
        sync_url()
    except DataUnavailable as error:
        st.error(str(error))


if __name__ == "__main__":
    run_app()
