"""The four interactive views of the Gridlines dashboard."""

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from grid_charts import AMBER, BLUE, COLORS, CYAN, GREEN, TECH_COLORS, line_trace, render, styled
from grid_data import (
    ENERGY_FIELDS, FREQUENCY_FIELDS, NORMAL_FREQUENCY, comparison_delta,
    daily_axis, date_window, frequency_summary, hour_label, partial_hourly_measurement,
    report_dates, voltage_observation,
)
from grid_repository import load_hourly, load_plant_comparison, load_plant_statistics


@dataclass
class ViewContext:
    daily: pd.DataFrame
    hourly_dates: list[date]
    start: date
    end: date
    daily_page: object = None
    default_hour: int | None = None
    default_plants: list[str] | None = None

    @property
    def reports(self):
        return date_window(self.daily, self.start, self.end)

    @property
    def days(self):
        return (self.end - self.start).days + 1

    @property
    def hourly_days(self):
        return [day for day in self.hourly_dates if self.start <= day <= self.end]


def formatted(value, decimals=0):
    return "—" if value is None or pd.isna(value) else f"{value:,.{decimals}f}"


def metric(column, title, value, unit, note, delta=None, *, decimals=0, help_text=None, border=True):
    with column.container(border=border):
        st.metric(title, f"{formatted(value, decimals)} {unit}" if value is not None else "—", delta=None if delta is None else f"{delta:+.1f}% vs previous period", delta_color="off", help=help_text)
        st.caption(note)


def generation_label(row, field, label):
    if not partial_hourly_measurement(row, field):
        return label
    return {
        "Maximum generation": "Maximum observed generation",
    }.get(label, f"Observed {label.lower()}")


def excluded_reading_details(excluded, key):
    if excluded.empty:
        return
    details = st.expander("Excluded readings", key=key, on_change="rerun")
    if details.open:
        with details:
            st.caption("These original source readings are excluded from charts and calculations. Hourly profiles leave gaps at those readings.")
            rows = excluded.drop_duplicates(["date", "hour", "plant", "raw_mw"]).sort_values(["date", "hour", "plant"])
            st.table(pd.DataFrame({
                "Day": rows["date"].map(lambda day: day.strftime("%d %b %Y")),
                "Hour (WAT)": rows["hour"].map(hour_label),
                "Reading": rows.apply(lambda row: "Grid total" if row["aggregate"] else row["plant"], axis=1),
                "Original MW": rows["raw_mw"].map(lambda value: formatted(value, 2)),
                "Reason": rows["quality_reason"],
            }), alt="Original generation readings excluded from calculations, with their reporting date, hour, and reason.")


def use_daily_interval(start, end):
    note_filter_edit()
    st.session_state["window"] = (start, end)
    st.session_state["preset"] = "Custom"
    st.session_state["day"] = end
    st.session_state["compare_day"] = None


def note_filter_edit():
    st.session_state["_filter_edited"] = True


def daily_coverage_notice(available, label, key):
    if available.empty:
        st.info(f"{label} are unavailable.")
        return
    latest = available.max()
    start = max(available.min(), latest - timedelta(days=29))
    st.info(f"No {label.lower()} in these dates.")
    st.button(f"View latest {label.lower()}", key=key, on_click=use_daily_interval, args=(start, latest))


def overview(context):
    if st.session_state.get("overview_metric") not in ("Generation", "Energy"):
        st.session_state["overview_metric"] = "Generation"
        st.info("The shared measurement was unavailable. Showing power output.")
    selected_metric = st.segmented_control(
        "What to show", ["Generation", "Energy"], key="overview_metric", required=True,
        format_func=lambda value: "Power output" if value == "Generation" else "Energy totals",
        on_change=note_filter_edit, persist_state="session",
    )
    frame = daily_axis(context.daily, context.start, context.end)
    hourly = None
    if selected_metric == "Generation" and st.session_state.get("generation_average"):
        hourly, _ = load_hourly(context.start, context.end, aggregates_only=True)
    overview_trend(context, frame, selected_metric, hourly.grid if hourly is not None else None)
    hourly_report_action(context)
    if selected_metric == "Generation":
        with st.container(horizontal=True, gap="medium"):
            st.checkbox("Show lowest reported output", key="generation_details", on_change=note_filter_edit, persist_state="session")
            st.checkbox("Show daily average output", key="generation_average", on_change=note_filter_edit, persist_state="session")
    overview_details(context, frame, hourly)


