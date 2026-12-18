"""
CivicFlood AI - Enterprise Command Center
Phase 4: Visual Storytelling Implementation (Fixed)
International-standard professional dashboard
"""

# ============================================================
# IMPORTS - ALL AT THE TOP (E402 fixed)
# ============================================================

import math
import os
import sys
import time
from urllib.parse import quote
from datetime import datetime
from pathlib import Path
from typing import Optional

# Add project root to path BEFORE other imports
sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent))  # noqa: E402

import requests
import streamlit as st

from hackathon.app.modules.v4.situation_map import render_map_fallback
from hackathon.app.modules.v4.situation_map import render_situation_map
from hackathon.app.modules.v4.state import (
    TRACKED_DISTRICT_COUNT,
    create_state_from_api,
    get_risk_tier_style,
    tier_from_score,
)
from hackathon.app.modules.v4.visual_components import (
    render_affected_communities,
    render_economic_impact,
    render_evidence_confidence,
    render_horizontal_progress_bar,
    render_impact_card,
    render_metric_card,
    render_population_visual,
    render_quick_stats,
    render_risk_indicator,
    render_risk_timeline_visual,
    render_status_indicator,
    render_visual_metric_card,
)
from hackathon.app.modules.v4.state_fallback import get_fallback_data

# ============================================================
# DARK THEME - Finelo-inspired (near-black background, bright lime-green
# accent, bold light text). Matches .streamlit/config.toml's theme
# section (which handles native widgets - sliders, buttons, inputs) and
# hackathon/app/modules/v4/visual_components.py's Theme class (which
# handles the custom HTML cards) - all three should be edited together
# if this palette ever changes.
# ============================================================
st.markdown(
    """
    <style>
        .stApp {
            background-color: #0a0a0a;
            color: #F5F5F5;
        }
        .stApp p, .stApp span, .stApp label {
            color: #F5F5F5;
        }
        .stMarkdown, .stMarkdown p, .stMarkdown div, .stMarkdown span {
            color: #F5F5F5;
        }
        h1, h2, h3, h4, h5, h6 {
            color: #F5F5F5 !important;
            font-weight: 700 !important;
        }
        /* Keep emojis and alert-box tinted text as Streamlit intends */
        .stAlert, .stAlert * {
            color: inherit !important;
        }
        /* Rounded, bold, Finelo-style buttons. The default (secondary)
           button variant is styled explicitly here, not left to
           Streamlit's own theme defaults - on this Streamlit version
           those can render as a light/white button, which combined with
           our global light text color made the label invisible (the AI
           Copilot's four suggested-question buttons). */
        .stButton > button, .stChatInput button {
            border-radius: 10px !important;
            font-weight: 600 !important;
        }
        .stButton > button {
            background-color: #161616 !important;
            color: #F5F5F5 !important;
            border: 1px solid #2A2A2A !important;
        }
        .stButton > button:hover {
            border-color: #8CD867 !important;
            color: #8CD867 !important;
        }
        .stButton > button[kind="primary"] {
            background-color: #8CD867 !important;
            color: #0a0a0a !important;
            border: none !important;
        }
        .stButton > button[kind="primary"]:hover {
            color: #0a0a0a !important;
            opacity: 0.9;
        }
        /* Chat input and any other text inputs - same white-on-white
           risk as the buttons above if left to native styling. */
        .stChatInput textarea, .stChatInput input,
        .stTextInput input, .stTextArea textarea,
        .stNumberInput input {
            background-color: #161616 !important;
            color: #F5F5F5 !important;
            border: 1px solid #2A2A2A !important;
        }
        .stChatInput, .stChatInput > div {
            background-color: #161616 !important;
        }
        /* Sidebar and metric containers get the same dark card look as
           the custom HTML components in visual_components.py */
        section[data-testid="stSidebar"] {
            background-color: #121212;
        }
        div[data-testid="stMetric"] {
            background-color: #161616;
            border: 1px solid #2A2A2A;
            border-radius: 12px;
            padding: 12px 16px;
        }
    </style>
    """,
    unsafe_allow_html=True,
)

# ============================================================
# CONFIGURATION
# ============================================================

API_URL = os.getenv(
    "NFCC_API_URL", "https://nfcc-platform-355353600602.europe-west1.run.app"
)
# Sent as the X-API-Key header (src/api/auth.py's fixed header name -
# settings.API_KEY_HEADER on the backend) on every request below. Set
# via this app's Streamlit Cloud "Secrets" panel, matching the same
# nfcc-api-key value already bound to Cloud Run as API_KEY. Harmless to
# send even before the backend enforces it - verify_api_key() only
# checks the header once settings.API_KEY is configured, and sending an
# unrecognized header to an endpoint that ignores it is a no-op.
API_KEY = os.getenv("NFCC_API_KEY", "")
# Second, stronger secret the backend requires (when
# settings.ALERT_APPROVAL_KEY is configured there - see src/api/auth.py's
# enforce_approval_key) on top of the regular API key for approving,
# dismissing, or retracting a REAL (non-exercise) pending alert.
# The alert-approval key is typed by the operator in the review queue and
# kept only in their session. It used to be read from this app's secrets,
# and the app is publicly reachable, so any visitor could approve or
# retract a real alert - defeating the point of a second key.
_APPROVAL_KEY_STATE = "_operator_approval_key"

