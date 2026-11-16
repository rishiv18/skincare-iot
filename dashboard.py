
import streamlit as st
import pandas as pd
import sqlite3
import plotly.graph_objects as go

DB_FILE = "skincare_data.db"

st.set_page_config(
    page_title="Skincare IoT Dashboard",
    layout="wide"
)

st.title("Skincare IoT Environmental Dashboard")
st.caption("ESP32-S3 + SHT31-D + Open-Meteo")

@st.cache_data(ttl=5)
def load_data():
    with sqlite3.connect(DB_FILE) as conn:
        # sampled_at is when the ESP32 took the reading; timestamp is when the
        # server received it, which lags for readings queued during an outage.
        sensor = pd.read_sql_query("""
            SELECT COALESCE(sampled_at, timestamp) AS timestamp, temperature, humidity, time_quality
            FROM readings
            ORDER BY 1
        """, conn)

        weather = pd.read_sql_query("""
            SELECT timestamp_utc, weather_time_utc,
                   temperature_c, humidity_percent
            FROM weather_readings
            ORDER BY timestamp_utc
        """, conn)

    if not sensor.empty:
        sensor["time"] = pd.to_datetime(
            sensor["timestamp"], utc=True, format="ISO8601"
        )

    if not weather.empty:
        weather["time"] = pd.to_datetime(
            weather["weather_time_utc"], utc=True, format="ISO8601"
        )

    return sensor, weather

def with_gaps(df, max_gap="30min"):
    """Insert a blank row wherever readings are missing, so plotly breaks the
    line instead of drawing a straight line across the gap."""
    if df.empty:
        return df
    df = df.sort_values("time")
    gap = df["time"].diff() > pd.Timedelta(max_gap)
    blanks = df.loc[gap, ["time"]].copy()
    blanks["time"] = blanks["time"] - pd.Timedelta("1s")
    return pd.concat([df, blanks]).sort_values("time")


sensor, weather = load_data()

RANGES = {"Last 6 hours": "6h", "Last 24 hours": "24h", "Last 7 days": "7D", "All data": None}
choice = st.radio("Time range", list(RANGES), index=0, horizontal=True)
if RANGES[choice]:
    since = pd.Timestamp.now(tz="UTC") - pd.Timedelta(RANGES[choice])
    sensor = sensor[sensor["time"] >= since] if not sensor.empty else sensor
    weather = weather[weather["time"] >= since] if not weather.empty else weather

col1, col2, col3, col4 = st.columns(4)

col1.metric("Sensor readings", len(sensor))
col2.metric("Weather readings", len(weather))

if not sensor.empty:
    latest = sensor.iloc[-1]
    col3.metric(
        "Latest indoor reading",
        f"{latest['temperature']:.2f} °C",
        f"{latest['humidity']:.1f} % RH",
        delta_color="off",
    )
    age_min = (pd.Timestamp.now(tz="UTC") - latest["time"]).total_seconds() / 60
    col4.metric(
        "Last reading",
        f"{age_min:.0f} min ago",
        "ESP32 live" if age_min < 11 else "ESP32 not reporting",
        delta_color="normal" if age_min < 11 else "inverse",
    )

sensor_plot = with_gaps(sensor)
weather_plot = with_gaps(weather, "2h")

st.divider()

if sensor.empty or weather.empty:
    st.warning("Waiting for both data sources.")
else:
    fig_temp = go.Figure()

    fig_temp.add_trace(go.Scatter(
        x=sensor_plot["time"],
        y=sensor_plot["temperature"],
        name="SHT31 temperature",
        mode="lines+markers",
        marker=dict(size=4)
    ))

    fig_temp.add_trace(go.Scatter(
        x=weather_plot["time"],
        y=weather_plot["temperature_c"],
        name="Outdoor temperature",
        mode="lines+markers"
    ))

    fig_temp.update_layout(
        title="Temperature comparison",
        xaxis_title="Time (UTC)",
        yaxis_title="Temperature (°C)"
    )

    st.plotly_chart(fig_temp, width="stretch")

    fig_humidity = go.Figure()

    fig_humidity.add_trace(go.Scatter(
        x=sensor_plot["time"],
        y=sensor_plot["humidity"],
        name="SHT31 humidity",
        mode="lines+markers",
        marker=dict(size=4)
    ))

    fig_humidity.add_trace(go.Scatter(
        x=weather_plot["time"],
        y=weather_plot["humidity_percent"],
        name="Outdoor humidity",
        mode="lines+markers"
    ))

    fig_humidity.update_layout(
        title="Relative humidity comparison",
        xaxis_title="Time (UTC)",
        yaxis_title="Relative humidity (%)"
    )

    st.plotly_chart(fig_humidity, width="stretch")

st.divider()

st.subheader("Raw sensor data")
st.dataframe(sensor, width="stretch")

st.subheader("Raw weather data")
st.dataframe(weather, width="stretch")