def overview_trend(context, frame, selected_metric, hourly_grid):
    energy = selected_metric == "Energy"
    if energy:
        title, report_label, latest_key = "Daily energy", "Daily energy reports", "latest_energy_interval"
        series = [("energy_generated", "Generated", CYAN), ("energy_sent", "Sent out", AMBER)]
        coverage_fields = ENERGY_FIELDS
        unit, unit_note = "MWh", "MWh measures energy over time."
    else:
        title, report_label, latest_key = "Daily peak generation", "Peak generation reports", "latest_peak_interval"
        series = [("peak", "Peak generation", CYAN)]
        coverage_fields = ("peak",)
        unit, unit_note = "MW", "MW measures power at a given moment."
        if st.session_state.get("generation_details"):
            series.append(("trough", "Lowest reported output", AMBER))

    st.subheader(title)
    available = report_dates(context.daily, coverage_fields)
    covered = report_dates(frame, coverage_fields)
    summary = []
    if not energy and not covered.empty:
        peak = frame.loc[frame["peak"].idxmax()]
        if partial_hourly_measurement(peak, "peak"):
            summary.append(f"The highest observed output was **{formatted(peak['peak'])} MW** on **{peak['date']:%d %b %Y}**.")
        else:
            summary.append(f"Peak generation was highest on **{peak['date']:%d %b %Y}**, at **{formatted(peak['peak'])} MW**.")

    coverage_label = f"Reports available for **{len(covered):,} of {context.days:,} days**"
    if not available.empty:
        coverage_label += f" · Latest report **{available.max():%d %b %Y}**"
    summary.append(coverage_label)
    st.markdown("  \n".join(summary))
    gaps = any(frame[field].isna().any() for field, _, _ in series)
    figure = go.Figure()
    for field, label, color in series:
        if frame[field].notna().any():
            frame[f"{field}_source"] = frame["provenance"].map(
                lambda value: value.get(field, "Unavailable") if isinstance(value, dict) else "Unavailable"
            )
            figure.add_trace(line_trace(frame, "date", field, label, color, source=f"{field}_source", markers=True, unit=unit))
    if hourly_grid is not None:
        hourly_summary = hourly_grid.groupby("date")["mw"].agg(average_mw="mean", reported_hours="count")
        averages = frame[["date"]].join(hourly_summary, on="date")
        if averages["average_mw"].notna().any():
            coverage = averages["reported_hours"].fillna(0).astype(int).map(
                lambda count: f"{count} of 24 hours reported" if count <= 24 else f"{count} hourly readings used"
            )
            trace = line_trace(averages, "date", "average_mw", "Daily average output", GREEN, dashed=True, markers=True)
            trace.update(
                customdata=coverage.to_numpy(),
                hovertemplate="%{x|%d %b %Y}<br>%{y:,.2f} MW<br>%{customdata}<extra>%{fullData.name}</extra>",
            )
            figure.add_trace(trace)
            gaps = gaps or averages["average_mw"].isna().any()
        else:
            st.caption("No hourly readings for a daily average in these dates.")
    caption = unit_note
    if gaps:
        caption += " Gaps in the line mean “No report” for that reading."
    st.caption(caption)
    if covered.empty:
        daily_coverage_notice(available, report_label, latest_key)
    if not figure.data:
        return
    figure = styled(figure, "MWh per day" if energy else "MW", 385)
    if context.days > 1:
        half_day = pd.Timedelta(hours=12)
        figure.update_xaxes(range=[pd.Timestamp(context.start) - half_day, pd.Timestamp(context.end) + half_day])
    if len(figure.data) == 1:
        figure.update_layout(showlegend=False)
    event = render(figure, "overview_trend", selectable=True, alt=f"{title} for the selected dates. Gaps mean no report for that reading.")
    if event.selection.points:
        selected = pd.Timestamp(event.selection.points[-1]["x"]).date()
        if context.start <= selected <= context.end:
            st.session_state["day"] = selected