st.set_page_config(
    page_title="CivicFlood AI - National Emergency Operations Center",
    page_icon="🌊",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ============================================================
# API FUNCTIONS
# ============================================================


def _auth_headers(include_approval_key: bool = False) -> dict:
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    approval_key = st.session_state.get(_APPROVAL_KEY_STATE, "")
    if include_approval_key and approval_key:
        headers["X-Approval-Key"] = approval_key
    return headers


def call_api(
    endpoint: str,
    method: str = "GET",
    data: dict = None,
    timeout: int = 30,
    include_approval_key: bool = False,
) -> dict:
    """Call the NFCC API with robust error handling.

    include_approval_key=True sends the stronger X-Approval-Key header
    alongside the regular API key - set it on every real (non-exercise)
    approve/dismiss/cancel call, matching what src/api/auth.py's
    enforce_approval_key checks for. Harmless to pass on any other call
    (unused headers are simply ignored) or before the operator has entered
    the approval key (the header is just never added, see _auth_headers)."""
    url = f"{API_URL}{endpoint}"
    try:
        if method == "GET":
            response = requests.get(
                url, timeout=timeout, headers=_auth_headers(include_approval_key)
            )
        elif method == "POST":
            response = requests.post(
                url,
                json=data,
                timeout=timeout,
                headers=_auth_headers(include_approval_key),
            )
        else:
            return {"error": f"Unsupported method: {method}"}

        if response.status_code == 200:
            return response.json()
        return {"status_code": response.status_code, "error": response.text[:200]}
    except requests.exceptions.Timeout:
        return {"error": "Timeout connecting to API"}
    except requests.exceptions.ConnectionError:
        return {"error": "Cannot connect to API"}
    except Exception as e:
        return {"error": str(e)}


def fetch_cap_xml(alert_id: int) -> Optional[str]:
    """Real OASIS CAP v1.2 XML for one review-queue alert (see
    src/api/routes/cap_export.py) - a plain XML body, not JSON, so this
    bypasses call_api's response.json() and just returns the raw text (or
    None on any failure, so a broken export never crashes the queue view)."""
    try:
        response = requests.get(
            f"{API_URL}/v1/alerts/pending/{alert_id}/cap.xml", timeout=15, headers=_auth_headers()
        )
        return response.text if response.status_code == 200 else None
    except requests.exceptions.RequestException:
        return None


@st.cache_data(ttl=900)
def get_national_summary() -> dict:
    """Districts Monitored / Active Flood Zones, from GET /national/summary
    (src/api/routes/situation.py) - real river-discharge-based computation
    across every tracked district, independent of which one is selected.
    Cached for 15 minutes since it queries an external API (Open-Meteo
    Flood API) once per tracked district and river discharge doesn't
    change meaningfully within that window - re-fetching on every rainfall
    slider tick would be wasteful and slow (~6s for 9 districts)."""
    return call_api("/national/summary", "GET")


@st.cache_data(ttl=300)
def get_data_source_health() -> dict:
    """Real per-source status from GET /v1/health/data-sources
    (src/api/v1/health.py) - Earth Engine, DAHITI, Open-Meteo, Ghana
    River Gauges, community reports DB. Cached for 5 minutes: this makes
    one live network call (to Open-Meteo) itself, and the sidebar
    re-renders on every widget interaction (slider drag, district
    change) - without caching, every one of those would re-trigger that
    live call for a status view that doesn't need per-second freshness."""
    return call_api("/v1/health/data-sources", "GET")


# Previously a hardcoded list of 6 sources, all unconditionally shown as
# green regardless of anything real - "NASA SMAP" had no backing code
# anywhere in this repo, and "Ghana River Gauges" was marked healthy
# despite src/hydrology/river_gauge_api.py never having had a real API
# key wired in at all. Same fabrication pattern already fixed in the AI
# Decision Center, just in the sidebar instead.
_STATUS_BADGE = {
    "connected": "🟢",
    "configured": "🟢",
    "not_configured": "🟡",
    "unavailable": "🔴",
}


def render_data_source_status() -> None:
    health = get_data_source_health()
    if "error" in health:
        st.caption(f"⚠️ Could not reach health endpoint: {health['error']}")
        return

    for source in health.get("sources", []):
        badge = _STATUS_BADGE.get(source["status"], "⚪")
        st.markdown(f"{badge} {source['name']}")
        st.caption(source["detail"])

    checked_at = health.get("checked_at", "")
    if checked_at:
        st.caption(f"Checked: {checked_at[:19]}")

    # GET /v1/data-quality (src/api/v1/data_quality.py) - real, tested,
    # but had zero real callers anywhere (the AI Copilot's
    # get_data_quality_report tool calls the underlying function
    # in-process, never this HTTP route) until this expander, added
    # 2026-09-27. Answers a different question than the health check
    # above: not just "is this source reachable" but "is its actual
    # latest reading fresh and plausible" (QARTOD-style gross-range and
    # freshness tests) - a source can pass the health check while still
    # quietly returning a stale or suspect value, which only this catches.
    with st.expander("🔬 Detailed Data Quality Report (QARTOD checks)"):
        quality = call_api("/v1/data-quality", "GET")
        if "error" in quality:
            st.caption(f"⚠️ Could not reach data-quality endpoint: {quality['error']}")
        else:
            status_badge = {"healthy": "🟢", "partial": "🟡", "degraded": "🔴"}.get(
                quality.get("system_status"), "⚪"
            )
            st.markdown(f"{status_badge} **System status: {quality.get('system_status', 'unknown')}**")
            for report in quality.get("sources", []):
                flag_badge = {"pass": "✅", "suspect": "⚠️", "missing": "⚪", "fail": "❌"}.get(
                    report.get("overall"), "⚪"
                )
                completeness = report.get("completeness_percent")
                completeness_str = f" ({completeness:.0f}% complete)" if completeness is not None else ""
                st.markdown(f"{flag_badge} **{report['source']}**{completeness_str}")
                if report.get("reason"):
                    st.caption(report["reason"])
                for t in report.get("tests", []):
                    st.caption(f"　· {t['test']}: {t['detail']}")
            st.caption(quality.get("methodology", ""))


# Single source of truth for tier -> (summary text, color, recommendation),
# matching the backend's real 5-tier system. Used by both the full
# dashboard's AI Situation Summary and the compact broadcast view - was
# previously defined only inline inside render_executive_summary, which
# meant the broadcast view (below) would have needed its own duplicate
# copy to show the same message.
SITUATION_BY_TIER = {
    "EXTREME": (
        "🔴 EXTREME: Immediate evacuation required.",
        "#cc0000",
        "🚨 RECOMMEND EVACUATION - decision for NADMO / district authority",
    ),
    "CRITICAL": (
        "🔴 CRITICAL: Prepare for evacuation immediately.",
        "#ff0000",
        "🚨 PREPARE FOR POSSIBLE EVACUATION - follow official instructions",
    ),
    "HIGH": (
        "🟠 HIGH: Elevated flood risk in this area.",
        "#ff6600",
        "⚠️ PREPARE TO EVACUATE",
    ),
    "MODERATE": (
        "🟡 MODERATE: Monitor conditions closely.",
        "#ffaa00",
        "📢 STAY INFORMED",
    ),
    "LOW": (
        "🟢 LOW: Normal monitoring.",
        "#00cc00",
        "✅ CONTINUE NORMAL OPERATIONS",
    ),
}


class _DistrictFetchFailed(Exception):
    """Internal signal only - never surfaces past get_district_data()
    below. Raised instead of returning {} on failure specifically so
    Streamlit's @st.cache_data (which never caches a raised exception,
    only a genuine return value) doesn't memoize a transient API hiccup
    as if it were a stable "no data" result for the full TTL - an earlier
    version of this function returned {} on failure, which meant one bad
    request could lock the app onto the fallback dict for up to an hour
    after the real API had already recovered."""


@st.cache_data(ttl=3600)
def _fetch_districts_from_api() -> dict:
    """Real district registry from GET /v1/districts (src/exposure/
    districts.py, the platform's actual canonical source) - replaces this
    function's own hardcoded dict as the primary source. That hardcoded
    copy was one of 5+ independently-maintained district datasets found
    scattered across this codebase during a 2026-09-27 audit (this file,
    the backend's now-deleted stale /districts route, the real /v1/
    districts, and internal copies in weather_forecast.py/
    sentinel_processor.py) - this is the one meant to be authoritative,
    and the frontend simply never called it before now.

    Cached for an hour since district metadata (population/area/
    coordinates/communities) is effectively static - no reason to hit the
    API on every widget interaction. Raises _DistrictFetchFailed on any
    failure (API unreachable, unexpected shape) rather than returning {} -
    see that exception's docstring for why this matters for caching
    correctness. get_district_data() below catches it and falls back to
    _DISTRICT_FALLBACK.
    """
    result = call_api("/v1/districts", "GET")
    if not isinstance(result, list):
        raise _DistrictFetchFailed(f"unexpected /v1/districts response: {result!r}")
    try:
        return {
            d["name"]: {
                "region": d["region"],
                "population": d["population"],
                "area_km2": d["area_km2"],
                "lat": d["lat"],
                "lon": d["lon"],
                "elevation": d["elevation_m"],
                "affected_communities": d["communities"],
            }
            for d in result
        }
    except (KeyError, TypeError) as e:
        raise _DistrictFetchFailed(f"malformed /v1/districts entry: {e}") from e


# Last-resort fallback only, used when GET /v1/districts is unreachable -
# not a second source of truth to keep hand-synced with the real one
# (that duplication is exactly what was fixed by wiring in the API call
# above), the same degrade-path role state_fallback.py's
# get_fallback_data() plays for impact figures. Values here matched the
# real registry as of 2026-09-27 but are frozen from that point on -
# update src/exposure/districts.py for any real change, not this dict.
_DISTRICT_FALLBACK = {
        "Accra Central": {
            "region": "Greater Accra",
            "population": 187928,
            "area_km2": 45.5,
            "lat": 5.560,
            "lon": -0.210,
            "elevation": 19,
            "affected_communities": [
                "Alajo",
                "Kaneshie",
                "Circle",
                "Achimota",
                "Adabraka",
            ],
        },
        "Accra West": {
            "region": "Greater Accra",
            "population": 203461,
            "area_km2": 52.3,
            "lat": 5.550,
            "lon": -0.230,
            "elevation": 6,
            "affected_communities": [
                "Dansoman",
                "Korle Bu",
                "Mamprobi",
                "Chorkor",
                "Awoshie",
            ],
        },
        "Accra East": {
            "region": "Greater Accra",
            "population": 142587,
            "area_km2": 38.2,
            "lat": 5.565,
            "lon": -0.190,
            "elevation": 38,
            "affected_communities": [
                "Labone",
                "East Legon",
                "Osu",
                "Cantonments",
                "Airport",
            ],
        },
        "Tema": {
            "region": "Greater Accra",
            "population": 177924,
            "area_km2": 565,
            "lat": 5.650,
            "lon": -0.020,
            "elevation": 11,
            "affected_communities": [
                "Tema Community 1",
                "Tema Community 2",
                "Tema Industrial",
                "Sakumono",
                "Ashaiman",
            ],
        },
        "Kumasi": {
            "region": "Ashanti",
            "population": 443981,
            "area_km2": 299,
            "lat": 6.670,
            "lon": -1.620,
            "elevation": 251,
            "affected_communities": [
                "Asokwa",
                "Bantama",
                "Ayigya",
                "Danyame",
                "Kwadaso",
            ],
        },
        "Tamale": {
            "region": "Northern",
            "population": 374744,
            "area_km2": 731,
            "lat": 9.400,
            "lon": -0.840,
            "elevation": 196,
            "affected_communities": [
                "Tamale Central",
                "Tamale North",
                "Sagnarigu",
                "Gurugu",
                "Lamashegu",
            ],
        },
        # Real coordinates and neighborhood names (verified) added alongside
        # src/exposure/impact_estimator.py's existing population/infrastructure
        # data for these three districts, which had no UI to select them.
        "Cape Coast": {
            "region": "Central",
            "population": 189925,
            "area_km2": 122,
            "lat": 5.105,
            "lon": -1.246,
            "elevation": 18,
            "affected_communities": [
                "Pedu",
                "Abura",
                "Kakumdo",
                "Amamoma",
                "Kotokuraba",
            ],
        },
        "Ho": {
            "region": "Volta",
            "population": 180420,
            "area_km2": 573.2,
            "lat": 6.601,
            "lon": 0.471,
            "elevation": 172,
            "affected_communities": ["Bankoe", "Heve", "Ahoe", "Dome", "Hliha"],
        },
        "Sunyani": {
            "region": "Bono",
            "population": 193595,
            "area_km2": 1289,
            "lat": 7.333,
            "lon": -2.333,
            "elevation": 295,
            "affected_communities": [
                "Abesim",
                "Atronie",
                "New Dormaa",
                "Penkwase",
                "Kotokrom",
            ],
        },
    }


def get_district_data(district: str) -> dict:
    """Get district-specific data - real, from GET /v1/districts, falling
    back to the frozen _DISTRICT_FALLBACK snapshot only if that call
    fails. See _fetch_districts_from_api's docstring for why a failure
    there is an exception, not an empty-dict return value - it's what
    lets Streamlit's cache correctly avoid memoizing a transient failure
    for the full TTL."""
    try:
        return _fetch_districts_from_api().get(district, {})
    except _DistrictFetchFailed:
        return _DISTRICT_FALLBACK.get(district, {})


# ============================================================
# SECTIONS - EACH ANSWERS ONE QUESTION WITH VISUALS
# ============================================================


def render_header(state):
    """Enterprise Command Center Header."""
    col1, col2, col3 = st.columns([2, 1, 1])

    with col1:
        st.markdown(
            f"<p style='margin:0;font-size:13px;color:#666;font-weight:600;"
            f"letter-spacing:0.5px;'>🕐 {datetime.now().strftime('%A, %d %B %Y &nbsp;&nbsp; %H:%M:%S UTC')}</p>",
            unsafe_allow_html=True,
        )
        # Not "National Emergency Operations Center": no agency has adopted
        # this yet, and a screen that names itself after NADMO's NEOC can be
        # mistaken for an official warning service.
        st.markdown("""
        # 🌊 CivicFlood AI
        ### Flood risk decision support for Ghana
        """)
        st.caption(
            "Pilot system - not an official warning. Alerts go out only after "
            f"a person approves them. • v{state.api_version}"
        )

    with col2:
        if state.api_connected:
            st.markdown("🟢 **Live data**")
        else:
            st.markdown("🔴 **Live data unavailable**")
        st.caption(f"📊 {_sources_phrase(state.active_sources_count)}")

    with col3:
        # Previously always said "API Connected" regardless of
        # state.api_connected, just swapping the emoji - so a real
        # failure (e.g. a missing/incorrect NFCC_API_KEY secret) still
        # visually claimed to be connected next to a warning triangle.
        if state.api_connected:
            st.markdown("✅ **API Connected**")
        else:
            st.markdown("⚠️ **API Unavailable - showing fallback data**")

    if not state.api_connected:
        st.error(
            "The dashboard could not reach the live platform API for this "
            "request, so the figures below are illustrative fallback "
            "values, not real current data. If this persists, check that "
            "NFCC_API_KEY is set correctly in this app's Streamlit Cloud "
            "secrets (Settings → Secrets) and matches the platform's "
            "nfcc-api-key.",
            icon="\U0001F6A8",
        )

    st.divider()


def _sources_phrase(count: int) -> str:
    return f"{count} evidence source{'' if count == 1 else 's'} reporting"


_QUIET_TIERS = ("LOW", "VERY_LOW")


def _lead_time_display(tier: str, hours) -> tuple:
    """(value, subtitle) for a Lead Time tile. At LOW there is no flood
    to lead up to, and the 72 h figure was a fallback table entry, not a
    forecast - so the tile says so instead of showing a number."""
    if tier in _QUIET_TIERS or not hours:
        return "—", "no flood expected"
    return f"{hours}", "hours"


class _NoForecast(Exception):
    """Raised inside the cached fetch so a failure is never cached."""


@st.cache_data(ttl=900, show_spinner=False)
def _cached_forecast_24h_mm(district: str) -> float:
    # The forecast-only endpoint answers in under a second; /situation
    # also runs the satellite and impact work and took ~48 s on a
    # district's first call, past call_api's 30 s timeout.
    result = call_api(
        f"/v1/districts/{quote(district)}/forecast?current_precipitation_mm=0", "GET"
    )
    value = result.get("forecast_24h_mm") if isinstance(result, dict) else None
    if value is None:
        raise _NoForecast(district)
    return float(value)


def _forecast_tile_value(district: str) -> str:
    mm = _live_forecast_24h_mm(district)
    return "N/A" if mm is None else f"{mm:.1f} mm"


def _live_forecast_24h_mm(district: str) -> Optional[float]:
    """Live next-24h forecast (Open-Meteo, via /situation) used as the
    rainfall slider's starting value; None when the API can't give one.

    st.cache_data does not cache exceptions, so a slow cold start or
    timeout is retried on the next rerun instead of the page saying
    "forecast unavailable" for 15 minutes while the API is up.
    """
    try:
        return _cached_forecast_24h_mm(district)
    except _NoForecast:
        return None


def render_control_panel():
    """Control Panel."""
    with st.sidebar:
        st.markdown("## 🎯 Control Panel")

        districts = [
            "Accra Central",
            "Accra West",
            "Accra East",
            "Tema",
            "Kumasi",
            "Tamale",
            "Cape Coast",
            "Ho",
            "Sunyani",
        ]

        district = st.selectbox("📍 Select District", districts, index=0)

        # Every panel is computed from this value. It starts at the live
        # 24-hour forecast, so the page opens on current conditions; it
        # used to start at a fixed 75 mm, which scores 100 (EXTREME), so
        # the dashboard opened on an emergency whatever the weather.
        st.markdown("### 🌧️ Rainfall (mm)")
        live_mm = _live_forecast_24h_mm(district)
        if live_mm is not None:
            st.caption(
                f"Live 24-hour forecast for {district}: **{live_mm:.1f} mm** "
                "(Open-Meteo). Moving the slider turns every panel into a "
                "what-if scenario."
            )
        else:
            st.caption(
                "Live forecast unavailable - the slider value is a "
                "scenario, not current conditions."
            )
        live_default = int(round(min(live_mm, 200))) if live_mm is not None else 0
        rainfall_mm = st.slider(
            "Rainfall amount (mm)",
            min_value=0,
            max_value=200,
            value=live_default,
            key=f"rainfall_mm_{district}",
            help="24-hour cumulative rainfall",
        )

        st.divider()
        st.markdown("### 🎬 Stakeholder Demo")
        st.caption(
            "Auto-plays a flood event for this district through the real "
            "system - for briefings where there's no time to click through."
        )
        demo_mode = st.toggle("Demo mode", value=False)
        start_demo = False
        if demo_mode:
            start_demo = st.button("▶ Start Demo", use_container_width=True)

        st.divider()
        st.markdown("### 📺 Public Kiosk Screen")
        st.caption(
            "A full-screen, auto-refreshing live view of real current "
            "conditions - no clicking required. Point any screen's "
            "browser at this link to run it as an unattended public "
            "display."
        )
        # Language-switching infrastructure only - every non-English
        # option here still displays English text today, deliberately:
        # this kiosk shows real evacuation instructions and risk-tier
        # labels, and a wrong or garbled translation of "evacuate now"
        # is worse than none at all. See _KIOSK_I18N's comment in
        # render_kiosk_view. Picking one now proves the mechanism works
        # end-to-end and makes it a one-line change to go live the
        # moment a native speaker has reviewed real translated text.
        kiosk_lang = st.selectbox(
            "Kiosk screen language",
            options=list(_KIOSK_SUPPORTED_LANGUAGES.keys()),
            format_func=lambda code: _KIOSK_SUPPORTED_LANGUAGES[code],
            index=0,
            key="_kiosk_lang_choice",
        )
        st.link_button(
            "📺 Open Public Kiosk Screen",
            url=f"?kiosk=1&district={quote(district)}&lang={kiosk_lang}",
            use_container_width=True,
            type="primary",
        )

        st.divider()
        st.markdown("### 🔔 Alert Review Queue")
        st.caption(
            "Automated risk assessments awaiting human approval before "
            "any real alert goes out. Nothing is ever sent automatically."
        )
        review_mode = st.toggle("Review queue mode", value=False)

        st.divider()
        st.markdown("### 📡 Data Sources")
        render_data_source_status()

        st.divider()
        st.caption("🏆 Ghana AI Innovation Challenge 2026")

    return {
        "district": district,
        "rainfall_mm": rainfall_mm,
        "live_forecast_mm": live_mm,
        "is_scenario": live_mm is None or rainfall_mm != live_default,
        "demo_mode": demo_mode,
        "start_demo": start_demo,
        "review_mode": review_mode,
    }


def render_executive_summary(state):
    """QUESTION 1: What is happening? - VISUAL VERSION"""
    st.markdown("## 📊 Executive Summary")
    st.caption("*What is happening right now?*")

    col1, col2 = st.columns([1.5, 1])
    lead_value, lead_subtitle = _lead_time_display(
        state.risk_category, state.lead_time_hours
    )

    with col1:
        # Visual risk indicator
        render_risk_indicator(
            risk_score=state.risk_score,
            risk_category=state.risk_category,
            show_progress=True,
        )

        # Quick stats below
        render_quick_stats(
            [
                {
                    "label": "Confidence",
                    "value": f"{state.risk_confidence * 100:.0f}%",
                    "emoji": "🎯",
                    # Real signal, not decorative: degraded (missing
                    # high-trust sources) shows orange, healthy shows
                    # green - src/models/multi_source_confidence.py.
                    "color": "#dd6b20" if state.confidence_degraded else "#38a169",
                },
                {
                    "label": "Lead Time",
                    "value": lead_value,
                    "emoji": "⏰",
                    "color": "#4299e1",
                    "subtitle": lead_subtitle,
                },
                {
                    "label": "Pathways Covered",
                    "value": f"{state.data_quality_score:.0f}%",
                    "subtitle": "of those that apply here",
                    "emoji": "📊",
                    "color": "#9f7aea",
                },
                {
                    "label": "Sources Reporting",
                    "value": state.active_sources_count,
                    "emoji": "📡",
                    "color": "#ed8936",
                },
            ],
            columns=4,
        )
        # The real "why" behind the Confidence tile above - generated
        # from actual source agreement/coverage
        # (src/models/multi_source_confidence.py), not a static caption.
        if state.confidence_explanation:
            st.caption(f"💡 {state.confidence_explanation}")

        # Real current weather (src/hydrology/weather_forecast.py's
        # Open-Meteo integration, via /situation) - keeps this panel
        # useful outside rainy season, when risk_score sits near zero for
        # every district: a citizen or operator still sees a real
        # reading of what it's actually like outside right now, not just
        # a flood-risk number with nothing to show for a dry, sunny day.
        if state.temperature_c is not None:
            day_night_label = "Day" if state.is_day else "Night"
            render_quick_stats(
                [
                    {
                        "label": "Temperature",
                        "value": f"{state.temperature_c:.0f}°C",
                        "emoji": state.weather_icon,
                        "color": "#dd6b20",
                        "subtitle": f"{state.temperature_f:.0f}°F",
                    },
                    {
                        "label": "Sky Condition",
                        "value": state.weather_description,
                        "emoji": "🌦️" if state.is_raining_now else "🔭",
                        "color": "#4299e1",
                        "subtitle": day_night_label,
                    },
                    # Was "Chance of Rain Today: 98%" beside a 0.0 mm
                    # forecast: the percentage is the single wettest hour
                    # from one model, the millimetres are the median of
                    # eight. Lead with the amount the risk score uses.
                    {
                        "label": "Rain Forecast (24 h)",
                        "value": _forecast_tile_value(state.district),
                        "emoji": "☔",
                        "color": "#3182ce",
                        "subtitle": (
                            f"wettest hour: {state.rain_probability_today_percent:.0f}% chance"
                            if state.rain_probability_today_percent is not None
                            else "median of 8 weather models"
                        ),
                    },
                ],
                columns=3,
            )
            if state.forecast_source == "fallback":
                st.caption(
                    "⚠️ Weather service unreachable - temperature/rain chance are a "
                    "seasonal estimate, not a live reading."
                )

    with col2:
        # Was labeled "AI Situation Summary" - misleading, since
        # SITUATION_BY_TIER (below) is a static 5-row lookup table with no
        # computation or model call behind it at all, unlike the real
        # backend-fused "AI Decision Center" panel further down the page.
        # Relabeled to not imply AI/LLM involvement that isn't there -
        # matches this platform's stated principle elsewhere (src/copilot,
        # src/verification) of never letting scripted content pass as AI.
        st.markdown("📋 **Risk Tier Guidance**")

        # Keyed off state.risk_category (sourced from the backend's own
        # risk_tier in create_state_from_api) instead of re-deriving from
        # risk_score with a separate set of thresholds - this used to have
        # its own 4-tier scale (40/60/80, no EXTREME) that disagreed with
        # both the backend and the "Current Risk Level" card above it,
        # e.g. showing "HIGH" here while the card read "CRITICAL" for the
        # same score, and never reaching EXTREME even at a 100% score.
        summary, color, recommendation = SITUATION_BY_TIER.get(
            state.risk_category, SITUATION_BY_TIER["MODERATE"]
        )

        st.markdown(
            f"<div style='background-color:#161616;padding:15px;"
            f"border-radius:5px;border-left:5px solid {color};'>"
            f"<strong>{summary}</strong>"
            f"</div>",
            unsafe_allow_html=True,
        )

        st.markdown(f"**Immediate Recommendation:** {recommendation}")
        if lead_value != "—":
            st.caption(f"Lead Time: {lead_value} hours")

    st.divider()


def render_national_map(state):
    """QUESTION 2: Where is it happening? - MAP VISUAL"""
    st.markdown(f"## 🗺️ Flood Map - {getattr(state, 'district', '')}")
    st.caption("*Where is flooding occurring or expected?*")

    national = get_national_summary()

    # Create a state object for the map
    class MapState:
        def __init__(self):
            self.lat = 5.560
            self.lon = -0.210
            self.district = "Accra Central"
            self.risk_score = 50
            self.risk_category = "MODERATE"
            self.risk_color = "#ffaa00"
            self.affected_communities = []
            self.shelter_names = []
            self.shelters_available = 3
            self.verified_reports = 0
            self.district_count = TRACKED_DISTRICT_COUNT
            self.active_flood_zones = None
            self.active_flood_zone_districts = []

    map_state = MapState()
    map_state.lat = getattr(state, "lat", 5.560)
    map_state.lon = getattr(state, "lon", -0.210)
    map_state.district = getattr(state, "district", "Accra Central")
    map_state.risk_score = getattr(state, "risk_score", 50)
    map_state.risk_category = getattr(state, "risk_category", "MODERATE")
    map_state.risk_color = getattr(state, "risk_color", "#ffaa00")
    # Real per-district data (see fetch_situation_state) - the map used to
    # plot a fixed Alajo/Kaneshie/Circle/Nima/Mamobi list and 3 fixed
    # Accra shelter names no matter which district was selected, which
    # broke (showed the wrong city's places) the moment anyone changed
    # the district dropdown - one of the first things a reviewer tries.
    map_state.affected_communities = getattr(state, "affected_communities", [])
    map_state.shelter_names = getattr(state, "shelter_names", [])
    # These two were missing entirely until now - situation_map.py's own
    # stat cards read state.shelters_available/verified_reports directly
    # (no getattr fallback there), so passing this stripped-down MapState
    # instead of the real state raised an AttributeError that its own
    # try/except silently swallowed into "Map temporarily unavailable",
    # falling back to a hardcoded, non-district-aware community table.
    map_state.shelters_available = getattr(state, "shelters_available", 3)
    map_state.verified_reports = getattr(state, "verified_reports", 0)
    # Real, from GET /national/summary (river-discharge-based) - if that
    # call failed, active_flood_zones stays None and the map shows a dash.
    if "error" not in national:
        map_state.district_count = national.get(
            "district_count", TRACKED_DISTRICT_COUNT
        )
        map_state.active_flood_zones = national.get("active_flood_zones")
        map_state.active_flood_zone_districts = national.get(
            "active_flood_zone_districts", []
        )

    # Render the actual map. render_situation_map() already renders its own
    # Districts Monitored / Active Flood Zones / Shelters Available /
    # Verified Reports row (with the real verified_reports/shelters_available
    # values via map_state above) plus its own "click on markers" caption -
    # there used to be a second, entirely separate render_quick_stats() call
    # here duplicating the exact same four stats with hardcoded values
    # (Verified Reports always "4"), which just fell out of sync with the
    # real row above it once that one started showing real data.
    try:
        render_situation_map(map_state)
    except Exception as e:
        st.error(f"❌ Map error: {str(e)}")
        render_map_fallback(map_state)

    st.divider()


def render_evidence_panel(state):
    """QUESTION 3: Why does the AI believe this? - VISUAL VERSION"""
    st.markdown("## 🔬 Evidence & Confidence")
    st.caption("*Why does the AI believe this is happening?*")

    # Each row: how strongly this source points to flooding (bar, coloured
    # on the same scale as the risk tiers), what it actually read, and how
    # far the source itself can be trusted. The old star ratings were
    # three stars even at 0 mm and 0 reports, so they said nothing.
    has_river = state.river_level_m is not None
    has_soil = bool(state.soil_moisture_available)
    has_sat = state.satellite_source == "Sentinel-1 SAR"
    reports = int(state.total_reports or 0)
    verified = int(getattr(state, "verified_reports", 0) or 0)

    evidence_items = [
        {
            "name": "Rainfall",
            "score": min(100, state.rainfall_mm * 1.2),
            "reading": (
                f"{state.rainfall_mm:.0f} mm in the next 24 h"
                if state.forecast_source not in ("fallback", "unknown")
                else f"{state.rainfall_mm:.0f} mm (seasonal estimate - forecast offline)"
            ),
            "confidence": state.evidence_rainfall_confidence,
        },
        {
            # Real DAHITI altimetry exists only for Tamale's river today.
            "name": "River level",
            "score": min(100, (state.river_level_m / 3) * 100) if has_river else 0,
            "reading": (
                f"{state.river_level_m:.1f} m above typical low"
                if has_river
                else "No river gauge within reach of this district"
            ),
            "confidence": state.evidence_river_confidence if has_river else 0,
        },
        {
            "name": "Soil saturation",
            "score": state.soil_saturation_percent if has_soil else 0,
            "reading": (
                f"{state.soil_saturation_percent:.0f}% saturated (NASA SMAP)"
                if has_soil
                else "No satellite soil reading"
            ),
            "confidence": state.evidence_soil_confidence if has_soil else 0,
        },
        {
            "name": "Satellite flood mapping",
            "score": min(100, state.satellite_flood_extent_km2 * 10) if has_sat else 0,
            "reading": (
                (
                    f"Standing water detected: {state.satellite_flood_extent_km2:.1f} km²"
                    if state.satellite_water_detected
                    else "No standing water detected (Sentinel-1 radar)"
                )
                if has_sat
                else "No recent Sentinel-1 image"
            ),
            "confidence": state.evidence_satellite_confidence if has_sat else 0,
        },
        {
            "name": "Citizen reports",
            "score": min(100, reports * 10),
            "reading": (
                f"{reports} report{'' if reports == 1 else 's'} on record, "
                f"{verified} verified"
                if reports
                else "No reports on record"
            ),
            "confidence": state.evidence_citizen_confidence,
        },
    ]

    col1, col2 = st.columns(2)
    with col1:
        render_evidence_confidence(evidence_items[:3])
    with col2:
        render_evidence_confidence(evidence_items[3:])
    # The confidence / pathways / sources tiles and the explanation
    # sentence already sit in the Executive Summary; they were repeated
    # here word for word.
    st.caption(
        "Bar: how strongly the source points to flooding. "
        "Source confidence: how far that source can be trusted here."
    )

    st.divider()


def render_impact_panel(state, district_data):
    """QUESTION 4: Who is affected? - VISUAL VERSION WITH FALLBACK DATA"""
    st.markdown("## 👥 Impact Assessment")
    st.caption("*Who is affected and how?*")

    # Fallback only when /situation sent no impact estimate at all - a real
    # estimate of 0 exposed (risk score 0 on a dry day) is shown as 0.
    population_exposed = getattr(state, "population_exposed", 0)
    if not getattr(state, "impact_available", False):
        st.warning(
            "⚠️ The platform's real impact estimate is unavailable right now "
            "(API unreachable or returned no data for this district), so "
            "every figure below is a formula-based illustrative estimate "
            "(population × rainfall% × fixed ratios), not the platform's "
            "real impact calculation. Do not use these numbers for real "
            "operational decisions until this banner clears."
        )
        fallback = get_fallback_data(
            district=getattr(state, "district", "Accra Central"),
            rainfall_mm=getattr(state, "rainfall_mm", 75),
        )
        population_exposed = fallback["population_exposed"]
        children_exposed = fallback["children_exposed"]
        elderly_exposed = fallback["elderly_exposed"]
        households_affected = fallback["households_affected"]
        schools_exposed = fallback["schools_exposed"]
        hospitals_exposed = fallback["hospitals_exposed"]
        markets_exposed = fallback["markets_exposed"]
        power_substations = fallback["power_substations_affected"]
        residential_loss = fallback["residential_loss_ghs"]
        infrastructure_loss = fallback["infrastructure_loss_ghs"]
        agricultural_loss = fallback["agricultural_loss_ghs"]
        total_loss = fallback["total_loss_ghs"]
        soil_saturation = fallback["soil_saturation_percent"]
        river_level = fallback["river_level_m"]
    else:
        children_exposed = getattr(state, "children_exposed", 0)
        elderly_exposed = getattr(state, "elderly_exposed", 0)
        households_affected = getattr(state, "households_affected", 0)
        schools_exposed = getattr(state, "schools_exposed", 0)
        hospitals_exposed = getattr(state, "hospitals_exposed", 0)
        markets_exposed = getattr(state, "markets_exposed", 0)
        power_substations = getattr(state, "power_substations_affected", 0)
        residential_loss = getattr(state, "residential_loss_ghs", 0)
        infrastructure_loss = getattr(state, "infrastructure_loss_ghs", 0)
        agricultural_loss = getattr(state, "agricultural_loss_ghs", 0)
        total_loss = getattr(state, "total_loss_ghs", 0)
        # 0 (not the possibly-stale default) when real NASA SMAP data
        # is unavailable - render_visual_metric_card divides by
        # max_value and would crash on None, and showing the stale
        # default number would misrepresent it as a current reading.
        soil_saturation = (
            getattr(state, "soil_saturation_percent", 0)
            if getattr(state, "soil_moisture_available", True)
            else 0
        )
        # river_level_m is None for 8 of the 9 tracked districts (real
        # DAHITI coverage exists only for Tamale) - getattr's default only
        # applies when the attribute is missing, not when its value is
        # None, so this stays None here rather than silently becoming 0.
        river_level = getattr(state, "river_level_m", None)

    quiet = getattr(state, "risk_category", "LOW") in _QUIET_TIERS
    if quiet:
        # A row of 0s (people, schools, GH₵) read as missing data; and a
        # non-zero "population at risk" beside a green LOW badge sent two
        # opposite messages. At LOW the estimator's own advice is "normal
        # activities", so say that plainly.
        st.success(
            "Risk is LOW: no flood impact is expected. Estimates of people, "
            "buildings and cost appear here once risk reaches MODERATE."
        )
    else:
        _render_impact_figures(
            population_exposed, children_exposed, elderly_exposed,
            households_affected, schools_exposed, hospitals_exposed,
            markets_exposed, power_substations, residential_loss,
            infrastructure_loss, agricultural_loss, total_loss,
        )

    _render_environment(state, soil_saturation, river_level)

    affected = district_data.get("affected_communities", [])
    if affected:
        if quiet:
            st.markdown("### 🏘️ Communities Monitored")
            status_label = "Monitored"
        else:
            st.markdown("### 🏘️ Communities at Risk")
            status_label = "At risk"
        render_affected_communities(
            affected[:5],
            risk_color=getattr(state, "risk_color", None),
            risk_emoji=getattr(state, "risk_emoji", "📍"),
            status_label=status_label,
        )

    st.divider()


def _render_impact_figures(
    population_exposed, children_exposed, elderly_exposed, households_affected,
    schools_exposed, hospitals_exposed, markets_exposed, power_substations,
    residential_loss, infrastructure_loss, agricultural_loss, total_loss,
):
    render_population_visual(
        total=population_exposed,
        children=children_exposed,
        elderly=elderly_exposed,
        households=households_affected,
    )

    st.markdown("### 🏗️ Infrastructure")
    render_quick_stats(
        [
            {
                "label": "Schools",
                "value": schools_exposed,
                "emoji": "🏫",
                "color": "#4299e1",
            },
            {
                "label": "Hospitals",
                "value": hospitals_exposed,
                "emoji": "🏥",
                "color": "#e53e3e",
            },
            {
                "label": "Markets",
                "value": markets_exposed,
                "emoji": "🏪",
                "color": "#ed8936",
            },
            {
                "label": "Power Substations",
                "value": power_substations,
                "emoji": "⚡",
                "color": "#9f7aea",
            },
        ],
        columns=4,
    )

    # Economy - Visual economic impact
    render_economic_impact(
        residential=residential_loss,
        infrastructure=infrastructure_loss,
        total=total_loss,
        agriculture=agricultural_loss,
    )



def _render_environment(state, soil_saturation, river_level):
    st.markdown("### 🌍 Environment")
    col1, col2 = st.columns(2)
    with col1:
        render_visual_metric_card(
            value=soil_saturation,
            label="Soil Saturation",
            emoji="💧",
            color="#38a169",
            max_value=100,
            subtitle=(
                "Current saturation level (NASA SMAP)"
                if getattr(state, "soil_moisture_available", True)
                else "No real SMAP reading available"
            ),
        )
    with col2:
        if river_level is None:
            # A "0" here read as a real reading of an empty river.
            st.caption("River level: no gauge or satellite reading for this district.")
        else:
            render_visual_metric_card(
                value=river_level,
                label="River Level",
                emoji="🌊",
                color="#4299e1",
                max_value=3.0,
                subtitle=f"{river_level:.1f}m above typical low",
            )


def render_operations_panel(state, district_data):
    """QUESTION 5: What can responders use?

    Shows only what is real. Rescue boats, ambulances, pumps, teams,
    shelter occupancy and drive times used to be fixed placeholder numbers
    ("5 ambulances - Deployed" on a dry day). A caption said so, but an
    operations screen is read at a glance, and a made-up count can be
    acted on. They come back when a real inventory is connected."""
    st.markdown("## 🚗 Operations")
    st.caption("*What can responders use?*")

    district = state.district
    names = list(state.shelter_names or [])[:5]
    if names:
        st.markdown("**Candidate shelters**")
        render_affected_communities(
            names,
            risk_color="#4299e1",
            risk_emoji="🏫",
            status_label="capacity not known",
        )
        st.caption(
            f"Named public buildings in {district} from OpenStreetMap. NADMO "
            "designates shelters during an emergency; none of these is "
            "confirmed."
        )
    else:
        st.caption(f"No candidate shelters on record for {district}.")

    st.info(
        "Not connected yet: shelter capacity, rescue resources (boats, "
        "ambulances, pumps, teams) and evacuation routes. These need "
        "NADMO's own inventory, so this panel shows none rather than "
        "estimates."
    )

    st.divider()


# Purely presentational (which icon to show for a given action type) -
# not a data claim, so it stays in the frontend even though the action
# itself now comes from the backend.
_ACTION_ICON_BY_TYPE = {
    "EVACUATE_ALL": "🚨",
    "EVACUATE_VULNERABLE": "🚨",
    "PREPARE": "⚠️",
    "MONITOR": "📢",
}


def render_ai_decision_center(state):
    """QUESTION 6: What should we do? - VISUAL VERSION.

    Calls the backend's POST /decision/card (src/api/routes/decision_card.py)
    - the single source of truth for action/priority/confidence/evidence/
    data_gaps - instead of recomputing any of it here. This function used
    to independently reimplement the same evidence-gathering and
    confidence-scoring logic the backend now owns, which is exactly the
    two-implementations-of-one-fact drift risk this platform has hit and
    fixed repeatedly elsewhere (risk tier thresholds, lead time tables,
    district lists). This is now purely a renderer: formatting choices
    (which icon, how to phrase a hint-count as a display string) stay
    here; every actual claim, number, and confidence value comes from
    the response."""
    st.markdown("## 🎯 AI Decision Center")
    st.caption("*What actions should we take and why?*")

    card = call_api(
        "/decision/card",
        "POST",
        {"location": state.district, "precipitation": state.rainfall_mm},
    )
    if "error" in card or "action" not in card:
        st.error(
            f"Could not reach the AI Decision Engine: {card.get('error', 'unknown error')}"
        )
        st.divider()
        return

    tier = card["risk_tier"]
    style = get_risk_tier_style(tier=tier)
    urgency_color = style["color"]
    action_icon = _ACTION_ICON_BY_TYPE.get(card["action"]["type"], "🎯")

    col1, col2 = st.columns([2, 1])

    with col1:
        st.markdown(
            f"""
        <div style="
            background: #161616;
            padding: 16px 20px;
            border-radius: 10px;
            box-shadow: 0 0 0 1px rgba(255,255,255,0.08);
            border-left: 6px solid {urgency_color};
        ">
            <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 8px;">
                <span style="font-size: 20px;">{style["emoji"]}</span>
                <span style="font-weight: 600; color: {urgency_color}; font-size: 14px;">
                    {tier}
                </span>
            </div>
            <h2 style="font-size: 22px; margin: 0 0 12px 0;">{action_icon} {card["action"]["label"]}</h2>
        </div>
        """,
            unsafe_allow_html=True,
        )

        # Confidence bar - basis shown alongside so the number is
        # explainable (what raised/held it) rather than a bare percentage.
        confidence = card["confidence"]["value"]
        st.progress(confidence / 100, text=f"Confidence: {confidence}%")
        st.caption(f"Based on: {' • '.join(card['confidence']['basis'])}")

        # fused_risk_score is a real, independent noisy-OR combination
        # of rainfall (pluvial) and river/dam (fluvial) pathways
        # (src/models/multi_source_confidence.py) - score above is
        # rainfall-only. When fused_risk_score is meaningfully higher,
        # a real threat (almost always a dam/river one, since that's
        # the only other pathway that can outrun rainfall) is active
        # that the rainfall-only tier above cannot see on its own -
        # exactly the "dam overflow floods a district with no rain"
        # case this platform must never leave silent.
        fused_score = card.get("fused_risk_score")
        if fused_score is not None and fused_score > card.get("score", 0) + 10:
            st.warning(
                f"⚠️ **Independent pathway check**: {card.get('risk_attribution', '')} "
                f"Fused risk is **{card.get('fused_risk_tier', '?')}** "
                f"({fused_score:.0f}/100) even though rainfall alone is only {tier}."
            )
        elif card.get("risk_attribution"):
            st.caption(f"🔎 {card['risk_attribution']}")

        st.markdown("**Why?**")
        # `reason` is a single real, period-joined sentence from the
        # backend - split purely for bullet-point display, never
        # reinterpreted or added to.
        for part in [p.strip() for p in card["reason"].split(". ") if p.strip()]:
            st.markdown(f"• {part.rstrip('.')}.")

        # What the platform explicitly does NOT know for this district -
        # e.g. Bagre Dam's unresolved cross-border notification gap for
        # Tamale - shown so a gap reads as a disclosed unknown, not
        # silence that could be mistaken for "no dam risk here".
        if card["data_gaps"]:
            st.markdown("**⚠️ Data Gaps**")
            for gap in card["data_gaps"]:
                st.caption(f"• {gap}")

    with col2:
        st.markdown("**Expected Impact**")
        if tier in _QUIET_TIERS:
            # The backend still prices routine monitoring of every
            # district (GH₵ 5.0K "Monitor 9 districts"), which read as a
            # cost of this situation. Nothing is expected at LOW.
            st.caption("None expected at LOW risk.")
            st.divider()
            return
        impact = card["expected_impact"]
        population = impact.get("population_exposed") or 0
        cost = impact.get("estimated_cost_ghs") or 0
        # Which verb/scope to show is a phrasing choice, not a data claim
        # (the underlying population/cost numbers are all real, from the
        # response) - LOW tier describes routine district monitoring
        # rather than a specific population count, matching this app's
        # tier semantics elsewhere (src/exposure/impact_estimator.py's
        # own LOW/VERY_LOW "MONITOR CONDITIONS"/"NORMAL ACTIVITIES").
        if tier == "MODERATE":
            detail = f"Alert {population:,} people"
        else:
            detail = f"Protect {population:,} people"
        render_impact_card(
            value=cost,
            label="Estimated Cost",
            emoji="💰",
            color="#ed8936",
            detail=detail,
        )

        lead_time_hours = card.get("time_window_hours")
        if not lead_time_hours:
            time_window = "Ongoing"
        elif lead_time_hours <= 1:
            time_window = "Immediately"
        else:
            time_window = f"Within {lead_time_hours} hours"
        st.caption(f"⏱️ Time Window: {time_window}")

    st.divider()


def render_risk_timeline(state):
    """QUESTION 7: What happens next? - VISUAL VERSION"""
    st.markdown("## ⏰ Risk Timeline")
    st.caption("*What is expected to happen in the next 24 hours?*")

    current_risk = state.risk_score

    # state.risk_timeline (from /situation, src/api/routes/situation.py) is
    # a real forecast-driven timeline using actual Open-Meteo rainfall
    # forecasts, scored through the same calculate_score() as everywhere
    # else. Falls back to the old synthetic +15/+10/+5 offset (which had
    # no forecast data behind it at all) only if /situation wasn't called
    # or the forecast fetch failed.
    if state.risk_timeline:
        hours = [point["hour"] for point in state.risk_timeline]
        risks = [point["score"] for point in state.risk_timeline]
    else:
        hours = ["Now", "6h", "12h", "18h", "24h"]
        risks = [
            current_risk,
            min(100, current_risk + 15),
            min(100, current_risk + 10),
            min(100, current_risk + 5),
            min(100, current_risk),
        ]
        # This shape is a fixed +15/+10/+5/+0 offset off whatever
        # current_risk happens to be - not a forecast, and identical for
        # any two districts that happen to share a current score. Nothing
        # previously told the viewer this differs from the real
        # forecast-driven timeline above, which most requests actually
        # get from /situation.
        st.caption(
            "⚠️ Showing an illustrative estimate, not a real forecast - "
            "the live forecast data wasn't available for this request."
        )

    render_risk_timeline_visual(hours, risks, current_risk)

    # Summary metrics
    peak_risk = max(risks)
    peak_hour = hours[risks.index(peak_risk)]

    # st.metric draws a green up-arrow for any delta string, so "Stable"
    # used to appear as a rise. Only pass a delta when there is one, and
    # colour a rise in risk red (delta_color="inverse").
    rising = peak_risk > current_risk
    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric(
            "Peak Risk",
            f"{peak_risk:.0f}/100",
            delta=f"+{peak_risk - current_risk:.0f}" if rising else None,
            delta_color="inverse",
        )
    with col2:
        st.metric("Peak Time", peak_hour if rising else "Now")
    with col3:
        st.metric("Trend", "Rising" if rising else "Steady")

    st.divider()


def render_risk_history_chart(state):
    """Real recorded risk history (GET /v1/districts/{district}/risk/
    history, src/api/v1/risk_history.py) - a genuinely new capability,
    distinct from render_risk_timeline above: that panel projects what
    the score is EXPECTED to do over the next 24h; this one shows what
    it ACTUALLY was, recorded by the scheduled automated assessment
    (scripts/automated_risk_assessment.py, every 3 hours) - past fact
    vs. future projection, not two views of the same thing."""
    st.markdown("## 📊 Risk History (Recorded)")
    st.caption("*What has actually been recorded for this district over time?*")

    history = call_api(f"/v1/districts/{state.district}/risk/history", "GET")
    if "error" in history:
        st.caption(f"⚠️ Could not reach risk history: {history['error']}")
        st.divider()
        return

    points = history.get("history", [])
    if not points:
        st.info(
            "No recorded history yet for this district - snapshots are "
            "taken automatically every 3 hours by the scheduled risk "
            "assessment job. Check back after it next runs."
        )
        st.divider()
        return

    import plotly.graph_objects as go

    timestamps = [p["recorded_at"] for p in points]
    scores = [p["score"] for p in points]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=timestamps,
            y=scores,
            mode="lines+markers",
            # Was #0f3460 (dark navy), close to invisible on the dark theme.
            line=dict(color="#6cb6ff", width=2),
            name="Risk score",
        )
    )
    # Same 30/50/70/85 tier thresholds used everywhere else
    # (src/alerts/formatter.py:get_risk_tier) - not a separate scale.
    for threshold, label, color in (
        (85, "EXTREME", "#cc0000"),
        (70, "CRITICAL", "#ff0000"),
        (50, "HIGH", "#ff6600"),
        (30, "MODERATE", "#ffaa00"),
    ):
        fig.add_hline(
            y=threshold, line_dash="dash", line_color=color, annotation_text=label
        )
    fig.update_layout(
        height=280,
        yaxis_range=[0, 100],
        yaxis_title="Risk score (0-100, not a probability)",
        xaxis_title="Recorded at",
        margin=dict(l=10, r=10, t=10, b=10),
    )
    st.plotly_chart(fig, use_container_width=True)
    st.caption(f"{len(points)} recorded snapshot(s) shown")

    st.divider()


