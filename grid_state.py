"""URL state shared by the dashboard's pages."""

from datetime import date, timedelta


DEFAULT_PRESET = "30 days"
PRESET_DAYS = {"7 days": 7, DEFAULT_PRESET: 30, "90 days": 90, "1 year": 365}
VIEW_PARAMETERS = {
    "": ("day", "metric", "low", "avg"),
    "daily": ("day", "compare_day", "hour"),
    "plants": ("technology", "plant"),
    "conditions": ("day",),
}


def preset_window(preset, history_bounds, recent_bounds):
    if preset == "All history":
        return history_bounds
    first_report, last_report = recent_bounds
    start = max(first_report, last_report - timedelta(days=PRESET_DAYS[preset] - 1))
    return start, last_report


def latest_available_day(hourly_dates, window):
    start, end = window
    return next((day for day in reversed(hourly_dates) if start <= day <= end), end)


def initial_state(parameters, earliest, latest, *, view, default_window, hourly_dates):
    supported = VIEW_PARAMETERS[view] if view == "daily" else ("start", "end", *VIEW_PARAMETERS[view])
    parameters = {key: value for key, value in parameters.items() if key in supported}
    notices = []

    def parsed_day(key, default):
        raw = parameters.get(key)
        if not raw:
            return default
        try:
            value = date.fromisoformat(raw)
            if not earliest <= value <= latest:
                raise ValueError
            return value
        except (ValueError, TypeError):
            notices.append(f"The shared {key.replace('_', ' ')} was outside the available dates or unreadable. A default was applied.")
            return default

    default_start, default_end = default_window
    has_dates = "start" in parameters or "end" in parameters
    start = parsed_day("start", default_start)
    end = parsed_day("end", default_end)
    if start > end:
        start, end = default_window
        notices.append("The shared date range was reversed. Showing the default dates.")
    day = parsed_day("day", None)
    compare_day = parsed_day("compare_day", None)
    if view != "daily" and not has_dates and day is not None and not start <= day <= end:
        end = day
        start = max(earliest, end - timedelta(days=PRESET_DAYS[DEFAULT_PRESET] - 1))
    day_bounds = (earliest, latest) if view == "daily" else (start, end)
    if day is None:
        day = latest_available_day(hourly_dates, day_bounds)
    elif not day_bounds[0] <= day <= day_bounds[1]:
        day = latest_available_day(hourly_dates, day_bounds)
        notices.append("The shared day was outside the date range. Showing the latest available day in the range.")
    raw_plants = parameters.get("plant", [])
    if isinstance(raw_plants, str):
        raw_plants = [raw_plants]
    plants = list(dict.fromkeys(plant for plant in raw_plants if plant))[:5]
    try:
        hour = int(parameters.get("hour", 6))
        if not 0 <= hour <= 24:
            raise ValueError
    except (TypeError, ValueError):
        hour = 6
        notices.append("The shared hour was unreadable. 06:00 was selected.")
    return {
        "window": (start, end), "day": day, "compare_day": compare_day,
        "preset": DEFAULT_PRESET if not has_dates and (start, end) == default_window else "Custom",
        "plants": plants, "selected_hour": hour,
        "_plants_initialized": "plant" in parameters,
        "overview_metric": parameters.get("metric", "Generation"),
        "generation_details": parameters.get("low") == "1",
        "generation_average": parameters.get("avg") == "1",
        "technology": parameters.get("technology", "All technologies"),
    }, notices


def query_values(state, view, default_window, default_day, *, default_hour=None, default_plants=None):
    start, end = state["window"]
    values = {}
    if view != "daily" and (state["preset"] != DEFAULT_PRESET or (start, end) != default_window):
        values.update(start=start.isoformat(), end=end.isoformat())
    day = state["day"]
    if view == "daily" or (view in ("", "conditions") and day != default_day):
        values["day"] = day.isoformat()
    if view == "":
        if state["overview_metric"] == "Energy":
            values["metric"] = "Energy"
        else:
            if state.get("generation_details"):
                values["low"] = "1"
            if state.get("generation_average"):
                values["avg"] = "1"
    elif view == "daily":
        if state["compare_day"] is not None:
            values["compare_day"] = state["compare_day"].isoformat()
        if default_hour is not None and state["selected_hour"] != default_hour:
            values["hour"] = str(state["selected_hour"])
    elif view == "plants":
        if state["technology"] != "All technologies":
            values["technology"] = state["technology"]
        if default_plants is not None and state["plants"] != default_plants:
            values["plant"] = state["plants"] or [""]
    return values