def hourly_report_action(context):
    available = context.hourly_days
    if not available:
        st.caption("No hourly reports in these dates.")
        return
    selected = st.session_state["day"]
    hourly_day = selected if selected in available else available[-1]
    if hourly_day != selected:
        st.caption(f"No hourly report for {selected:%d %b %Y}.")
    if st.button(f"See hourly generation for {hourly_day:%d %b %Y}", key="open_daily", icon=":material/arrow_forward:"):
        choose_day(hourly_day)
        st.switch_page(context.daily_page)


def overview_details(context, frame, hourly):
    st.subheader("More about these dates")
    if hourly is None:
        hourly, _ = load_hourly(context.start, context.end, aggregates_only=True)
    reports = context.reports
    cards = st.grid(4, min_column_width=220, border=True, key="overview_metrics")
    columns = [cards.cell() for _ in range(4)]
    energy_totals = reports[list(ENERGY_FIELDS)].sum(min_count=1)
    largest_energy = energy_totals.abs().max()
    if largest_energy >= 1_000_000:
        divisor, energy_unit, decimals = 1_000_000, "TWh", 2
    elif largest_energy >= 1_000:
        divisor, energy_unit, decimals = 1_000, "GWh", 2
    else:
        divisor, energy_unit, decimals = 1, "MWh", 0
    for column, field, label in zip(columns[:2], ("energy_generated", "energy_sent"), ("Energy generated", "Energy sent out")):
        values = reports[field].dropna()
        total = energy_totals[field]
        value = None if pd.isna(total) else total / divisor
        details = None if value is None else f"Reported total: {total:,.2f} MWh."
        if details is not None and divisor != 1:
            details += f" 1 {energy_unit} = {divisor:,} MWh."
        metric(column, label, value, energy_unit, f"{len(values):,} / {context.days:,} reporting days", comparison_delta(context.daily, field, context.start, context.end), decimals=decimals, help_text=details, border=False)
    peaks = reports["peak"].dropna()
    peak_label = "Maximum generation"
    if not peaks.empty:
        peak_row = reports.loc[reports["peak"].idxmax()]
        peak_label = generation_label(peak_row, "peak", peak_label)
    metric(columns[2], peak_label, None if peaks.empty else peaks.max(), "MW", f"{len(peaks):,} / {context.days:,} reporting days", comparison_delta(context.daily, "peak", context.start, context.end, "max"), border=False)
    readings = hourly.grid["mw"].dropna()
    mean = None if readings.empty else readings.mean()
    metric(columns[3], "Average hourly generation", mean, "MW", f"{len(readings):,} / {context.days * 24:,} hours with readings", border=False)

    left, right = st.columns([3, 2])
    with left.container(border=True):
        st.subheader("Generation by day and hour")
        if hourly.grid.empty:
            st.info("Hourly generation observations are unavailable for this interval.")
        else:
            matrix = hourly.grid.pivot(index="date", columns="hour", values="mw").reindex(index=pd.date_range(context.start, context.end).date)
            heatmap = go.Figure(go.Heatmap(x=[hour_label(hour) for hour in matrix.columns], y=matrix.index, z=matrix.to_numpy(), colorscale=[[0, "#182B3A"], [0.5, "#237A8C"], [1, CYAN]], colorbar=dict(title="MW", thickness=10), hovertemplate="%{y} · %{x}<br>%{z:,.1f} MW<extra></extra>", hoverongaps=False))
            heatmap.update_yaxes(type="date", autorange="reversed")
            render(styled(heatmap, height=330, hovermode="closest"), "overview_heatmap", alt="Heatmap of reported grid generation by reporting day and hour. Blank cells indicate missing observations.")
    with right.container(border=True):
        st.subheader("Other grid readings")
        consecutive = frame["peak"].diff()
        if consecutive.notna().any():
            position = consecutive.abs().idxmax()
            st.metric("Largest day-to-day change in peak generation", f"{consecutive.loc[position]:+,.0f} MW")
            st.caption(frame.loc[position, "date"].strftime("%d %b %Y"))
        excursions, days, observations = frequency_summary(reports)
        st.metric("Days with readings outside the reference range", f"{excursions:,} of {days:,}" if days else "—")
        st.caption(f"{observations:,} frequency readings · reference range 49.75–50.25 Hz")
        difference = reports["energy_generated"] - reports["energy_sent"]
        if difference.notna().any():
            st.caption(f"Difference between generated and sent-out energy · {difference.sum():,.0f} MWh across {difference.notna().sum():,} paired reporting days.")
    excluded_reading_details(hourly.excluded, "overview_exclusions")