def render_ai_copilot(state):
    """AI Copilot - Answer any question."""
    st.markdown("## 🤖 AI Copilot")
    st.caption("*Ask any question about the situation*")

    col1, col2, col3, col4 = st.columns(4)
    questions = [
        "What is the current risk here and why?",
        "Which districts have the highest recorded risk?",
        "What does the 24-hour forecast show?",
        "Which data sources are unavailable now?",
    ]
    for i, question in enumerate(questions):
        with [col1, col2, col3, col4][i]:
            if st.button(question, key=f"copilot_{i}"):
                st.session_state["copilot_query"] = question

    query = st.chat_input(
        "Ask CivicFlood AI about flood risks, evacuation, or safety..."
    )
    if query:
        st.session_state["copilot_query"] = query

    if "copilot_query" in st.session_state:
        # Popped (not just read) so a real, paid LLM call fires exactly
        # once per question - previously this branch just re-formatted a
        # static string, so re-running it on every unrelated Streamlit
        # rerun (e.g. a slider drag elsewhere on the page) was free; now
        # it's a live call to POST /v1/copilot/ask, so it must not
        # re-fire on reruns that aren't a new question.
        query = st.session_state.pop("copilot_query")
        with st.spinner("Checking the platform's live data..."):
            result = call_api(
                "/v1/copilot/ask",
                "POST",
                {"question": query, "district": state.district},
                timeout=60,
            )

        if "error" in result:
            # Previously dumped the raw backend response text verbatim
            # (e.g. a literal {"detail":"Invalid API key"} JSON blob) into
            # the visible error message - not a great stakeholder-facing
            # failure mode. Give a clean, specific message for the auth
            # case (the one most likely to actually occur, given POST
            # /v1/copilot/ask requires the same NFCC_API_KEY as the rest
            # of the platform) and a generic one otherwise.
            status_code = result.get("status_code")
            if status_code in (401, 403):
                st.error(
                    "The AI Copilot couldn't authenticate with the platform "
                    "(the API key isn't set correctly for this app). This "
                    "is a configuration issue, not a data issue."
                )
            else:
                st.error(
                    "The AI Copilot couldn't reach the platform's live data "
                    "right now. Try again in a moment."
                )
        else:
            st.info(result.get("answer", "No answer returned."))
            tool_calls = result.get("tool_calls", [])
            if tool_calls:
                with st.expander(f"🔎 Evidence used - {len(tool_calls)} live platform call(s)"):
                    for call in tool_calls:
                        st.code(f"{call['tool']}({call['input']})", language="text")


