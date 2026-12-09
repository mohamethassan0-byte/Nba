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
    return 

# ------------------------------------------------------------------
# Sidebar: pick a player
# ------------------------------------------------------------------
players_df = all_players()
teams_df = all_teams()

st.sidebar.title("Controls")
only_active = st.sidebar.checkbox("Active players only", value=True)
pool = players_df[players_df["is_active"]] if only_active else players_df

names = pool["full_name"].tolist()
default_idx = names.index("Stephen Curry") if "Stephen Curry" in names else 0
player_name = st.sidebar.selectbox("Player", names, index=default_idx)
player_id = int(pool[pool["full_name"] == player_name]["id"].iloc[0])

st.sidebar.image(
    f"https://cdn.nba.com/headshots/nba/latest/1040x760/{player_id}.png",
    use_container_width=True,
)
st.sidebar.caption("Data: NBA.com via nba_api, ESPN public feeds.")

tab_profile, tab_log, tab_vs, tab_compare, tab_moves, tab_news = st.tabs(
    ["Profile", "Game log", "Versus a team", "Compare", "Trades and injuries", "News"]
)

# ------------------------------------------------------------------
# Tab 1: Profile and career
# ------------------------------------------------------------------
with tab_profile:
    try:
        with st.spinner("Loading profile..."):
            info = player_info(player_id).iloc[0]
            seasons_df, career_df = career_stats(player_id)

        st.header(player_name)
        a, b, c, d = st.columns(4)
        a.metric("Team", f"{info['TEAM_CITY']} {info['TEAM_NAME']}".strip() or "Free agent")
        b.metric("Position", info["POSITION"] or "n/a")
        c.metric("Height / Weight", f"{info['HEIGHT']} / {info['WEIGHT']} lb")
        d.metric("Jersey", f"#{info['JERSEY']}" if info["JERSEY"] else "n/a")

        e, f, g, h = st.columns(4)
        e.metric("Country", info["COUNTRY"] or "n/a")
        f.metric("College / School", info["SCHOOL"] or "n/a")
        draft_text = (
            f"{info['DRAFT_YEAR']} R{info['DRAFT_ROUND']} #{info['DRAFT_NUMBER']}"
            if str(info["DRAFT_YEAR"]).isdigit()
            else "Undrafted"
        )
        g.metric("Draft", draft_text)
        h.metric("Seasons played", info["SEASON_EXP"])

        if not career_df.empty:
            st.subheader("Career averages (regular season)")
            cr = career_df.iloc[0]
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("PPG", f"{cr['PTS']:.1f}")
            m2.metric("RPG", f"{cr['REB']:.1f}")
            m3.metric("APG", f"{cr['AST']:.1f}")
            m4.metric("FG%", f"{cr['FG_PCT'] * 100:.1f}")
            m5.metric("3P%", f"{cr['FG3_PCT'] * 100:.1f}")

        st.subheader("Season by season")
        stat = st.radio(
            "Stat", ["PTS", "REB", "AST", "STL", "BLK", "FG3M"], horizontal=True
        )
        fig = px.bar(
            seasons_df, x="SEASON_ID", y=stat, color=stat,
            color_continuous_scale=[[0, ACCENT2], [1, ACCENT]],
            labels={"SEASON_ID": "Season", stat: f"{stat} per game"},
        )
        st.plotly_chart(style_chart(fig), use_container_width=True)

        show_cols = ["SEASON_ID", "TEAM_ABBREVIATION", "GP", "MIN", "PTS", "REB", "AST",
                     "STL", "BLK", "FG_PCT", "FG3_PCT", "FT_PCT"]
        st.dataframe(seasons_df[show_cols], use_container_width=True, hide_index=True)

        teams_by_season = seasons_df.groupby("SEASON_ID")["TEAM_ABBREVIATION"].apply(list)
        movers = teams_by_season[teams_by_season.apply(len) > 1]
        if len(movers):
            st.subheader("Mid-season team changes")
            for season, tlist in movers.items():
                st.write(f"**{season}**: " + " -> ".join(t for t in tlist if t != "TOT"))
    except Exception as e:
        st.error(f"Could not load profile: {e}")