def choose_day(value):
    note_filter_edit()
    st.session_state["day"] = value


def choose_report_day():
    choose_day(st.session_state["report_day"])


def daily_explorer(context):
    available = context.hourly_days
    current = st.session_state["day"]
    previous = [day for day in available if day < current]
    following = [day for day in available if day > current]
    controls = st.columns([2, 1, 1, 2], vertical_alignment="bottom")
    with controls[0]:
        if available:
            st.session_state["report_day"] = current if current in available else None
            st.selectbox(
                "Day with an hourly report", available[::-1], index=None, key="report_day",
                format_func=lambda day: day.strftime("%d %b %Y"), placeholder="Choose a day",
                on_change=choose_report_day, required=True,
            )
        else:
            st.date_input("Day", min_value=context.start, max_value=context.end, key="day", format="DD/MM/YYYY", on_change=note_filter_edit, persist_state="session")
    with controls[1]:
        st.button("Previous", key="previous_day", icon=":material/arrow_back:", disabled=not previous, on_click=choose_day, args=(previous[-1] if previous else current,), width="stretch")
    with controls[2]:
        st.button("Next", key="next_day", icon=":material/arrow_forward:", disabled=not following, on_click=choose_day, args=(following[0] if following else current,), width="stretch")
    if st.session_state.get("compare_day") not in [None, *available]:
        st.session_state["compare_day"] = None
        st.info("The comparison day has no hourly report in this interval. Choose an available day.")
    with controls[3]:
        st.selectbox("Compare with", [None, *reversed(available)], key="compare_day", format_func=lambda day: "Choose a comparison day" if day is None else day.strftime("%d %b %Y"), disabled=not available, on_change=note_filter_edit, persist_state="session")
    current = st.session_state["day"]
    hourly, _ = load_hourly(current, current)
    grid, plants = hourly.grid, hourly.plants
    if grid.empty and plants.empty:
        message = f"Hourly generation is unavailable for {current:%d %b %Y}."
        if available:
            message += " Choose a day with an hourly report."
        st.info(message)
        daily_report_details(context, current)
        return
    hours = sorted(set(grid["hour"]) | set(plants["hour"]))
    observed = int(grid["mw"].count())
    cards = st.columns(4)
    report = context.daily.loc[context.daily["date"] == current]
    peak = None if report.empty else report.iloc[0]["peak"]
    off_peak = None if report.empty else report.iloc[0]["trough"]
    peak_label, trough_label = "Peak generation", "Lowest reported output"
    note = current.strftime("%d %b %Y")
    if not report.empty:
        peak_label = generation_label(report.iloc[0], "peak", peak_label)
        trough_label = generation_label(report.iloc[0], "trough", trough_label)
    metric(cards[0], "Average hourly generation", None if not observed else grid["mw"].mean(), "MW", f"{observed} of 24 hours with readings")
    metric(cards[1], peak_label, peak, "MW", note)
    metric(cards[2], trough_label, off_peak, "MW", note)
    metric(cards[3], "Plants reporting", plants.loc[plants["mw"].notna(), "plant"].nunique(), "", note)
    st.subheader("Power output by hour")
    st.caption("MW measures power at a given moment. Times are in West Africa Time.")
    figure = go.Figure()
    axis = pd.DataFrame({"hour": range(min(hours), max(hours) + 1)})
    profile = axis.merge(grid[["hour", "mw", "source"]], on="hour", how="left")
    figure.add_trace(line_trace(profile, "hour", "mw", current.strftime("%d %b"), CYAN, source="source", markers=True))
    compare_day = st.session_state.get("compare_day")
    exclusions = [hourly.excluded]
    if compare_day is not None:
        compared, _ = load_hourly(compare_day, compare_day, aggregates_only=True)
        exclusions.append(compared.excluded)
        comparison = axis.merge(compared.grid[["hour", "mw", "source"]], on="hour", how="left")
        figure.add_trace(line_trace(comparison, "hour", "mw", compare_day.strftime("%d %b"), AMBER, source="source", dashed=True, markers=True))
    context.default_hour = 6 if 6 in hours else hours[0]
    if st.session_state.get("selected_hour") not in hours:
        st.session_state["selected_hour"] = context.default_hour
    st.select_slider("Inspect contributions at", options=hours, key="selected_hour", format_func=hour_label, on_change=note_filter_edit, persist_state="session")
    hour = st.session_state["selected_hour"]
    figure.add_vline(x=hour, line_dash="dot", line_color=AMBER, opacity=0.7)
    figure = styled(figure, "MW", 350)
    figure.update_xaxes(tickvals=hours, ticktext=[hour_label(value) for value in hours], title_text="Reporting hour · WAT")
    render(figure, "daily_profile", alt="Selected-day hourly grid generation, with an optional comparison day and a marker at the selected hour.")

    left, right = st.columns([3, 2])
    selected = plants.loc[plants["hour"].eq(hour) & plants["mw"].notna()].sort_values("mw", ascending=False)
    with left.container(border=True):
        st.subheader(f"Plant contributions at {hour_label(hour)}")
        if selected.empty:
            st.info("Station observations are unavailable at this hour.")
        else:
            bar = go.Figure(go.Bar(x=selected["mw"], y=selected["plant"], orientation="h", marker_color=[TECH_COLORS[value] for value in selected["technology"]], customdata=selected[["source"]], hovertemplate="%{y}<br>%{x:,.1f} MW<br>Source: %{customdata[0]}<extra></extra>"))
            bar.update_yaxes(autorange="reversed")
            bar.update_xaxes(title_text="MW")
            render(styled(bar, height=max(360, 24 * len(selected)), hovermode="closest"), "daily_contributions", alt="Power plants ranked by observed MW at the selected reporting hour.")
    with right.container(border=True):
        st.subheader("Observed generation mix")
        if not selected.empty and selected["mw"].sum() > 0 and selected["mw"].ge(0).all():
            mix = selected.groupby("technology")["mw"].sum()
            pie = go.Figure(go.Pie(labels=mix.index, values=mix.values, hole=0.7, marker_colors=[TECH_COLORS[value] for value in mix.index], textinfo="percent", hovertemplate="%{label}<br>%{value:,.1f} MW · %{percent}<extra></extra>"))
            render(styled(pie, height=300, hovermode="closest"), "daily_mix", alt="Technology shares of the sum of observed plant output at the selected hour.")
            st.caption(f"Shares of {selected['mw'].sum():,.1f} MW observed across {len(selected)} plants.")
        else:
            st.caption("Generation shares require a positive observed station total.")
        reported = grid.loc[grid["hour"].eq(hour) & grid["mw"].notna()]
        if not selected.empty and not reported.empty:
            grid_total = reported.iloc[0]["mw"]
            station_total = selected["mw"].sum()
            st.metric("Reported grid total", f"{grid_total:,.1f} MW")
            st.metric("Sum of observed plants", f"{station_total:,.1f} MW")
            st.caption(f"Grid total minus station sum · {grid_total - station_total:+,.1f} MW. Station reporting coverage and source totals can differ.")
        st.caption("Technology labels use explicit source names and the station alias registry. Other station labels appear as Unclassified.")
    if not plants.empty:
        st.subheader("Every plant, hour by hour")
        matrix = plants.pivot(index="plant", columns="hour", values="mw").reindex(columns=hours)
        order = matrix.mean(axis=1).sort_values(ascending=False).index
        matrix = matrix.loc[order]
        heatmap = go.Figure(go.Heatmap(x=[hour_label(value) for value in matrix.columns], y=matrix.index, z=matrix.to_numpy(), colorscale=[[0, "#182532"], [0.4, "#285D71"], [1, CYAN]], colorbar=dict(title="MW", thickness=10), hovertemplate="%{y} · %{x}<br>%{z:,.1f} MW<extra></extra>", hoverongaps=False))
        heatmap.update_yaxes(autorange="reversed")
        render(styled(heatmap, height=max(400, len(matrix) * 22), hovermode="closest"), "daily_plant_heatmap", alt="Plant-by-hour generation heatmap. Blank cells show missing observations and reported zeros retain the lowest color.")
    daily_report_details(context, current)
    excluded_reading_details(pd.concat(exclusions, ignore_index=True), "daily_exclusions")