# ============================================================
# MAIN APPLICATION
# ============================================================


def apply_confidence_to_state(state, confidence_data) -> None:
    """Maps GET /v1/districts/{district}/evidence's real confidence
    block (src/models/multi_source_confidence.py) onto a DashboardState
    in place - pulled out of fetch_situation_state so this mapping is
    testable without a Streamlit runtime. Leaves state untouched (its
    dataclass defaults stand) if the call failed or returned no
    confidence block, rather than crashing the whole page render."""
    if not isinstance(confidence_data, dict):
        return
    confidence_block = confidence_data.get("confidence")
    if not confidence_block:
        return
    state.risk_confidence = confidence_block["value"] / 100.0
    state.evidence_overall_confidence = confidence_block["value"]
    state.confidence_explanation = confidence_block["explanation"]
    state.confidence_degraded = confidence_block["degraded"]
    # Real counts from the evidence fusion, replacing constants (92%, 6)
    # that were shown as live figures.
    basis = confidence_block.get("basis") or []
    state.active_sources_count = sum(
        1 for b in basis if b.endswith(" available") and "unavailable" not in b
    )
    state.data_quality_score = confidence_block.get("coverage", 0.0)


def fetch_situation_state(district: str, rainfall_mm: float):
    """Real fetch-and-build-state logic, shared by the full detailed
    dashboard (render_situation) and the compact broadcast view
    (render_broadcast_view) - both show the real system's real response
    to (district, rainfall_mm), just laid out differently. Returns
    (state, district_data)."""
    district_data = get_district_data(district)

    api_payload = {
        "location": district,
        "precipitation": rainfall_mm,
        "lat": district_data.get("lat", 5.560),
        "lon": district_data.get("lon", -0.210),
        "population": district_data.get("population", 100000),
        "elevation": district_data.get("elevation", 10),
        "region": district_data.get("region", "Greater Accra"),
    }

    with st.spinner("🔄 Analyzing flood risk..."):
        # /situation (src/api/routes/situation.py) computes the same
        # score/risk_tier /score does, plus real hydrology evidence,
        # population/infrastructure impact estimates, and community report
        # counts in one call - /score alone left every non-header field
        # (population, schools, evidence readings, lead time, reports) on
        # static demo defaults, since it never returned any of them.
        api_data = call_api("/situation", "POST", api_payload)

    state = create_state_from_api(api_data)

    # Real per-source evidence confidence, replacing 3 of DashboardState's
    # 5 fixed priors (85/78/72/80/65 - previously disclosed only in a code
    # comment, never varying regardless of input). River/soil confidence
    # already correctly zero out at render time when no real gauge/SMAP
    # reading exists for this district (render_evidence_panel) - rainfall,
    # satellite, and citizen confidence never varied at all before this:
    state.evidence_rainfall_confidence = (
        85.0 if state.forecast_source == "open-meteo" else 35.0
    )
    state.evidence_satellite_confidence = (
        80.0 if state.satellite_source == "Sentinel-1 SAR" else 30.0
    )
    # Scales with real citizen-report volume instead of a flat number - no
    # reporting channel has meaningful real traffic yet, so this is
    # honestly low most of the time today rather than a static 65
    # regardless of whether any report exists. Exponential-approach curve
    # (not linear with an arbitrary floor, an earlier version of this
    # line) for two reasons: diminishing returns are more realistic (the
    # difference between 0 and 1 corroborating reports should matter far
    # more than between 8 and 9), and zero reports genuinely means zero
    # corroborating evidence from this pathway - the same "no real signal,
    # so no floor to invent" treatment already applied to river/soil
    # confidence when their real data sources are unavailable, rather
    # than assuming a baseline of trust with nothing behind it.
    state.evidence_citizen_confidence = round(
        65.0 * (1 - math.exp(-state.total_reports / 3.0)), 1
    )

    state.district = district
    state.rainfall_mm = rainfall_mm
    state.population = district_data.get("population", 187928)
    state.region = district_data.get("region", "Greater Accra")
    state.lat = district_data.get("lat", 5.560)
    state.lon = district_data.get("lon", -0.210)
    state.elevation_m = district_data.get("elevation", 10)
    state.area_km2 = district_data.get("area_km2", 45.5)
    state.api_connected = "error" not in api_data
    # Real per-district community names (src/exposure/community_names.py,
    # mirrored client-side in get_district_data) - this field existed on
    # DashboardState already but nothing ever assigned it, so every
    # consumer either fell back to state.district alone or (the National
    # Flood Map) used a hardcoded Accra-only list regardless of the
    # selected district. See render_situation_map's own fix for why this
    # matters.
    state.affected_communities = district_data.get("affected_communities", [])

    # Real multi-source fusion confidence (src/models/multi_source_
    # confidence.py) - replaces the fixed 0.80 DashboardState default,
    # which no code path ever overwrote before this. /situation doesn't
    # carry a confidence field, so this is a second, real call rather
    # than something derivable from api_data above.
    #
    # Only applied when /situation itself succeeded: GET .../evidence
    # requires no API key (an intentionally-open read), while POST
    # /situation does - so during an auth misconfiguration or partial
    # outage, this call can succeed independently and produce a real
    # confidence figure describing evidence for a risk_score that is
    # actually the DashboardState fallback default, not real data. That
    # combination (a genuine "Confidence: 74%" next to a fake "50%
    # MODERATE") is more actively misleading than either failing
    # visibly together, so confidence is left at its own honest fallback
    # whenever the primary situation call didn't succeed.
    if state.api_connected:
        confidence_data = call_api(
            f"/v1/districts/{district}/evidence?precipitation_mm={rainfall_mm}", "GET"
        )
        apply_confidence_to_state(state, confidence_data)

    if state.lead_time_hours == 0:
        tier = tier_from_score(state.risk_score)
        if tier in ("EXTREME", "CRITICAL"):
            state.lead_time_hours = 2
            state.lead_time_action = "IMMEDIATE EVACUATION"
        elif tier == "HIGH":
            state.lead_time_hours = 6
            state.lead_time_action = "PREPARE TO EVACUATE"
        elif tier == "MODERATE":
            state.lead_time_hours = 24
            state.lead_time_action = "MONITOR CONDITIONS"
        else:
            state.lead_time_hours = 72
            state.lead_time_action = "STAY INFORMED"

    return state, district_data