# ------------------------------------------------------------------
# Tab 2: Game log for one season (regular season, playoffs or both)
# ------------------------------------------------------------------
with tab_log:
    c1, c2 = st.columns(2)
    season = c1.selectbox("Season", season_list(), key="log_season")
    kind = c2.radio("Games", ["Regular Season", "Playoffs", "Both"], horizontal=True)
    try:
        types = ["Regular Season", "Playoffs"] if kind == "Both" else [kind]
        frames = [game_log(player_id, season, t) for t in types]
        log = pd.concat([f for f in frames if not f.empty], ignore_index=True) if any(
            not f.empty for f in frames
        ) else pd.DataFrame()

        if log.empty:
            st.info("No games found for that selection.")
        else:
            log = log.sort_values("GAME_DATE")
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Games", len(log))
            k2.metric("PPG", f"{log['PTS'].mean():.1f}")
            k3.metric("High", int(log["PTS"].max()))
            k4.metric("Win rate", f"{(log['WL'] == 'W').mean() * 100:.0f}%")

            fig = go.Figure()
            fig.add_bar(
                x=log["GAME_DATE"], y=log["PTS"], name="Points",
                marker_color=[GREEN if w == "W" else RED for w in log["WL"]],
                hovertext=log["MATCHUP"],
            )
            fig.add_scatter(
                x=log["GAME_DATE"], y=log["PTS"].rolling(10, min_periods=1).mean(),
                name="10-game average", line=dict(color=ACCENT, width=3),
            )
            fig.update_layout(title="Points per game (green = win, red = loss)")
            st.plotly_chart(style_chart(fig), use_container_width=True)

            cols = ["GAME_DATE", "TYPE", "MATCHUP", "WL", "MIN", "PTS", "REB", "AST",
                    "STL", "BLK", "FGM", "FGA", "FG3M", "FG3A", "PLUS_MINUS"]
            st.dataframe(
                log.sort_values("GAME_DATE", ascending=False)[cols],
                use_container_width=True, hide_index=True,
            )
    except Exception as e:
        st.error(f"Could not load game log: {e}")

# ------------------------------------------------------------------
# Tab 3: Player versus a specific team, game by game
# ------------------------------------------------------------------
with tab_vs:
    st.subheader(f"{player_name} against a specific team")
    team_names = teams_df.sort_values("full_name")["full_name"].tolist()
    v1, v2, v3 = st.columns([2, 1, 1])
    opp_name = v1.selectbox(
        "Opponent", team_names,
        index=team_names.index("Brooklyn Nets") if "Brooklyn Nets" in team_names else 0,
    )
    years = v2.slider("Seasons to search", 1, 15, 6)
    playoffs = v3.checkbox("Include playoffs", value=True)
    opp_abbr = teams_df[teams_df["full_name"] == opp_name]["abbreviation"].iloc[0]

    if st.button("Load games", type="primary"):
        with st.spinner(f"Searching {years} seasons of games vs {opp_name}..."):
            vs = all_games_vs_team(player_id, opp_abbr, years, playoffs)
        st.session_state["vs_result"] = (player_name, opp_name, vs)

    saved = st.session_state.get("vs_result")
    if saved and saved[0] == player_name and saved[1] == opp_name:
        vs = saved[2]
        if vs.empty:
            st.info("No games found in that range.")
        else:
            t1, t2, t3, t4, t5 = st.columns(5)
            t1.metric("Games", len(vs))
            t2.metric("Total points", int(vs["PTS"].sum()))
            t3.metric("Avg points", f"{vs['PTS'].mean():.1f}")
            t4.metric("Best game", int(vs["PTS"].max()))
            t5.metric("Record", f"{(vs['WL'] == 'W').sum()}-{(vs['WL'] == 'L').sum()}")

            chart_df = vs.sort_values("GAME_DATE")
            fig = px.bar(
                chart_df, x="GAME_DATE", y="PTS", color="TYPE",
                color_discrete_map={"Regular Season": ACCENT2, "Playoffs": ACCENT},
                hover_data=["MATCHUP", "WL", "REB", "AST"],
                title=f"{player_name} points vs {opp_name}",
            )
            fig.add_hline(
                y=vs["PTS"].mean(), line_dash="dash", line_color="#F5F5F5",
                annotation_text="average",
            )
            st.plotly_chart(style_chart(fig), use_container_width=True)

            cols = ["GAME_DATE", "SEASON", "TYPE", "MATCHUP", "WL", "MIN", "PTS",
                    "REB", "AST", "STL", "BLK", "FG3M", "PLUS_MINUS"]
            st.dataframe(vs[cols], use_container_width=True, hide_index=True)
    else:
        st.caption("Pick an opponent and tap Load games. Searching many seasons takes a minute.")