def daily_report_details(context, day):
    report = context.daily.loc[context.daily["date"] == day]
    if report.empty:
        st.caption("A daily summary report is unavailable for this date.")
        return
    row = report.iloc[0]
    with st.expander("Daily measurements"):
        fields = [
            ("Peak generation", "peak", "MW", "peak_hour"),
            ("Lowest reported output", "trough", "MW", "trough_hour"),
            ("Grid at 06:00", "grid_0600", "MW", None),
            ("Energy generated", "energy_generated", "MWh", None),
            ("Energy sent out", "energy_sent", "MWh", None),
        ]
        st.table(pd.DataFrame([{
            "Measurement": generation_label(row, field, label), "Value": formatted(row[field], 2), "Unit": unit,
            "Reported hour": hour_label(row[time]) if time else ("06:00" if field == "grid_0600" else "Daily report"),
            "Source": row["provenance"].get(field, "Unavailable"),
        } for label, field, unit, time in fields]))


def power_plants(context):
    with st.spinner("Loading station profiles…"):
        all_stations, details, _ = load_plant_statistics(context.start, context.end)
    if all_stations.empty:
        st.info("Station-level profiles are unavailable for this interval. Choose a different reporting interval.")
        excluded_reading_details(details.excluded, "plant_exclusions")
        return
    technologies = ["All technologies", *sorted(all_stations["technology"].unique())]
    if st.session_state.get("technology") not in technologies:
        st.session_state["technology"] = "All technologies"
        st.info("The shared technology filter was unavailable in this interval. All technologies were selected.")
    st.selectbox("Generation technology", technologies, key="technology", on_change=note_filter_edit, persist_state="session")
    summary = all_stations if st.session_state["technology"] == "All technologies" else all_stations.loc[all_stations["technology"] == st.session_state["technology"]]
    st.subheader("Average power by plant")
    st.caption("The percentages show the share of hours each plant reported. Select a bar to add that plant to the comparison.")
    leaders = summary.head(12)
    coverage_labels = [f"{value:.1f}".removesuffix(".0") + "%" if value >= 0.1 else "<0.1%" for value in leaders["coverage"]]
    chart = go.Figure(go.Bar(
        x=leaders["mean_mw"], y=leaders["plant"], orientation="h",
        marker_color=[TECH_COLORS[value] for value in leaders["technology"]],
        customdata=leaders[["plant", "coverage", "observations"]],
        text=coverage_labels, textposition="outside", textangle=0, cliponaxis=False,
        hovertemplate="%{y}<br>%{x:,.1f} MW<br>%{customdata[1]:.1f}% coverage · %{customdata[2]:,} observations<extra></extra>",
    ))
    chart.update_yaxes(autorange="reversed")
    lowest = min(0, leaders["mean_mw"].min())
    highest = max(0, leaders["mean_mw"].max())
    label_space = max(highest - lowest, 1) * 0.25
    chart.update_xaxes(title_text="Average power (MW)", range=[lowest - label_space if lowest < 0 else 0, highest + label_space])
    event = render(styled(chart, height=max(350, len(leaders) * 28), hovermode="closest"), "plant_ranking", selectable=True, alt="Top power plants ranked by average power in MW, with the percentage of hours each plant reported beside its bar.")
    options = summary["plant"].tolist()
    context.default_plants = options[:2]
    selected = st.session_state.get("plants", [])
    retained = [plant for plant in selected if plant in options]
    if selected != retained:
        st.info("Some selected plants have no observations matching this interval and technology. The available selections were retained.")
    if not st.session_state.get("_plants_initialized"):
        retained = retained or context.default_plants
        st.session_state["_plants_initialized"] = True
    if event.selection.points:
        plant = event.selection.points[-1]["customdata"][0]
        if plant in options and plant != st.session_state.get("_last_rank_selection"):
            retained = list(dict.fromkeys([*retained, plant]))[-5:]
            st.session_state["_last_rank_selection"] = plant
    else:
        st.session_state.pop("_last_rank_selection", None)
    st.session_state["plants"] = retained
    st.multiselect("Compare power plants", options, key="plants", max_selections=5, placeholder="Search and select up to five plants", on_change=note_filter_edit, persist_state="session")
    selected = st.session_state["plants"]
    if selected:
        with st.spinner("Comparing common reporting hours…"):
            daily_comparison, profiles, common_count = load_plant_comparison(context.start, context.end, tuple(selected))
        st.caption(f"All selected plants reported during {common_count:,} of {context.days * 24:,} hours. The comparison uses those hours.")
        if daily_comparison.empty:
            st.info("The selected plants have no common observed reporting hours. Adjust the plants or reporting interval.")
        else:
            left, right = st.columns(2)
            with left.container(border=True):
                st.subheader("Generation by reporting day")
                figure = go.Figure()
                for index, plant in enumerate(selected):
                    daily = daily_comparison.loc[daily_comparison["plant"] == plant, ["date", "mw"]]
                    daily = daily_axis(daily, context.start, context.end)
                    figure.add_trace(line_trace(daily, "date", "mw", plant, COLORS[index]))
                render(styled(figure, "Mean observed MW"), "plant_daily_trends", alt="Daily mean generation of selected plants, calculated over common observed reporting hours.")
            with right.container(border=True):
                st.subheader("Typical hourly profile")
                figure = go.Figure()
                for index, plant in enumerate(selected):
                    profile = profiles.loc[profiles["plant"] == plant, ["hour", "mw"]]
                    axis = pd.DataFrame({"hour": range(int(profiles["hour"].min()), int(profiles["hour"].max()) + 1)})
                    profile = axis.merge(profile, on="hour", how="left")
                    figure.add_trace(line_trace(profile, "hour", "mw", plant, COLORS[index], markers=True))
                figure = styled(figure, "Mean observed MW")
                ticks = sorted(profiles["hour"].unique())
                figure.update_xaxes(tickvals=ticks[::2], ticktext=[hour_label(value) for value in ticks[::2]], title_text="Reporting hour · WAT")
                render(figure, "plant_hourly_profiles", alt="Mean generation by reporting hour for selected plants, using their common observations.")
    with st.expander("All station statistics"):
        table = summary.rename(columns={"plant": "Power plant", "technology": "Technology", "mean_mw": "Mean observed MW", "observations": "Observed hours", "coverage": "Coverage (%)"})
        st.table(table.round(1))
    excluded_reading_details(details.excluded, "plant_exclusions")