def render_situation(
    district: str, rainfall_mm: float, stage_label: str = None, show_copilot: bool = True
):
    """Fetch the real situation for (district, rainfall_mm) and render the
    full, detailed dashboard for it - every panel, meant for an operator
    who needs to scroll through and inspect everything. See
    render_broadcast_view for the compact single-screen alternative used
    by demo mode.

    show_copilot=False skips the AI Copilot panel (its button/chat_input
    widgets have fixed keys, so calling it more than once in a single
    script run - which the demo loop does, one call per stage - would
    raise a duplicate-widget-key error; it also doesn't make sense to
    show an input box mid-auto-play anyway)."""
    state, district_data = fetch_situation_state(district, rainfall_mm)

    if stage_label:
        st.markdown(
            f"<div style='background:#111827;color:#fff;padding:10px 20px;"
            f"border-radius:8px;text-align:center;font-size:18px;"
            f"font-weight:700;letter-spacing:1px;margin-bottom:16px;'>"
            f"🎬 {stage_label}</div>",
            unsafe_allow_html=True,
        )

    render_header(state)
    render_executive_summary(state)
    render_national_map(state)
    render_evidence_panel(state)
    render_impact_panel(state, district_data)

    col1, col2 = st.columns(2)
    with col1:
        render_operations_panel(state, district_data)
    with col2:
        render_ai_decision_center(state)

    render_risk_timeline(state)
    render_risk_history_chart(state)
    if show_copilot:
        render_ai_copilot(state)

    st.divider()
    st.caption(
        f"🌊 CivicFlood AI • NFCC Platform • {_sources_phrase(state.active_sources_count)} "
        f"• updated {state.timestamp[:16].replace('T', ' ')} UTC"
    )


def render_broadcast_view(district: str, rainfall_mm: float, stage_label: str) -> str:
    """Compact, single-screen 'TV broadcast' view for demo mode - one
    dominant risk indicator, a handful of key numbers, no scrolling.

    render_situation (the full dashboard) repeated every single detailed
    panel per stage, which was exactly as long and scroll-heavy during
    the demo as normal manual mode - the opposite of a quick, glanceable
    presentation for a 5-minute stakeholder briefing. This shows the same
    real fetch_situation_state() data, just as one condensed screen
    instead of the full operational console.

    Returns "advance" (safe for the caller's auto-advance timer to keep
    running) or "paused" (an exercise alert was just queued and is
    awaiting an operator's Approve/Dismiss click - see the block below)."""
    state, _ = fetch_situation_state(district, rainfall_mm)
    summary, color, recommendation = SITUATION_BY_TIER.get(
        state.risk_category, SITUATION_BY_TIER["MODERATE"]
    )
    style = get_risk_tier_style(tier=state.risk_category)

    # Real peak risk in the next 24h, from the forecast-driven risk
    # timeline (src/api/routes/situation.py) - not a synthetic estimate.
    peak_score = (
        max(p["score"] for p in state.risk_timeline)
        if state.risk_timeline
        else state.risk_score
    )

    st.markdown(
        f"<div style='background:#111827;color:#fff;padding:10px 24px;"
        f"border-radius:8px;display:flex;justify-content:space-between;"
        f"align-items:center;margin-bottom:16px;'>"
        f"<span style='font-size:18px;font-weight:700;letter-spacing:1px;'>"
        f"🎬 {stage_label}</span>"
        f"<span style='font-size:14px;color:#9ca3af;'>{district} • "
        f"{datetime.now().strftime('%H:%M:%S UTC')}</span>"
        f"</div>",
        unsafe_allow_html=True,
    )

    # The demo's rainfall is a scenario, so the banner shows that
    # scenario. It used to show today's real sky ("Clear sky, 31°C")
    # above an EXTREME flood screen. Real weather stays as a small note.
    rain_icon = "🌧️" if rainfall_mm >= 10 else ("🌦️" if rainfall_mm > 0 else "☀️")
    real_weather = (
        f"Actual weather now: {state.weather_description}, {state.temperature_c:.0f}°C"
        if state.temperature_c is not None
        else ""
    )
    st.markdown(
        f"<div style='background:#1f2937;color:#fff;padding:20px 24px;"
        f"border-radius:16px;text-align:center;margin-bottom:12px;"
        f"display:flex;align-items:center;justify-content:center;gap:24px;'>"
        f"<span style='font-size:64px;line-height:1;'>{rain_icon}</span>"
        f"<div style='text-align:left;'>"
        f"<div style='font-size:36px;font-weight:800;line-height:1.1;'>"
        f"{rainfall_mm:.0f} mm of rain in 24 h</div>"
        f"<div style='font-size:18px;color:#d1d5db;'>Simulated scenario. "
        f"{real_weather}</div>"
        f"</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    st.markdown(
        f"<div style='background:{style['color']};color:#fff;"
        f"padding:36px 24px;border-radius:16px;text-align:center;"
        f"margin-bottom:20px;'>"
        f"<div style='font-size:72px;line-height:1;'>{style['emoji']}</div>"
        f"<div style='font-size:64px;font-weight:800;line-height:1.1;'>"
        f"{state.risk_score:.0f}/100</div>"
        f"<div style='font-size:28px;font-weight:700;letter-spacing:2px;'>"
        f"{state.risk_category}</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    quiet = state.risk_category in _QUIET_TIERS
    lead_value, _ = _lead_time_display(state.risk_category, state.lead_time_hours)
    render_quick_stats(
        [
            {
                "label": "Population at Risk",
                "value": "—" if quiet else state.population_exposed,
                "emoji": "👥",
                "color": style["color"],
                "subtitle": "none at LOW risk" if quiet else "",
            },
            {
                "label": "Lead Time",
                "value": lead_value if lead_value == "—" else f"{lead_value}h",
                "emoji": "⏰",
                "color": style["color"],
            },
            {
                "label": "Peak Risk (24h)",
                "value": f"{peak_score:.0f}/100",
                "emoji": "📈",
                "color": style["color"],
            },
            {
                "label": "Confidence",
                "value": f"{state.risk_confidence * 100:.0f}%",
                "emoji": "🎯",
                "color": style["color"],
            },
        ],
        columns=4,
    )
    if state.confidence_explanation:
        st.caption(f"💡 {state.confidence_explanation}")

    st.markdown(
        f"<div style='background:#161616;padding:16px 20px;"
        f"border-radius:8px;border-left:6px solid {color};"
        f"margin-top:16px;font-size:16px;'>"
        f"<strong>{summary}</strong><br>"
        f"<span style='font-size:14px;'>Recommended: {recommendation}</span>"
        f"</div>",
        unsafe_allow_html=True,
    )

    # Three real readings driving the score - condensed to one line, not
    # the full 5-item Evidence & Confidence panel.
    sat_note = (
        "🛰️ Water detected"
        if state.satellite_water_detected
        else "🛰️ No water detected"
    )
    river_note = (
        f"🌊 River: {state.river_level_m:.1f}m above typical low"
        if state.river_level_m is not None
        else "🌊 River: no real gauge nearby"
    )
    soil_note = (
        f"💧 Soil saturation: {state.soil_saturation_percent:.0f}%"
        if getattr(state, "soil_moisture_available", True)
        else "💧 Soil saturation: no real SMAP reading"
    )
    st.caption(
        f"🌧️ Rainfall: {state.rainfall_mm:.0f}mm  •  "
        f"{river_note}  •  "
        f"{soil_note}  •  "
        f"{sat_note} ({state.satellite_source})"
    )

    # Stitches the auto-play narrative into the real human-review
    # workflow instead of stopping at "here's a recommendation" - the
    # auto-play demo and the Alert Review Queue used to be two
    # disconnected sidebar toggles (turning Review Queue mode on killed
    # any in-progress demo), so a presenter had to break the narrative
    # and switch modes to show operator review -> alert issuance at all.
    #
    # Uses exercise=True so the queued alert's cap_status is "Exercise" -
    # approve_pending_alert() has a completely separate code path for
    # exercise alerts that never touches AlertEngine.process() at all
    # (src/api/routes/alert_review.py), which is the actual safety
    # guarantee here: a stakeholder demo must never be able to send a
    # real message, regardless of what alert-provider credentials exist
    # in whatever environment it's run from.
    _tier_rank = {"VERY_LOW": 0, "LOW": 0, "MODERATE": 1, "HIGH": 2, "CRITICAL": 3, "EXTREME": 4}
    if _tier_rank.get(state.risk_category, 0) < 1:
        return "advance"

    pending_key = "demo_pending_alert"
    assessed_key = "demo_alert_assessed_for_stage"

    if st.session_state.get(pending_key) is None and st.session_state.get(assessed_key) != stage_label:
        result = call_api(
            "/v1/alerts/assess",
            "POST",
            {"location": district, "precipitation": rainfall_mm, "exercise": True},
        )
        st.session_state[assessed_key] = stage_label
        if result.get("queued"):
            st.session_state[pending_key] = result

    pending = st.session_state.get(pending_key)
    last_outcome = st.session_state.pop("demo_last_outcome", None)
    if last_outcome:
        st.success(
            f"🚨 Alert #{last_outcome['id']} issued and recorded - "
            f"{last_outcome['send_result']['note']}"
        )

    if pending is None:
        return "advance"

    st.divider()
    st.markdown("### 🔔 Decision Engine Recommendation — Awaiting Operator Action")
    st.caption(
        "🎓 Exercise mode: queued through the exact same review workflow "
        "a real automated assessment uses - approving this cannot send a "
        "real message to anyone, by a separate code path, not just a "
        "flag this UI happens to respect."
    )
    with st.container(border=True):
        st.markdown(f"**{pending['message']}**")
        if pending.get("response_guidance"):
            st.caption(f"🎯 {pending['response_guidance']}")
        if pending.get("affected_communities"):
            st.caption(f"📍 Targets: {', '.join(pending['affected_communities'])}")
        c1, c2 = st.columns(2)
        with c1:
            if st.button(
                "✅ Approve & Issue Alert",
                key=f"demo_approve_{pending['id']}",
                use_container_width=True,
            ):
                send_result = call_api(
                    f"/v1/alerts/pending/{pending['id']}/approve",
                    "POST",
                    {"reviewed_by": "stakeholder-demo"},
                )
                st.session_state["demo_last_outcome"] = send_result
                st.session_state[pending_key] = None
                st.rerun()
        with c2:
            if st.button(
                "❌ Dismiss",
                key=f"demo_dismiss_{pending['id']}",
                use_container_width=True,
            ):
                call_api(
                    f"/v1/alerts/pending/{pending['id']}/dismiss",
                    "POST",
                    {"reviewed_by": "stakeholder-demo"},
                )
                st.session_state[pending_key] = None
                st.rerun()

    return "paused"


# ============================================================
# KIOSK MODE - custom vector icons
# ============================================================
# Emoji glyphs render inconsistently across OS/browser font stacks -
# verified live in production, where the LOW-risk tier's emoji dot
# rendered as a hollow outline instead of a filled circle on one real
# Windows/Chrome build. A public safety screen can't depend on
# whatever emoji font happens to be installed, so every icon below is
# hand-drawn inline SVG from basic primitives (circle/ellipse/rect/
# polygon/line) - identical pixels on every device, no font fallback
# involved, and simple enough to reason about exactly (vs. a
# hand-tuned bezier illustration that either looks right or doesn't).
#
# Risk-tier shapes deliberately borrow the Vienna Convention on Road
# Traffic Signs' near-universal grammar - triangle = warning, octagon
# = stop/danger - so a viewer who has never seen this dashboard before
# but has seen an ordinary road sign already has a head start on what
# the shape means, before reading any color or text. This is also the
# redundant, non-color coding ISO 22324 (emergency management -
# guidelines for colour-coded alerts) requires: that standard is
# explicit that color alone is never sufficient, precisely because it
# fails colorblind viewers (~8% of men) - the previous version's
# tiers differed only by background color plus a colored emoji, i.e.
# color twice, which is the exact failure mode the standard warns about.


def _svg(inner: str, size: int) -> str:
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 100 100" '
        f'xmlns="http://www.w3.org/2000/svg">{inner}</svg>'
    )


def _cloud_shape(cx: float, cy: float, color: str) -> str:
    """One puffy cloud from overlapping ellipses + a base bar - a
    standard, robust construction that degrades gracefully (worst case
    a slightly-off blob that still reads as a cloud) rather than a
    hand-tuned silhouette that either looks right or doesn't."""
    return (
        f'<g transform="translate({cx},{cy})">'
        f'<ellipse cx="-18" cy="6" rx="16" ry="13" fill="{color}"/>'
        f'<ellipse cx="0" cy="-6" rx="20" ry="17" fill="{color}"/>'
        f'<ellipse cx="20" cy="6" rx="15" ry="12" fill="{color}"/>'
        f'<rect x="-22" y="0" width="50" height="18" rx="9" fill="{color}"/>'
        f"</g>"
    )


# 8 sun rays at 45-degree increments, precomputed (inner radius 26,
# outer radius 38, center 50,50) rather than computed at render time -
# exact trig values, no math import needed for 8 fixed angles.
_SUN_RAYS = [
    (76, 50, 88, 50), (68.4, 68.4, 76.9, 76.9), (50, 76, 50, 88),
    (31.6, 68.4, 23.1, 76.9), (24, 50, 12, 50), (31.6, 31.6, 23.1, 23.1),
    (50, 24, 50, 12), (68.4, 31.6, 76.9, 23.1),
]


def _sun_shape(color: str) -> str:
    rays = "".join(
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
        f'stroke="{color}" stroke-width="4" stroke-linecap="round"/>'
        for x1, y1, x2, y2 in _SUN_RAYS
    )
    return f'<circle cx="50" cy="50" r="22" fill="{color}"/>{rays}'


