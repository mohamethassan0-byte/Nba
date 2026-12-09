import time
from datetime import datetime

import feedparser
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st
from nba_api.stats.endpoints import (
    commonplayerinfo,
    leaguegamefinder,
    playercareerstats,
    playergamelog,
)
from nba_api.stats.static import players as nba_players
from nba_api.stats.static import teams as nba_teams

# ------------------------------------------------------------------
# Page setup and styling
# ------------------------------------------------------------------
st.set_page_config(
    page_title="NBA Hub",
    page_icon="🏀",
    layout="wide",
    initial_sidebar_state="expanded",
)

ACCENT = "#FF6B35"
ACCENT2 = "#4CC9F0"
GREEN = "#2ECC71"
RED = "#E74C3C"

st.markdown(
    """
    <style>
    .block-container {padding-top: 1.5rem; padding-bottom: 2rem;}
    h1, h2, h3 {letter-spacing: -0.5px;}
    div[data-testid="stMetric"] {
        background: linear-gradient(135deg, #1A1F2E 0%, #232A3D 100%);
        border: 1px solid #2E3650;
        border-radius: 14px;
        padding: 14px 18px;
        box-shadow: 0 4px 14px rgba(0,0,0,0.35);
    }
    div[data-testid="stMetricValue"] {color: #FF6B35; font-weight: 700;}
    div[data-testid="stMetricLabel"] {color: #9AA4BF;}
    .stTabs [data-baseweb="tab-list"] {gap: 8px;}
    .stTabs [data-baseweb="tab"] {
        background: #1A1F2E; border-radius: 10px 10px 0 0;
        padding: 10px 18px; color: #9AA4BF;
    }
    .stTabs [aria-selected="true"] {
        background: #FF6B35 !important; color: white !important;
    }
    .hero {
        background: linear-gradient(120deg, #FF6B35 0%, #C1121F 55%, #1A1F2E 100%);
        padding: 22px 28px; border-radius: 18px; margin-bottom: 18px;
    }
    .hero h1 {margin: 0; color: white;}
    .hero p {margin: 4px 0 0 0; color: #FFE5D9;}
    .news-card {
        background: #1A1F2E; border: 1px solid #2E3650; border-radius: 12px;
        padding: 12px 16px; margin-bottom: 10px;
    }
    .news-card a {color: #4CC9F0; text-decoration: none; font-weight: 600;}
    .news-card small {color: #9AA4BF;}
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    '<div class="hero"><h1>🏀 NBA Hub</h1>'
    "<p>Player stats, game logs vs any team, compare players, trades, injuries and news.</p></div>",
    unsafe_allow_html=True,
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Referer": "https://www.nba.com/",
}


# ------------------------------------------------------------------
# Data loaders (cached so the app stays fast)
# ------------------------------------------------------------------
@st.cache_data(ttl=86400)
def all_players():
    df = pd.DataFrame(nba_players.get_players())
    return df.sort_values(["is_active", "full_name"], ascending=[False, True])


@st.cache_data(ttl=86400)
def all_teams():
    return pd.DataFrame(nba_teams.get_teams())


@st.cache_data(ttl=3600, show_spinner=False)
def player_info(player_id):
    data = commonplayerinfo.CommonPlayerInfo(
        player_id=player_id, headers=HEADERS, timeout=30
    )
    return data.get_data_frames()[0]


@st.cache_data(ttl=3600, show_spinner=False)
def career_stats(player_id):
    data = playercareerstats.PlayerCareerStats(
        player_id=player_id, per_mode36="PerGame", headers=HEADERS, timeout=30
    )
    frames = data.get_data_frames()
    # 0 = regular season by year, 2 = career totals regular season
    return frames[0], frames[1]


@st.cache_data(ttl=900, show_spinner=False)
def game_log(player_id, season, season_type):
    data = playergamelog.PlayerGameLog(
        player_id=player_id,
        season=season,
        season_type_all_star=season_type,
        headers=HEADERS,
        timeout=30,
    )
    df = data.get_data_frames()[0]
    if df.empty:
        return df
    df["GAME_DATE"] = pd.to_datetime(df["GAME_DATE"], format="%b %d, %Y", errors="coerce")
    df["OPP"] = df["MATCHUP"].str.split().str[-1]
    df["HOME"] = ~df["MATCHUP"].str.contains("@")
    df["SEASON"] = season
    df["TYPE"] = season_type
    return df


@st.cache_data(ttl=3600, show_spinner=False)
def all_games_vs_team(player_id, opp_abbr, seasons_back, include_playoffs):
    """Collect game logs across many seasons, then filter to one opponent."""
    frames = []
    current_year = datetime.now().year
    start = current_year if datetime.now().month >= 10 else current_year - 1
    types = ["Regular Season"] + (["Playoffs"] if include_playoffs else [])
    for y in range(start, start - seasons_back, -1):
        season = f"{y}-{str(y + 1)[-2:]}"
        for t in types:
            try:
                df = game_log(player_id, season, t)
                if not df.empty:
                    frames.append(df)
            except Exception:
                continue
            time.sleep(0.4)  # be gentle with the NBA servers
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    return out[out["OPP"] == opp_abbr].sort_values("GAME_DATE", ascending=False)


@st.cache_data(ttl=600, show_spinner=False)
def recent_transactions():
    """Official NBA transactions feed (trades, signings, waives)."""
    url = "https://stats.nba.com/js/data/playermovement/NBA_Player_Movement.json"
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    rows = r.json()["NBA_Player_Movement"]["rowSet"]
    cols = ["GroupSort", "TRANSACTION_DATE", "TRANSACTION_TYPE", "TEAM_ID", "TEAM_SLUG",
            "TEAM_NAME", "PLAYER_ID", "PLAYER_SLUG", "ADDITIONAL_SORT", "TRANSACTION_DESCRIPTION"]
    df = pd.DataFrame(rows, columns=cols[: len(rows[0])])
    df["TRANSACTION_DATE"] = pd.to_datetime(df["TRANSACTION_DATE"], errors="coerce")
    return df.sort_values("TRANSACTION_DATE", ascending=False)


@st.cache_data(ttl=600, show_spinner=False)
def injury_report():
    """ESPN public injuries feed for the whole league."""
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    rows = []
    for team in r.json().get("injuries", []):
        for item in team.get("injuries", []):
            rows.append(
                {
                    "Team": team.get("displayName"),
                    "Player": item.get("athlete", {}).get("displayName"),
                    "Status": item.get("status"),
                    "Date": item.get("date", "")[:10],
                    "Details": item.get("shortComment", ""),
                }
            )
    return pd.DataFrame(rows)


@st.cache_data(ttl=600, show_spinner=False)
def nba_news(query=""):
    """ESPN NBA news RSS, optionally filtered by a player or team name."""
    feed = feedparser.parse("https://www.espn.com/espn/rss/nba/news")
    items = []
    for e in feed.entries:
        text = f"{e.get('title', '')} {e.get('summary', '')}".lower()
        if not query or query.lower() in text:
            items.append(
                {
                    "title": e.get("title"),
                    "link": e.get("link"),
                    "summary": e.get("summary", ""),
                    "published": e.get("published", ""),
                }
            )
    return items


def season_list(n=25):
    year = datetime.now().year if datetime.now().month >= 10 else datetime.now().year - 1
    return [f"{y}-{str(y + 1)[-2:]}" for y in range(year, year - n, -1)]


def style_chart(fig):
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=10, r=10, t=40, b=10),
        legend=dict(orientation="h", y=1.12),
    )
    return fig