# ------------------------------------------------------------------
# Tab 4: Compare two players
# ------------------------------------------------------------------
with tab_compare:
    st.subheader("Compare two players")
    other_default = names.index("LeBron James") if "LeBron James" in names else 1
    other_name = st.selectbox("Second player", names, index=other_default, key="cmp")
    other_id = int(pool[pool["full_name"] == other_name]["id"].iloc[0])
    try:
        _, c_a = career_stats(player_id)
        _, c_b = career_stats(other_id)
        stats = ["PTS", "REB", "AST", "STL", "BLK"]
        va = [float(c_a.iloc[0][s]) for s in stats]
        vb = [float(c_b.iloc[0][s]) for s in stats]

        fig = go.Figure()
        fig.add_trace(go.Scatterpolar(r=va + va[:1], theta=stats + stats[:1],
                                      fill="toself", name=player_name, line_color=ACCENT))
        fig.add_trace(go.Scatterpolar(r=vb + vb[:1], theta=stats + stats[:1],
                                      fill="toself", name=other_name, line_color=ACCENT2))
        fig.update_layout(title="Career per-game averages")
        st.plotly_chart(style_chart(fig), use_container_width=True)

        table = pd.DataFrame({
            "Stat": ["Games", "PPG", "RPG", "APG", "SPG", "BPG", "FG%", "3P%", "FT%"],
            player_name: [c_a.iloc[0][k] for k in ["GP", "PTS", "REB", "AST", "STL", "BLK"]]
            + [round(c_a.iloc[0][k] * 100, 1) for k in ["FG_PCT", "FG3_PCT", "FT_PCT"]],
            other_name: [c_b.iloc[0][k] for k in ["GP", "PTS", "REB", "AST", "STL", "BLK"]]
            + [round(c_b.iloc[0][k] * 100, 1) for k in ["FG_PCT", "FG3_PCT", "FT_PCT"]],
        })
        st.dataframe(table, use_container_width=True, hide_index=True)

        st.markdown("**Season-by-season points**")
        sa, _ = career_stats(player_id)
        sb, _ = career_stats(other_id)
        sa["Player"], sb["Player"] = player_name, other_name
        both = pd.concat([sa, sb])
        both = both[both["TEAM_ABBREVIATION"] != "TOT"]
        fig2 = px.line(
            both, x="SEASON_ID", y="PTS", color="Player", markers=True,
            color_discrete_sequence=[ACCENT, ACCENT2],
        )
        st.plotly_chart(style_chart(fig2), use_container_width=True)
    except Exception as e:
        st.error(f"Could not compare players: {e}")

# ------------------------------------------------------------------
# Tab 5: Trades and injuries
# ------------------------------------------------------------------
with tab_moves:
    left, right = st.columns(2)
    with left:
        st.subheader("Trades and signings")
        only_player = st.checkbox(f"Only {player_name}", value=False)
        try:
            tx = recent_transactions()
            if only_player:
                tx = tx[tx["TRANSACTION_DESCRIPTION"].str.contains(
                    player_name.split()[-1], case=False, na=False)]
            show = tx[["TRANSACTION_DATE", "TEAM_NAME", "TRANSACTION_TYPE",
                       "TRANSACTION_DESCRIPTION"]].head(200)
            st.dataframe(show, use_container_width=True, hide_index=True, height=480)
        except Exception as e:
            st.warning(f"Transactions feed unavailable right now: {e}")
    with right:
        st.subheader("Injury report")
        try:
            inj = injury_report()
            mine = inj[inj["Player"].str.lower() == player_name.lower()]
            if len(mine):
                row = mine.iloc[0]
                st.error(f"{player_name}: {row['Status']} - {row['Details']}")
            else:
                st.success(f"{player_name} is not on the injury report.")
            team_filter = st.selectbox(
                "Filter by team", ["All teams"] + sorted(inj["Team"].dropna().unique())
            )
            view = inj if team_filter == "All teams" else inj[inj["Team"] == team_filter]
            st.dataframe(view, use_container_width=True, hide_index=True, height=400)
        except Exception as e:
            st.warning(f"Injury feed unavailable right now: {e}")

# ------------------------------------------------------------------
# Tab 6: News
# ------------------------------------------------------------------
with tab_news:
    st.subheader("NBA news")
    mode = st.radio("Show", [f"About {player_name}", "All NBA news"], horizontal=True)
    try:
        query = player_name.split()[-1] if mode.startswith("About") else ""
        items = nba_news(query)
        if not items:
            st.info("No matching headlines right now. Try All NBA news.")
        for it in items[:25]:
            st.markdown(
                f'<div class="news-card"><a href="{it["link"]}" target="_blank">{it["title"]}</a>'
                f'<br><small>{it["published"]}</small></div>',
                unsafe_allow_html=True,
            )
    except Exception as e:
        st.warning(f"News feed unavailable right now: {e}")

st.caption(f"Last loaded: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