def _moon_shape(color: str, bg_color: str) -> str:
    """Crescent = a filled circle with a same-color-as-background
    circle overlapping one edge, visually "erasing" part of it -
    requires knowing the real background it sits on, which every call
    site below controls exactly."""
    return (
        f'<circle cx="44" cy="50" r="24" fill="{color}"/>'
        f'<circle cx="56" cy="42" r="21" fill="{bg_color}"/>'
    )


def weather_icon_svg(description: str, is_raining_now: bool, is_day: bool, bg_color: str, size: int = 100) -> str:
    """Maps the real weather description/flags already returned by
    /situation (src/hydrology/weather_forecast.py) to one of 6 hand-
    drawn icon categories - no backend change needed, since these
    fields already carry enough signal to classify."""
    d = (description or "").lower()
    color = "#f1f5f9"

    if "thunder" in d or "storm" in d:
        inner = _cloud_shape(50, 42, color) + (
            '<polygon points="52,58 40,80 50,80 44,96 68,68 56,68 62,58" fill="#facc15"/>'
        )
    elif is_raining_now or "rain" in d or "drizzle" in d or "shower" in d:
        inner = _cloud_shape(50, 40, color) + "".join(
            f'<line x1="{x}" y1="70" x2="{x-6}" y2="88" stroke="{color}" '
            f'stroke-width="5" stroke-linecap="round"/>'
            for x in (36, 50, 64)
        )
    elif "fog" in d or "mist" in d or "haze" in d:
        inner = "".join(
            f'<rect x="{x}" y="{y}" width="{w}" height="6" rx="3" fill="{color}"/>'
            for x, y, w in [(15, 34, 70), (10, 50, 80), (15, 66, 70), (22, 82, 56)]
        )
    elif "overcast" in d or ("cloud" in d and "partly" not in d and "mainly" not in d):
        inner = _cloud_shape(50, 52, color)
    elif "clear" in d:
        inner = _sun_shape(color) if is_day else _moon_shape(color, bg_color)
    else:  # partly/mainly cloudy, or anything unclassified - still a real icon, not a "?"
        small_sky = _sun_shape(color) if is_day else _moon_shape(color, bg_color)
        inner = f'<g transform="translate(-14,-14) scale(0.55)">{small_sky}</g>' + _cloud_shape(58, 60, color)

    return _svg(inner, size)


def risk_shape_svg(tier: str, bg_color: str, mark_color: str, size: int = 100) -> str:
    """The risk-tier shape itself, not just its color - see this
    section's module-level comment for why (ISO 22324 redundant
    coding + the Vienna Convention road-sign grammar)."""
    exclaim = (
        f'<rect x="46" y="34" width="8" height="26" rx="4" fill="{mark_color}"/>'
        f'<circle cx="50" cy="70" r="6" fill="{mark_color}"/>'
    )
    check = (
        f'<polyline points="30,52 44,66 72,36" fill="none" stroke="{mark_color}" '
        f'stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>'
    )

    if tier in ("VERY_LOW", "LOW"):
        inner = f'<circle cx="50" cy="50" r="42" fill="{bg_color}"/>{check}'
    elif tier == "MODERATE":
        inner = (
            f'<circle cx="50" cy="50" r="42" fill="{bg_color}"/>'
            f'<rect x="46" y="30" width="8" height="30" rx="4" fill="{mark_color}"/>'
            f'<circle cx="50" cy="72" r="6" fill="{mark_color}"/>'
        )
    elif tier == "HIGH":
        inner = f'<polygon points="50,8 94,88 6,88" fill="{bg_color}"/>{exclaim}'
    elif tier == "CRITICAL":
        inner = (
            f'<polygon points="50,4 97,90 3,90" fill="none" stroke="{mark_color}" stroke-width="3"/>'
            f'<polygon points="50,14 90,86 10,86" fill="{bg_color}"/>{exclaim}'
        )
    else:  # EXTREME - octagon, the real-world stop-sign shape
        inner = (
            f'<polygon points="32,6 68,6 94,32 94,68 68,94 32,94 6,68 6,32" fill="{bg_color}"/>'
            f'{exclaim}'
        )
    return _svg(inner, size)


# WCAG-checked (bg, mark/text) pairs per tier - the previous palette's
# white-on-#00cc00 (LOW) measured ~2.2:1 contrast, well under the 3:1
# WCAG floor for large bold text; every pair below is a darker,
# desaturated shade chosen to clear 3:1 against white text at these
# font sizes (verify with a contrast checker before changing these -
# it is easy to pick a color that "looks" fine and isn't).
_KIOSK_TIER_STYLE = {
    "VERY_LOW": {"bg": "#15803d", "text": "#ffffff", "label": "LOW"},
    "LOW": {"bg": "#15803d", "text": "#ffffff", "label": "LOW"},
    "MODERATE": {"bg": "#b45309", "text": "#ffffff", "label": "MODERATE"},
    "HIGH": {"bg": "#c2410c", "text": "#ffffff", "label": "HIGH"},
    "CRITICAL": {"bg": "#b91c1c", "text": "#ffffff", "label": "CRITICAL"},
    "EXTREME": {"bg": "#7f1d1d", "text": "#ffffff", "label": "EXTREME"},
}
_KIOSK_TIER_I18N_KEY = {
    "VERY_LOW": "low",
    "LOW": "low",
    "MODERATE": "moderate",
    "HIGH": "high",
    "CRITICAL": "critical",
    "EXTREME": "extreme",
}

# Kiosk display language - infrastructure only for now. Every value
# below is English; the non-English entries are deliberately EMPTY
# placeholders, not missing translations to fill in casually. This
# platform's own explicit decision (raised because kiosk text includes
# real evacuation instructions and risk-tier labels) was to ship the
# language-SWITCHING mechanism now while leaving the actual translated
# safety-critical text to a qualified native speaker's review before it
# ever reaches a real public screen - a wrong or garbled translation of
# "evacuate now" is worse than none at all, since it can give false
# confidence to someone who would otherwise have sought help
# understanding the English. Populate a language's dict only after that
# review; _kiosk_text() falls back to English for any key a language
# hasn't populated yet, so a partial translation never shows blank.
_KIOSK_SUPPORTED_LANGUAGES = {
    "en": "English",
    "tw": "Twi (awaiting native-speaker review - shows English until then)",
    "ga": "Ga (awaiting native-speaker review - shows English until then)",
    "ee": "Ewe (awaiting native-speaker review - shows English until then)",
    "dag": "Dagbani (awaiting native-speaker review - shows English until then)",
}
_KIOSK_I18N = {
    "en": {
        "live_label": "LIVE",
        "local_time": "Local time",
        "recommended": "Recommended",
        "trend_suffix": "over next 6h",
        "trend_rising": "Rising",
        "trend_falling": "Falling",
        "trend_steady": "Steady",
        "day": "Day",
        "night": "Night",
        "tier_low": "LOW",
        "tier_moderate": "MODERATE",
        "tier_high": "HIGH",
        "tier_critical": "CRITICAL",
        "tier_extreme": "EXTREME",
        "rec_low": "✅ CONTINUE NORMAL OPERATIONS",
        "rec_moderate": "📢 STAY INFORMED",
        "rec_high": "⚠️ PREPARE TO EVACUATE",
        "rec_critical": "⚠️ HIGH FLOOD RISK - follow NADMO and local authority instructions",
        "rec_extreme": "🚨 VERY HIGH FLOOD RISK - follow NADMO and local authority instructions",
        "connection_lost_title": "⚠️ Unable to reach the NFCC system.",
        "connection_lost_body": (
            "Retrying automatically - no cached reading is available yet "
            "for this screen."
        ),
        "stale_banner": (
            "⚠️ Connection issue — showing the last successful reading, "
            "not a live one right now."
        ),
        "weather_fallback": (
            "⚠️ Weather service unreachable — showing a seasonal estimate, "
            "not a live reading."
        ),
        "refresh_caption": (
            "🔄 Refreshes every {seconds}s • NFCC Platform • rainfall "
            "forecast scored by a rule; not an official warning"
        ),
        "language_fallback_notice": (
            "ℹ️ This screen is showing English - the language you selected "
            "does not have a reviewed translation yet."
        ),
    },
    "tw": {},
    "ga": {},
    "ee": {},
    "dag": {},
}


def _kiosk_text(key: str, lang: str) -> str:
    """A kiosk display string in `lang`, falling back to English for any
    language/key not yet populated - see _KIOSK_I18N's comment for why
    every non-English entry is intentionally empty right now."""
    return _KIOSK_I18N.get(lang, {}).get(key) or _KIOSK_I18N["en"][key]


def _kiosk_trend(risk_timeline: list, current_score: float) -> tuple:
    """Rising/Falling/Steady vs the forecast 6h out - the timeline is
    already fetched for the risk-history chart elsewhere in this file
    and was simply unused here before. A frozen single number can't
    tell a viewer whether to relax or get more worried; this can, for
    free."""
    future = next((p["score"] for p in risk_timeline if p.get("hour") == "6h"), None)
    if future is None:
        return "→", "Steady"
    delta = future - current_score
    if delta > 3:
        return "↗", "Rising"
    if delta < -3:
        return "↘", "Falling"
    return "→", "Steady"


# Refresh cadence for the unattended kiosk screen (render_kiosk_view) -
# real conditions don't change meaningfully faster than this, and it
# keeps the Open-Meteo call volume for an unattended, always-on screen
# reasonable. Matches the cadence of a real public transit departure
# board, not a stock ticker.
KIOSK_REFRESH_SECONDS = 90

# NOTE for a future pass, deliberately not built now: every real-world
# precedent researched for this feature (Japan's NHK disaster
# broadcasts, South Korea's automatic warning sirens, China's rural
# loudspeaker network) layers audio on top of the visual channel for
# viewers who can't read AND for accessibility beyond low literacy
# (e.g. visual impairment). An autoplaying alert tone is a natural fit
# here, but browser autoplay-audio policy varies by platform and can
# only be reliably guaranteed under a controlled kiosk browser flag
# (e.g. Chromium's --autoplay-policy=no-user-gesture-required) - not
# something this environment can verify actually plays, so it isn't
# half-built in. Add it when a physical deployment target is chosen.


def render_kiosk_view(district_param: str, lang: str = "en") -> None:
    """Unattended, full-screen public display for one or more
    districts' real current conditions - the actual "digital screen
    simulating the weather situation" a non-literate viewer can read
    from across a room, meant to run continuously on a physical screen
    (community center, market, chief's palace), not a presenter
    clicking through a briefing.

    district_param may be a single district or a comma-separated list
    ("Accra Central,Kumasi,Tamale") - a shared/regional screen rotates
    through all of them, one per KIOSK_REFRESH_SECONDS, the same
    pattern a real departure board uses to cycle multiple gates.

    lang selects a display language via _kiosk_text()/_KIOSK_I18N -
    English today regardless of what's passed, since every non-English
    entry is a deliberately empty placeholder awaiting native-speaker
    review (see _KIOSK_I18N's comment). Falls back to "en" for any
    unrecognized code.

    Deliberately does NOT reuse render_broadcast_view wholesale: that
    function also queues an exercise alert and waits for an operator to
    Approve/Dismiss it (see its docstring), which is correct for a
    presenter-driven demo but actively wrong here - a screen refreshing
    itself every KIOSK_REFRESH_SECONDS with nobody present to click
    Approve/Dismiss would either queue exercise alerts nobody clears or
    silently stall on the same "awaiting operator action" block forever.

    Rainfall is the real next-24h forecast (weather_forecast_24h), not a
    manual slider value or a scripted demo stage - this is meant to show
    what's actually happening, continuously, unattended.

    Entered via ?kiosk=1&district=<name-or-list>&lang=<code> in the URL
    (see main()), so a physical screen's browser can simply be pointed
    at a fixed link - e.g. a Raspberry Pi or Android box running
    Chromium in --kiosk mode, the standard pattern real public-
    information screens use worldwide rather than custom kiosk
    software."""
    if lang not in _KIOSK_SUPPORTED_LANGUAGES:
        lang = "en"
    # True whenever the requested language has no reviewed translation yet
    # (every non-English entry today - see _KIOSK_I18N's comment) - this
    # used to be disclosed only in the sidebar's language-selector caption,
    # which nobody standing in front of an actual unattended kiosk screen
    # (no sidebar there at all) would ever see.
    lang_is_fallback = lang != "en" and not _KIOSK_I18N.get(lang)

    st.markdown(
        """<style>
        [data-testid="stSidebar"], header[data-testid="stHeader"],
        #MainMenu, footer {display: none !important;}
        .block-container {padding-top: 1.5rem !important; max-width: 100% !important;}
        </style>""",
        unsafe_allow_html=True,
    )

    districts = [d.strip() for d in district_param.split(",") if d.strip()] or [ALL_TRACKED_DISTRICTS[0]]
    districts = [d for d in districts if d in ALL_TRACKED_DISTRICTS] or [ALL_TRACKED_DISTRICTS[0]]
    rotation_idx = st.session_state.get("_kiosk_rotation_idx", 0) % len(districts)
    district = districts[rotation_idx]

    cache_key = f"_kiosk_last_good_{district}"
    try:
        rainfall_mm = weather_forecast_24h(district)
        state, _ = fetch_situation_state(district, rainfall_mm)
        if not state.api_connected:
            raise RuntimeError("API reported disconnected")
        st.session_state[cache_key] = (state, datetime.now())
        stale = False
    except Exception:
        cached = st.session_state.get(cache_key)
        if cached is None:
            st.markdown(
                f"<div style='background:#7f1d1d;color:#fff;padding:60px 24px;"
                f"border-radius:20px;text-align:center;font-size:28px;'>"
                f"{_kiosk_text('connection_lost_title', lang)}<br>"
                f"<span style='font-size:18px;'>"
                f"{_kiosk_text('connection_lost_body', lang)}</span>"
                f"</div>",
                unsafe_allow_html=True,
            )
            time.sleep(KIOSK_REFRESH_SECONDS)
            st.rerun()
            return
        state, _ = cached
        stale = True

    tier_style = _KIOSK_TIER_STYLE.get(state.risk_category, _KIOSK_TIER_STYLE["MODERATE"])
    tier_i18n_key = _KIOSK_TIER_I18N_KEY.get(state.risk_category, "moderate")
    tier_label = _kiosk_text(f"tier_{tier_i18n_key}", lang)
    recommendation = _kiosk_text(f"rec_{tier_i18n_key}", lang)
    trend_arrow, trend_word_key = _kiosk_trend(state.risk_timeline, state.risk_score)
    trend_word = _kiosk_text(f"trend_{trend_word_key.lower()}", lang)

    header_right = f"{_kiosk_text('local_time', lang)} {datetime.now().strftime('%H:%M:%S')}"
    if len(districts) > 1:
        header_right += f" • {rotation_idx + 1}/{len(districts)}"
    st.markdown(
        f"<div style='background:#111827;color:#fff;padding:14px 28px;"
        f"border-radius:8px;display:flex;justify-content:space-between;"
        f"align-items:center;margin-bottom:16px;'>"
        f"<span style='font-size:22px;font-weight:700;letter-spacing:1px;'>"
        f"📺 {_kiosk_text('live_label', lang)} — {district}</span>"
        f"<span style='font-size:16px;color:#9ca3af;'>{header_right}</span>"
        f"</div>",
        unsafe_allow_html=True,
    )

    if stale:
        st.markdown(
            f"<div style='background:#78350f;color:#fff;padding:12px 20px;"
            f"border-radius:8px;text-align:center;font-size:18px;"
            f"margin-bottom:16px;'>{_kiosk_text('stale_banner', lang)}</div>",
            unsafe_allow_html=True,
        )

    if lang_is_fallback:
        st.markdown(
            f"<div style='background:#1e3a5f;color:#fff;padding:12px 20px;"
            f"border-radius:8px;text-align:center;font-size:16px;"
            f"margin-bottom:16px;'>{_kiosk_text('language_fallback_notice', lang)}</div>",
            unsafe_allow_html=True,
        )

    # Hero block: the risk tier, deliberately the single largest and
    # first element on screen - the previous version gave the weather
    # banner equal visual weight, splitting attention between two
    # "hero" elements instead of leading with the one that answers the
    # actual question ("is it safe").
    icon_svg = risk_shape_svg(state.risk_category, "#ffffff", tier_style["bg"], size=140)
    st.markdown(
        f"<div style='background:{tier_style['bg']};color:{tier_style['text']};"
        f"padding:32px 24px;border-radius:20px;text-align:center;"
        f"margin-bottom:16px;'>"
        f"<div>{icon_svg}</div>"
        f"<div style='font-size:80px;font-weight:800;line-height:1.1;margin-top:8px;'>"
        f"{state.risk_score:.0f}/100</div>"
        f"<div style='font-size:36px;font-weight:700;letter-spacing:2px;'>"
        f"{tier_label}</div>"
        f"<div style='font-size:20px;margin-top:6px;opacity:0.9;'>"
        f"{trend_arrow} {trend_word} {_kiosk_text('trend_suffix', lang)}</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    st.markdown(
        f"<div style='background:#111827;padding:18px 24px;border-radius:12px;"
        f"text-align:center;font-size:22px;font-weight:600;color:#fff;"
        f"margin-bottom:16px;'>{_kiosk_text('recommended', lang)}: {recommendation}</div>",
        unsafe_allow_html=True,
    )

    # Secondary block: real sky condition - clearly subordinate to the
    # risk block above it (smaller icon, muted background), because
    # it's supporting context, not the primary decision signal.
    if state.temperature_c is not None:
        day_night_label = _kiosk_text("day", lang) if state.is_day else _kiosk_text("night", lang)
        weather_svg = weather_icon_svg(
            state.weather_description, state.is_raining_now, state.is_day, "#1f2937", size=64
        )
        st.markdown(
            f"<div style='background:#1f2937;color:#fff;padding:18px 24px;"
            f"border-radius:16px;margin-bottom:12px;display:flex;"
            f"align-items:center;justify-content:center;gap:20px;'>"
            f"<div>{weather_svg}</div>"
            f"<div style='text-align:left;'>"
            f"<div style='font-size:32px;font-weight:800;line-height:1.1;'>"
            f"{state.temperature_c:.0f}°C / {state.temperature_f:.0f}°F</div>"
            f"<div style='font-size:17px;color:#d1d5db;'>"
            f"{state.weather_description} • {day_night_label}</div>"
            f"</div>"
            f"</div>",
            unsafe_allow_html=True,
        )
        if state.forecast_source == "fallback":
            st.markdown(
                f"<div style='text-align:center;color:#facc15;font-size:15px;"
                f"margin-bottom:12px;'>{_kiosk_text('weather_fallback', lang)}</div>",
                unsafe_allow_html=True,
            )

    st.caption(_kiosk_text("refresh_caption", lang).format(seconds=KIOSK_REFRESH_SECONDS))

    st.session_state["_kiosk_rotation_idx"] = (rotation_idx + 1) % len(districts)
    time.sleep(KIOSK_REFRESH_SECONDS)
    st.rerun()