def grid_conditions(context):
    reports = context.reports
    excursions, days, observations = frequency_summary(reports)
    if not days:
        daily_coverage_notice(report_dates(context.daily, FREQUENCY_FIELDS), "Frequency reports", "latest_frequency_interval")
    cards = st.grid(3, min_column_width=280, key="frequency_metrics")
    metric(cards.cell(), "Days with readings outside the reference range", excursions if days else None, "", f"{days:,} days with frequency readings")
    metric(cards.cell(), "Days with frequency readings", days, "", f"{context.days:,} selected days")
    metric(cards.cell(), "Frequency readings", observations, "", "Daily high, low, and other reported readings")
    st.subheader("Reported frequency")
    st.caption("Normal operating reference 49.75–50.25 Hz · nominal frequency 50 Hz.")
    st.markdown("[Frequency reference published by NERC](https://nerc.gov.ng/media/nerc-publishes-october-operational-performance-factsheet/)")
    frame = daily_axis(context.daily, context.start, context.end)
    figure = go.Figure()
    fields = [
        ("frequency_low", "Daily lowest", AMBER), ("frequency_high", "Daily highest", CYAN),
        ("frequency_0600", "At 06:00", BLUE), ("frequency_peak", "At peak generation", GREEN),
        ("frequency_trough", "At lowest reported output", "#DB9AC5"),
    ]
    for field, label, color in fields:
        frame[f"{field}_source"] = frame["provenance"].map(lambda value: value.get(field, "Unavailable") if isinstance(value, dict) else "Unavailable")
        figure.add_trace(line_trace(frame, "date", field, label, color, source=f"{field}_source", markers=True, unit="Hz"))
    figure.add_hrect(y0=NORMAL_FREQUENCY[0], y1=NORMAL_FREQUENCY[1], fillcolor=GREEN, opacity=0.09, line_width=0)
    figure.add_hline(y=50, line_dash="dot", line_color="#8296AC")
    for bound in NORMAL_FREQUENCY:
        figure.add_hline(y=bound, line_dash="dash", line_color=GREEN, opacity=0.45)
    event = render(styled(figure, "Hz", 400), "frequency_chart", selectable=True, alt="Daily frequency extrema and snapshots with a shaded 49.75 to 50.25 Hz reference band and a nominal 50 Hz line.")
    if event.selection.points:
        selected = pd.Timestamp(event.selection.points[-1]["x"]).date()
        if context.start <= selected <= context.end:
            st.session_state["day"] = selected
    st.date_input("Inspect a reporting day", min_value=context.start, max_value=context.end, key="day", format="DD/MM/YYYY", on_change=note_filter_edit, persist_state="session")
    day = st.session_state["day"]
    row = reports.loc[reports["date"] == day]
    if row.empty or row.iloc[0]["report_count"] == 0:
        st.info("A daily grid-condition report is unavailable for this date.")
    else:
        row = row.iloc[0]
        left, right = st.columns(2)
        with left.container(border=True):
            st.subheader("Frequency extremes")
            for title, field, hour_field in (("Highest reported frequency", "frequency_high", "frequency_high_hour"), ("Lowest reported frequency", "frequency_low", "frequency_low_hour")):
                st.metric(title, f"{formatted(row[field], 2)} Hz")
                st.caption(f"{hour_label(row[hour_field])} WAT · {row['provenance'].get(field, 'Source unavailable')}")
        with right.container(border=True):
            st.subheader("Voltage observations")
            for title, field in (("Highest reported voltage", "voltage_high"), ("Lowest reported voltage", "voltage_low")):
                value, location, time = voltage_observation(row[field])
                st.metric(title, f"{formatted(value, 2)} kV" if value is not None else "—")
                if location or time:
                    st.caption(" · ".join(part for part in (location, time) if part))
                st.caption(str(row[field]) if row[field] is not None else "Observation unavailable")
                st.caption(row["provenance"].get(field, "Source unavailable"))
    if st.button("Explore this day’s generation →"):
        st.switch_page(context.daily_page)