# All districts this platform has real hydrology/impact data for - used
# by the "Run Automated Check Now" button to mirror what
# scripts/automated_risk_assessment.py does on its 3-hourly schedule
# (.github/workflows/automated_risk_assessment.yml), without waiting for
# that schedule.
ALL_TRACKED_DISTRICTS = [
    "Accra Central",
    "Accra West",
    "Accra East",
    "Tema",
    "Kumasi",
    "Tamale",
    "Cape Coast",
    "Ho",
    "Sunyani",
]


# basis distinguishes independent CAUSAL PATHWAYS, not just data
# sources: forward-looking forecast rainfall, backward-looking
# antecedent accumulation (src/hydrology/antecedent_rainfall.py), and
# dam/river levels (src/hydrology/fluvial_pathway.py) - the last one is
# NOT a rainfall signal at all (its "precipitation" field is really a
# 0-100 risk score, see score_override), it's real evidence of a
# dam/river-driven flood that can occur with zero local rain. A
# reviewer needs to know which pathway queued a given item, since they
# carry genuinely different meaning and different required response.
_BASIS_LABELS = {
    "forecast_next_24h": "🔮 Forecast (next 24h)",
    "antecedent_3d_accumulation": "🌧️ Observed accumulation (last 3 days, CHIRPS)",
    "antecedent_3d_observed_fallback": "🌧️ Observed accumulation (last 3 days, fallback)",
    "dam_river_pathway": "🌊 Dam/river level (independent of local rainfall)",
}


_REVIEW_OUTCOME_KEY = "_review_last_outcome"


RETRACT_WINDOW_HOURS = 72


def split_by_retract_window(alerts, now=None, hours=RETRACT_WINDOW_HOURS):
    """(recent, older) sent alerts by reviewed_at. Timestamps without a
    zone are the API's UTC; unparseable ones count as older, so nothing
    of unknown age can be retracted."""
    from datetime import timedelta, timezone

    now = now or datetime.now(timezone.utc)
    recent, older = [], []
    for alert in alerts or []:
        try:
            ts = datetime.fromisoformat(str(alert.get("reviewed_at")))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            fresh = now - ts <= timedelta(hours=hours)
        except (TypeError, ValueError):
            fresh = False
        (recent if fresh else older).append(alert)
    return recent, older


def summarise_outcomes(predictions) -> dict:
    checked = [p for p in predictions or [] if p.get("outcome")]
    return {
        "checked": len(checked),
        "confirmed": sum(1 for p in checked if p["outcome"] == "flood_confirmed"),
        "pending": sum(1 for p in predictions or [] if not p.get("outcome")),
    }


def _remember_review_outcome(action: str, alert_id: int, result: dict) -> None:
    """Keep an approve/dismiss/retract result across the st.rerun() that
    follows every review button. Those buttons used to discard the API
    response entirely, so a rejected approval key, an alert another
    reviewer had already handled, or an approval where every provider
    failed to deliver all looked identical to success - the item simply
    left (or stayed in) the queue with no message."""
    st.session_state[_REVIEW_OUTCOME_KEY] = {
        "action": action,
        "alert_id": alert_id,
        "result": result,
    }


def _show_review_outcome() -> None:
    outcome = st.session_state.pop(_REVIEW_OUTCOME_KEY, None)
    if not outcome:
        return
    action, alert_id, result = (
        outcome["action"],
        outcome["alert_id"],
        outcome["result"] or {},
    )
    if "error" in result:
        status_code = result.get("status_code")
        if status_code in (401, 403):
            st.error(
                f"Could not {action} alert #{alert_id}: the platform rejected "
                "this app's credentials (API key or approval key). Nothing "
                "was changed."
            )
        elif status_code == 409:
            st.warning(
                f"Alert #{alert_id} was already handled (likely by another "
                "reviewer) - nothing was sent again."
            )
        else:
            st.error(
                f"Could not {action} alert #{alert_id} - the request failed "
                f"({result['error']}). Check the queue before retrying."
            )
        return
    if action == "dismiss":
        st.info(f"Alert #{alert_id} dismissed - nothing was sent.")
        return
    send = result.get("send_result") or result.get("retraction_send_result") or {}
    what = "Alert" if action == "approve" else "Retraction"
    if send.get("simulated"):
        st.info(f"{what} for #{alert_id} recorded - EXERCISE, nothing was sent.")
    elif send.get("alert_sent"):
        st.success(f"{what} for #{alert_id} was delivered.")
    else:
        failures = "; ".join(
            f"{r.get('provider', '?')}: {r.get('message', 'failed')}"
            for r in send.get("providers", [])
        )
        st.error(
            f"{what} for #{alert_id} was recorded as "
            f"{'approved' if action == 'approve' else 'retracted'}, but NO "
            "message was delivered by any channel"
            + (f" ({failures})" if failures else "")
            + ". Use another channel to reach the affected communities."
        )


def render_alert_review_queue():
    """The human-in-the-loop screen: automated assessments wait here until
    a person explicitly approves or dismisses them - see
    src/api/routes/alert_review.py. Before this screen existed, nothing
    stood between an automated score crossing threshold and a real alert
    actually being sent."""
    st.markdown("# 🔔 Alert Review Queue")
    st.caption(
        "Automated risk assessments awaiting human review. Nothing is "
        "sent to real recipients until you click Approve below."
    )

    # Every approve/dismiss/retract action was previously recorded under
    # the same hardcoded "dashboard-operator" string regardless of who
    # actually clicked it - found during a security audit of this
    # platform's single-shared-API-key model: with no per-user login,
    # this reviewed_by field was the only real place accountability for
    # a genuine evacuation decision could live, and it wasn't capturing
    # any. This is not authentication (nothing here verifies the name is
    # true) - it's the minimum honest step of asking, and blocking
    # action without an answer, rather than silently attributing every
    # real decision to a generic label nobody typed.
    operator_name = st.text_input(
        "Your name (required before approving, dismissing, or retracting an alert)",
        key="_operator_name",
        placeholder="e.g. Kwame Mensah, NFCC duty officer",
    ).strip()
    st.text_input(
        "Alert-approval key (required to send, dismiss or retract a real alert)",
        key=_APPROVAL_KEY_STATE,
        type="password",
        help="Issued to authorised duty officers; kept only for this session.",
    )
    if not operator_name:
        st.warning(
            "⚠️ Enter your name above before you can approve, dismiss, or "
            "retract an alert - this is what gets recorded as who made "
            "the decision."
        )

    _show_review_outcome()

    col1, col2 = st.columns([3, 1])
    with col2:
        if st.button("🔄 Run Automated Check Now", use_container_width=True):
            with st.spinner("Assessing all districts..."):
                queued = 0
                for district in ALL_TRACKED_DISTRICTS:
                    try:
                        precip = weather_forecast_24h(district)
                    except Exception:
                        continue
                    result = call_api(
                        "/v1/alerts/assess",
                        "POST",
                        {"location": district, "precipitation": precip},
                    )
                    if result.get("queued"):
                        queued += 1
                st.session_state["_last_check_queued"] = queued
            st.rerun()

    if "_last_check_queued" in st.session_state:
        st.info(
            f"Last manual check queued {st.session_state['_last_check_queued']} "
            f"district(s) for review."
        )

    # CAP status=Exercise: lets the team practice the full review workflow
    # (assess -> queue -> approve -> retract) on demand, for any district/
    # tier, without waiting for real rain - approving or cancelling one of
    # these never calls AlertEngine.process() (see src/api/routes/
    # alert_review.py), so it is physically impossible for a drill to
    # reach a real recipient.
    with st.expander("🎓 Create Practice Exercise (training drill, never sent for real)"):
        ex_col1, ex_col2, ex_col3 = st.columns([2, 2, 1])
        with ex_col1:
            ex_district = st.selectbox(
                "District", ALL_TRACKED_DISTRICTS, key="exercise_district"
            )
        with ex_col2:
            ex_tier = st.selectbox(
                "Simulated tier",
                ["MODERATE", "HIGH", "CRITICAL", "EXTREME"],
                index=1,
                key="exercise_tier",
            )
        with ex_col3:
            st.write("")
            st.write("")
            if st.button("Queue Drill", use_container_width=True):
                call_api(
                    "/v1/alerts/exercise",
                    "POST",
                    {"location": ex_district, "risk_tier": ex_tier},
                )
                st.rerun()

    pending = call_api("/v1/alerts/pending", "GET")
    alerts = pending.get("alerts", [])

    if "error" in pending:
        st.error(f"Could not reach the review queue: {pending['error']}")
        return

    if not alerts:
        st.success("✅ No pending alerts. All caught up.")
    else:
        st.markdown(f"### {len(alerts)} awaiting review")
        for alert in alerts:
            style = get_risk_tier_style(tier=alert["risk_tier"])
            is_exercise = alert.get("cap_status") == "Exercise"
            with st.container(border=True):
                if is_exercise:
                    st.warning(
                        "**EXERCISE — THIS IS A DRILL.** Approving this "
                        "cannot send a real message to anyone.",
                        icon="🎓",
                    )
                c1, c2, c3 = st.columns([2, 2, 1])
                with c1:
                    st.markdown(
                        f"{style['emoji']} **{alert['location']}** — "
                        f"{alert['risk_tier']} ({alert['score']:.0f}/100)"
                    )
                    basis_label = _BASIS_LABELS.get(alert.get("basis"), "Precipitation")
                    st.caption(f"{basis_label}: {alert['precipitation']}mm")
                    # Common Alerting Protocol's three independent
                    # decision axes (OASIS CAP standard) - Severity from
                    # the risk tier, Urgency from real lead-time
                    # (src/exposure/impact_estimator.py), Certainty from
                    # real Sentinel-1 satellite confirmation when
                    # available (src/hydrology/sentinel_processor.py) -
                    # richer context than the single score/tier above.
                    if alert.get("severity"):
                        st.caption(
                            f"📋 CAP: **{alert['severity']}** severity • "
                            f"**{alert['urgency']}** urgency • "
                            f"**{alert['certainty']}** certainty"
                        )
                    # Geotargeting - the real named communities within this
                    # district (src/exposure/community_names.py), not just
                    # the district name, so a reviewer sees exactly who
                    # this would reach.
                    communities = alert.get("affected_communities") or []
                    if communities:
                        st.caption(f"📍 Targets: {', '.join(communities)}")
                with c2:
                    st.markdown(f"*{alert['message']}*")
                    st.caption(f"Queued: {alert['created_at'][:19]}")
                    # JMA-style tiered response guidance - who specifically
                    # should act at this severity, not just a generic
                    # "take precautions" line.
                    if alert.get("response_guidance"):
                        st.caption(f"🎯 {alert['response_guidance']}")
                with c3:
                    if st.button(
                        "✅ Approve & Send",
                        key=f"approve_{alert['id']}",
                        use_container_width=True,
                        disabled=not operator_name,
                    ):
                        result = call_api(
                            f"/v1/alerts/pending/{alert['id']}/approve",
                            "POST",
                            {"reviewed_by": operator_name},
                            include_approval_key=True,
                        )
                        _remember_review_outcome("approve", alert["id"], result)
                        st.rerun()
                    if st.button(
                        "❌ Dismiss",
                        key=f"dismiss_{alert['id']}",
                        use_container_width=True,
                        disabled=not operator_name,
                    ):
                        result = call_api(
                            f"/v1/alerts/pending/{alert['id']}/dismiss",
                            "POST",
                            {"reviewed_by": operator_name},
                            include_approval_key=True,
                        )
                        _remember_review_outcome("dismiss", alert["id"], result)
                        st.rerun()
                    # Real OASIS CAP v1.2 XML (src/api/routes/cap_export.py)
                    # for this exact alert - the same schema FEMA IPAWS/EU/
                    # Japan/Canada distributors consume, so this could be
                    # handed to a real CAP-compliant system without a
                    # bespoke integration. Read-only export; never sent
                    # anywhere by this button.
                    cap_xml = fetch_cap_xml(alert["id"])
                    if cap_xml:
                        st.download_button(
                            "📄 CAP XML",
                            data=cap_xml,
                            file_name=f"nfcc-alert-{alert['id']}.cap.xml",
                            mime="application/cap+xml",
                            key=f"cap_xml_{alert['id']}",
                            use_container_width=True,
                        )

    # Retraction (CAP msgType=Cancel) for already-sent alerts - directly
    # motivated by South Korea's May 2023 false missile alert, where the
    # public endured ~20 minutes of confusion partly because there was no
    # fast, clear correction path. A sent alert is never truly final here.
    st.divider()
    st.markdown("### 📤 Recently Sent (can be retracted)")
    st.caption(
        f"Alerts sent in the last {RETRACT_WINDOW_HOURS} hours. A retraction "
        "goes to the same people as the alert."
    )
    sent = call_api("/v1/alerts/pending?status=approved", "GET")
    recent_sent, older_sent = split_by_retract_window(sent.get("alerts", []))

    if older_sent:
        # Retracting a months-old alert would send subscribers a
        # cancellation for something they have long forgotten - and the
        # list held September test records, one marked as a real alert.
        with st.expander(f"Older sent alerts ({len(older_sent)}) - too old to retract"):
            for alert in older_sent[:20]:
                drill = " (exercise)" if alert.get("cap_status") == "Exercise" else ""
                st.caption(
                    f"{alert['location']} - {alert['risk_tier']}{drill} - sent "
                    f"{(alert.get('reviewed_at') or '')[:16]} by "
                    f"{alert.get('reviewed_by') or 'unknown'}"
                )

    if not recent_sent:
        st.caption("No alerts sent recently.")
    else:
        for alert in recent_sent[:10]:
            style = get_risk_tier_style(tier=alert["risk_tier"])
            with st.container(border=True):
                c1, c2 = st.columns([3, 1])
                with c1:
                    exercise_tag = (
                        " 🎓 EXERCISE (drill only, nothing was sent)"
                        if alert.get("cap_status") == "Exercise"
                        else ""
                    )
                    st.markdown(
                        f"{style['emoji']} **{alert['location']}** — "
                        f"{alert['risk_tier']} • sent {alert['reviewed_at'][:19]}"
                        f"{exercise_tag}"
                    )
                    reason = st.text_input(
                        "Retraction reason (required)",
                        key=f"cancel_reason_{alert['id']}",
                        placeholder="e.g. Rainfall did not materialize as forecast",
                    )
                with c2:
                    st.write("")
                    if st.button(
                        "🔴 Retract Alert",
                        key=f"cancel_{alert['id']}",
                        use_container_width=True,
                        disabled=not reason or not operator_name,
                    ):
                        result = call_api(
                            f"/v1/alerts/pending/{alert['id']}/cancel",
                            "POST",
                            {"reviewed_by": operator_name, "reason": reason},
                            include_approval_key=True,
                        )
                        _remember_review_outcome("retract", alert["id"], result)
                        st.rerun()
                    cap_xml = fetch_cap_xml(alert["id"])
                    if cap_xml:
                        st.download_button(
                            "📄 CAP XML",
                            data=cap_xml,
                            file_name=f"nfcc-alert-{alert['id']}.cap.xml",
                            mime="application/cap+xml",
                            key=f"cap_xml_sent_{alert['id']}",
                            use_container_width=True,
                        )

    # Outcome feedback (scripts/verify_predictions.py, daily cron) - real
    # verified data (ReliefWeb/GDELT/verified citizen reports/Sentinel-1
    # SAR via src/verification/outcome_verifier.py) written back onto the
    # prediction ledger, but previously with no dashboard surface at all -
    # it only ever existed as rows in a database a presenter had no way
    # to show. GET /v1/predictions has no "outcome is not null" filter
    # (only an exact-match or the __pending__ NULL check - src/database/
    # prediction_ledger_db.py), so this fetches a recent batch and filters
    # client-side rather than adding new backend query logic for one
    # dashboard panel.
    st.divider()
    st.markdown("### 🔁 Verified Outcomes")
    st.caption(
        "What actually happened after each prediction, checked daily against "
        "news reports, verified citizen reports and satellite images - not "
        "reported by this platform itself."
    )
    # Used to read only the newest 25 predictions; those are always too
    # recent to have been checked, so it said "no verified outcome yet"
    # while 464 had been checked.
    recent_predictions = call_api("/v1/predictions?limit=500", "GET")
    if "error" in recent_predictions:
        st.caption(f"Could not reach the prediction ledger: {recent_predictions['error']}")
    else:
        all_predictions = recent_predictions.get("predictions", [])
        counts = summarise_outcomes(all_predictions)
        c1, c2, c3 = st.columns(3)
        c1.metric("Checked", counts["checked"])
        c2.metric("Flood confirmed", counts["confirmed"])
        c3.metric("Waiting to be checked", counts["pending"])
        st.caption(
            f"Of the last {len(all_predictions)} predictions. A prediction is "
            "checked once it is a few days old."
        )
        verified = [
            p for p in all_predictions
            if p.get("outcome") and p["outcome"] != "no_evidence_found"
        ]
        if not verified:
            st.caption(
                "No confirmed floods among them: the checks found no "
                "evidence of flooding for any of these predictions."
            )
        else:
            for pred in verified[:10]:
                outcome_emoji = "✅" if pred["outcome"] == "flood_confirmed" else "➖"
                st.caption(
                    f"{outcome_emoji} **{pred['district']}** predicted "
                    f"{pred.get('risk_tier', '?')} on {pred['predicted_at'][:10]} "
                    f"→ outcome: **{pred['outcome']}** "
                    f"(source: {pred.get('outcome_source', 'unknown')}, "
                    f"checked {pred.get('outcome_recorded_at', '?')[:10]})"
                )

    st.divider()

    # GET /v1/community-reports (src/api/v1/community_reports.py) - real
    # citizen reports arriving via the Telegram/WhatsApp webhooks, but
    # until this section (added 2026-09-27) nothing surfaced an individual
    # report for an operator to see or validate - only an aggregate count
    # ever reached the dashboard, via /situation's total_reports.
    st.markdown("### 📷 Community Reports")
    st.caption(
        "Flood reports sent by citizens through Telegram or WhatsApp. "
        "Only reports you validate count when outcomes are checked."
    )
    with st.expander("View community reports", expanded=False):
        col1, col2 = st.columns(2)
        with col1:
            report_district_filter = st.selectbox(
                "Filter by district",
                ["All"] + ALL_TRACKED_DISTRICTS,
                key="community_report_district_filter",
            )
        with col2:
            validated_only = st.checkbox("Validated only", key="community_report_validated_only")

        params = f"?limit=20{'&validated_only=true' if validated_only else ''}"
        if report_district_filter != "All":
            params += f"&district={quote(report_district_filter)}"
        reports_data = call_api(f"/v1/community-reports{params}", "GET")

        if "error" in reports_data:
            st.caption(f"Could not reach the community reports endpoint: {reports_data['error']}")
        elif not reports_data.get("reports"):
            st.caption("No community reports recorded yet.")
        else:
            for report in reports_data["reports"]:
                validated_badge = "✅ Validated" if report["validated"] else "⏳ Unvalidated"
                st.markdown(
                    f"**{report['community']}, {report['district']}** - "
                    f"{report['report_type']} ({report['urgency']}) - {validated_badge}"
                )
                if report.get("description"):
                    st.caption(report["description"])
                st.caption(
                    f"Reported {report['report_time'][:19]} "
                    f"by {report.get('reporter_name') or 'anonymous'}"
                )
                if not report["validated"]:
                    if st.button(
                        "Validate this report",
                        key=f"validate_report_{report['id']}",
                    ):
                        result = call_api(
                            f"/v1/community-reports/{report['report_id']}/validate",
                            "POST",
                            {"confidence": 0.9},
                        )
                        if "error" not in result:
                            st.success("Report validated.")
                            st.rerun()
                        else:
                            st.error(f"Validation failed: {result['error']}")
                st.divider()

    # GET /v1/alert-subscriptions (src/database/channel_subscriptions_db.py)
    # - real WhatsApp/Telegram opt-ins from "ALERTS ON <district>" text
    # commands (src/community/alert_subscription_commands.py), but until
    # this section (added 2026-09-27) an operator had no way to see who
    # had actually subscribed.
    st.markdown("### 🔔 Alert Subscribers")
    st.caption("Real citizens who have opted in to receive alerts via WhatsApp/Telegram.")
    with st.expander("View alert subscribers", expanded=False):
        subs_data = call_api("/v1/alert-subscriptions?active_only=true", "GET")
        if "error" in subs_data:
            st.caption(f"Could not reach the alert-subscriptions endpoint: {subs_data['error']}")
        elif not subs_data.get("subscriptions"):
            st.caption("No active subscriptions yet.")
        else:
            st.caption(f"{subs_data['count']} active subscription(s)")
            for sub in subs_data["subscriptions"]:
                district_label = sub["district"] or "All districts"
                st.markdown(
                    f"📱 **{sub['channel']}** - {district_label} - "
                    f"min tier: {sub['min_risk_tier']} "
                    f"(subscribed {sub['subscribed_at'][:10]})"
                )


def weather_forecast_24h(district: str) -> float:
    """Real next-24h forecasted rainfall for a district (Open-Meteo, via
    GET /v1/districts/{d}/forecast) - used here so the
    manual "check now" button assesses real current forecast conditions,
    the same way the scheduled script does, not the rainfall slider's
    manually-set test value."""
    value = _live_forecast_24h_mm(district)
    if value is None:
        # Never 0 mm: the kiosk would show LOW risk during an outage, and
        # "check now" would assess dry weather. Both callers catch this
        # (kiosk: last good reading or "connection lost"; check: skip).
        raise RuntimeError(f"Live forecast unavailable for {district}")
    return value


# Scripted rainfall trajectory for demo mode - each stage is a real value
# sent to the real /situation endpoint, so the "story" is the actual
# system's actual response, not separately scripted/fabricated content.
# Chosen to walk the score from LOW through EXTREME using the real
# calculate_score() curve, not evenly-spaced rainfall values.
DEMO_STAGES = [
    ("STAGE 1 / 5 — CALM CONDITIONS", 5),
    ("STAGE 2 / 5 — RAIN BUILDING", 25),
    ("STAGE 3 / 5 — WARNING LEVEL", 45),
    ("STAGE 4 / 5 — SEVERE FLOODING", 70),
    ("STAGE 5 / 5 — PEAK EMERGENCY: FULL EVACUATION", 120),
]
DEMO_SECONDS_PER_STAGE = 18


def main():
    """Enterprise Command Center with Visual Storytelling.

    Demo mode advances one stage per full Streamlit script rerun (session
    state + st.rerun()), rather than looping through all stages inside a
    single script execution. A single-execution loop looked simpler but
    breaks the instant it renders anything bidirectional like st_folium's
    map: on a real browser (unlike Streamlit's headless AppTest, which
    doesn't simulate this and is why the loop version passed automated
    testing but failed live), the map component reports its state back to
    the frontend the moment it mounts, which triggers an unrequested
    rerun - that aborts the loop mid-first-stage and restarts main() from
    scratch, where the Start Demo button's one-shot "clicked" flag has
    already reset to False, landing back on the "click Start Demo"
    message after only a flash of stage 1. Advancing via rerun instead of
    a loop works *with* that behavior instead of fighting it - it's
    exactly how normal manual-slider mode already renders every time the
    slider moves, which is why that path never hit this problem.

    Checks for kiosk mode (?kiosk=1&district=<name>) before anything
    else - a physical unattended screen should never pay for or render
    the full operator sidebar/control panel just to be immediately
    hidden by render_kiosk_view's own CSS."""
    query_params = st.query_params
    if query_params.get("kiosk") in ("1", "true", "True"):
        # A single district or a comma-separated list ("A,B,C") for a
        # rotating regional screen - render_kiosk_view splits and
        # validates each name itself. lang defaults to "en";
        # render_kiosk_view itself falls back to "en" for any code not
        # in _KIOSK_SUPPORTED_LANGUAGES.
        render_kiosk_view(
            query_params.get("district", ALL_TRACKED_DISTRICTS[0]),
            lang=query_params.get("lang", "en"),
        )
        return

    control_data = render_control_panel()
    district = control_data["district"]

    def _clear_demo_alert_state():
        """Clears the exercise-alert stitching state (see
        render_broadcast_view) alongside demo_stage_idx, so a fresh demo
        run or a switch to Review Queue mode never resumes showing a
        decision prompt left over from a previous run.

        A drill the presenter never answered is dismissed too: each demo
        run used to leave one in the shared review queue, where they piled
        up beside real assessments until the 24 h expiry."""
        pending = st.session_state.get("demo_pending_alert")
        if isinstance(pending, dict) and pending.get("id") is not None:
            call_api(
                f"/v1/alerts/pending/{pending['id']}/dismiss",
                "POST",
                {"reviewed_by": "stakeholder-demo (left unanswered)"},
            )
        for key in ("demo_pending_alert", "demo_alert_assessed_for_stage", "demo_last_outcome"):
            st.session_state.pop(key, None)

    if control_data["review_mode"]:
        # Cleanly stop any in-progress demo rather than leaving
        # demo_stage_idx frozen mid-sequence - without this, switching
        # Review Queue mode off again would silently resume the demo from
        # wherever it was interrupted instead of returning to a fresh
        # "click Start Demo" state.
        if st.session_state.get("demo_stage_idx") is not None:
            st.session_state["demo_stage_idx"] = None
            _clear_demo_alert_state()
            st.info("🎬 Demo stopped because Review Queue mode was opened.")
        render_alert_review_queue()
        return

    if not control_data["demo_mode"]:
        st.session_state["demo_stage_idx"] = None
        _clear_demo_alert_state()
        scenario_label = None
        if control_data["is_scenario"]:
            live = control_data["live_forecast_mm"]
            scenario_label = (
                f"SCENARIO: {control_data['rainfall_mm']} mm - live forecast "
                + (f"{live:.1f} mm" if live is not None else "unavailable")
                + ". Panels show this what-if, not current conditions."
            )
        render_situation(district, control_data["rainfall_mm"], stage_label=scenario_label)
        return

    if control_data["start_demo"]:
        st.session_state["demo_stage_idx"] = 0
        _clear_demo_alert_state()

    idx = st.session_state.get("demo_stage_idx")

    if idx is None:
        st.info(
            "🎬 **Demo mode is on.** Click **▶ Start Demo** in the "
            "sidebar to auto-play a flood event for this district."
        )
    elif idx >= len(DEMO_STAGES):
        st.success(
            "🎬 Demo complete. Turn off Demo mode in the sidebar to return "
            "to manual control, or click Start Demo again to replay."
        )
        render_situation(district, DEMO_STAGES[-1][1], show_copilot=True)
    else:
        label, rainfall_mm = DEMO_STAGES[idx]
        # Compact broadcast view, not the full scrolling dashboard - see
        # render_broadcast_view's docstring for why. Returns "paused"
        # when a real exercise alert was just queued and is awaiting an
        # Approve/Dismiss click - the auto-advance timer below is
        # deliberately skipped in that case so the demo doesn't sweep
        # past the one moment meant to show a human actually deciding.
        flow_state = render_broadcast_view(district, rainfall_mm, stage_label=label)
        if flow_state == "paused":
            return
        time.sleep(DEMO_SECONDS_PER_STAGE)
        st.session_state["demo_stage_idx"] = idx + 1
        st.rerun()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        st.error("🚨 Dashboard encountered an error. Please check the logs.")
        st.exception(e)
