import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import json
import os
import re
import io
import math
import time
import base64
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
import email.utils
import imaplib
import smtplib
from email.header import decode_header
from email.message import EmailMessage
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor

try:
  from google import genai
  from google.genai import types as genai_types
  HAS_GOOGLE_GENAI = True
except Exception:
  genai = None
  genai_types = None
  HAS_GOOGLE_GENAI = False

try:
  st.set_option("client.toolbarMode", "minimal")
except Exception:
  pass

st.set_page_config(
  page_title="Quality Momentum & TCT Cockpit",
  layout="wide",
  initial_sidebar_state="expanded"
)

# --- SILENT MULTI-USER URL ROUTING (?user=name) & PERSISTENT FILES ---
if "active_user" not in st.session_state:
  st.session_state["active_user"] = ""

raw_user_q = st.query_params.get("user", "")
if raw_user_q:
  clean_u = "".join(c for c in str(raw_user_q).strip().lower() if c.isalnum() or c in ("_", "-"))
  if clean_u:
    st.session_state["active_user"] = clean_u

ACTIVE_USER = st.session_state.get("active_user", "")
if ACTIVE_USER and st.query_params.get("user") != ACTIVE_USER:
  st.query_params["user"] = ACTIVE_USER

USER_SUFFIX = f"_{ACTIVE_USER}" if ACTIVE_USER else ""
STATE_FILE = f"alert_state{USER_SUFFIX}.json"
DATA_FILE = f"watchlists{USER_SUFFIX}.json"
POSITIONS_FILE = f"positions{USER_SUFFIX}.json"
LEDGER_FILE = f"trade_ledger{USER_SUFFIX}.json"
OPTIONS_RADAR_FILE = f"options_radar{USER_SUFFIX}.json"
OPTIONS_POSITIONS_FILE = f"options_positions{USER_SUFFIX}.json"
OPTIONS_LEDGER_FILE = f"options_ledger{USER_SUFFIX}.json"
SETTINGS_FILE = f"settings{USER_SUFFIX}.json"
UI_STATE_FILE = f"ui_state{USER_SUFFIX}.json"
REPORT_CACHE_FILE = f"strategist_report{USER_SUFFIX}.json"


def get_target_repo():
  try:
    if "TARGET_REPO" in st.secrets:
      val = str(st.secrets["TARGET_REPO"]).strip()
      if val:
        return val
  except Exception:
    pass
  return os.environ.get("TARGET_REPO", "lingpesos-web/quality-momentum").strip()


GITHUB_REPO = get_target_repo()
GITHUB_BRANCH = "main"


def load_json(filepath, default):
  if os.path.exists(filepath):
    try:
      with open(filepath, "r") as f:
        data = json.load(f)
        if isinstance(data, dict) or isinstance(data, list):
          return data
    except Exception:
      pass
  return default


def save_json(filepath, data):
  try:
    with open(filepath, "w") as f:
      json.dump(data, f, indent=2)
  except Exception:
    pass


VALID_NAV_TABS = [
  "Dashboard",
  "Active Positions",
  "Options",
  "Live Real-Time Quotes",
  "Screener",
  "Watchlist",
  "Commodities, Metals, Crypto & FX",
  "Asia & Europe Macro & Puts Radar",
  "AI Macro & Trade Co-Pilot",
  "News & Earnings",
  "Settings"
]

DEFAULT_UI_STATE = {
  "nav_radio": "Dashboard",
  "wl_folder": "Active Portfolio",
  "live_folder": "Active Portfolio",
  "wl_preset_filter": "ALL",
  "screener_tickers": None,
  "screener_title": None
}
saved_ui = load_json(UI_STATE_FILE, DEFAULT_UI_STATE)
if not isinstance(saved_ui, dict):
  saved_ui = dict(DEFAULT_UI_STATE)
if saved_ui.get("nav_radio") == "Precious Metals, Crypto & Currency":
  saved_ui["nav_radio"] = "Commodities, Metals, Crypto & FX"
if saved_ui.get("nav_radio") not in VALID_NAV_TABS:
  saved_ui["nav_radio"] = "Dashboard"

# --- INITIALIZE SESSION STATE & URL ROUTING ---
for k, v in [
  ("inspect_symbol", None),
  ("rt_chart_symbol", None),
  ("nav_radio", saved_ui.get("nav_radio", "Dashboard")),
  ("wl_folder_radio", saved_ui.get("wl_folder", "Active Portfolio")),
  ("live_folder_sel", saved_ui.get("live_folder", "Active Portfolio")),
  ("screener_matches", None),
  ("screener_tickers", saved_ui.get("screener_tickers", None)),
  ("screener_title", saved_ui.get("screener_title", None)),
  ("wl_preset_filter", saved_ui.get("wl_preset_filter", "ALL")),
  ("last_good_data", {}),
  ("chat_messages", []),
  ("dossier_chats", {}),
  ("sds_videos", []),
  ("strategist_report", ""),
  ("strategist_report_title", ""),
  ("opt_scan_results", None),
  ("opt_scan_all_liquid", []),
  ("opt_scan_meta", {}),
  ("opt_scan_label", ""),
  ("opt_scan_source_last", ""),
  ("opt_chain_cache", {}),
  ("earnings_cache_store", {}),
  ("earnings_refresh_nonce", 0),
  ("live_sort_sel", "Rank: Action Signal (Buy First)"),
  ("live_auto_ref_sel", "Auto: 60s"),
  ("live_edit_mode", False),
  ("live_refresh_nonce", 0),
  ("asia_eu_ai_report", ""),
  ("asia_eu_ai_report_title", ""),
  ("latest_alerts_cache", [])
]:
  if k not in st.session_state:
    st.session_state[k] = v


def persist_ui_state():
  save_json(UI_STATE_FILE, {
    "nav_radio": st.session_state.get("nav_radio", "Dashboard"),
    "wl_folder": st.session_state.get("wl_folder_radio", "Active Portfolio"),
    "live_folder": st.session_state.get("live_folder_sel", "Active Portfolio"),
    "wl_preset_filter": st.session_state.get("wl_preset_filter", "ALL"),
    "screener_tickers": st.session_state.get("screener_tickers", None),
    "screener_title": st.session_state.get("screener_title", None)
  })


def _reset_transient_query_params():
  st.query_params.clear()
  if ACTIVE_USER:
    st.query_params["user"] = ACTIVE_USER


if "inspect" in st.query_params:
  clicked_sym = st.query_params.get("inspect", "").strip().upper()
  if clicked_sym:
    st.session_state.inspect_symbol = clicked_sym
  _reset_transient_query_params()

if "rt_chart" in st.query_params:
  rt_sym = st.query_params.get("rt_chart", "").strip().upper()
  if rt_sym:
    st.session_state.rt_chart_symbol = rt_sym
    st.session_state.inspect_symbol = None
    st.session_state.nav_radio = "Live Real-Time Quotes"
    persist_ui_state()
  _reset_transient_query_params()


def clear_inspection():
  st.session_state.inspect_symbol = None
  if "inspect" in st.query_params or "rt_chart" in st.query_params:
    _reset_transient_query_params()
  persist_ui_state()


# --- STYLE A: REFINED EDITORIAL TERMINAL (ZERO-EMOJI INSTITUTIONAL TYPOGRAPHY) ---
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,600;1,6..72,400&family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500;600;700&display=swap');
.stApp{background-color:#fbf9f4 !important;color:#1a1a1a !important;font-family:'Inter', sans-serif;}
[data-testid="stSidebar"]{background-color:#0f291e !important;border-right:1px solid #1c3d2f;}
[data-testid="stSidebar"] *{color:#e2e8f0 !important;}
[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label{padding:6px 10px;border-radius:5px;margin-bottom:2px;font-size:0.86rem;transition:all 0.15s;}
[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label:hover{background-color:#183d2e;}
h1, h2, h3{font-family:'Newsreader', Georgia, serif !important;font-weight:600 !important;color:#0f291e !important;letter-spacing:-0.01em;}
h1{font-size:1.65rem !important;margin-bottom:0.45rem !important;}
h2{font-size:1.30rem !important;margin-bottom:0.35rem !important;}
h3{font-size:1.08rem !important;margin-bottom:0.30rem !important;}
.num{font-family:'JetBrains Mono','Inter',monospace;font-variant-numeric:tabular-nums;}
.macro-container{display:flex;flex-wrap:nowrap;gap:4px;overflow-x:auto;padding-bottom:3px;margin-bottom:6px;width:100%;}
.macro-card{flex:1 1 0px;min-width:72px;background:#ffffff;border:1px solid #e2dcd0;border-radius:6px;padding:4px 3px;text-align:center;box-shadow:0 1px 2px rgba(0,0,0,0.02);line-height:1.20;}
.macro-title{font-size:0.62rem;color:#64748b;text-transform:uppercase;font-weight:700;letter-spacing:0.02em;white-space:nowrap;}
.macro-price{font-size:0.86rem;font-weight:800;color:#111827;margin:1px 0;white-space:nowrap;font-variant-numeric:tabular-nums;}
.tick-pos{color:#15803d;font-size:0.66rem;font-weight:700;white-space:nowrap;font-variant-numeric:tabular-nums;}
.tick-neg{color:#b91c1c;font-size:0.66rem;font-weight:700;white-space:nowrap;font-variant-numeric:tabular-nums;}
@keyframes pulseAlert{0%{box-shadow:0 0 0 0 rgba(239,68,68,0.65);}70%{box-shadow:0 0 0 8px rgba(239,68,68,0);}100%{box-shadow:0 0 0 0 rgba(239,68,68,0);}}
@keyframes pulseOpp{0%{box-shadow:0 0 0 0 rgba(197,160,89,0.75);}70%{box-shadow:0 0 0 8px rgba(197,160,89,0);}100%{box-shadow:0 0 0 0 rgba(197,160,89,0);}}
.sb-alert-box{border-radius:6px;padding:7px 9px;margin:4px 0 10px 0;font-size:0.72rem;line-height:1.35;font-weight:700;}
.sb-alert-crit{background:#7f1d1d;border:1px solid #f87171;color:#fef2f2 !important;animation:pulseAlert 1.9s infinite;}
.sb-alert-opp{background:#14532d;border:1px solid #c5a059;color:#f0fdf4 !important;animation:pulseOpp 2.2s infinite;}
.alert-card{background:#ffffff;border:1px solid #e2dcd0;border-left:4px solid #0f291e;border-radius:6px;padding:8px 12px;margin-bottom:7px;font-size:0.82rem;line-height:1.4;}
.alert-crit{border-left-color:#b91c1c;background:#fef2f2;}
.alert-opp{border-left-color:#15803d;background:#f0fdf4;}
.alert-watch{border-left-color:#d97706;background:#fffbeb;}
.vxn-gauge-grid{display:grid;grid-template-columns:repeat(4, minmax(0, 1fr));gap:6px;margin:8px 0 12px 0;}
@media (max-width:900px){.vxn-gauge-grid{grid-template-columns:repeat(2, minmax(0, 1fr));}}
.vxn-zone-card{border-radius:6px;padding:8px 10px;border:1px solid #e2dcd0;background:#ffffff;font-size:0.75rem;line-height:1.35;}
.vxn-zone-active{border:2px solid #0f291e;box-shadow:0 2px 6px rgba(15,41,30,0.14);}
.risk-strip{display:grid;grid-template-columns:repeat(5, minmax(0, 1fr));gap:8px;background:#0f291e;color:#f4efe6;border-radius:8px;padding:9px 14px;margin-bottom:12px;border:1px solid #1e4232;}
@media (max-width:900px){.risk-strip{grid-template-columns:repeat(2, minmax(0, 1fr));}}
.risk-item-lbl{font-size:0.64rem;text-transform:uppercase;letter-spacing:0.07em;color:#c5a059;font-weight:700;}
.risk-item-val{font-size:0.98rem;font-weight:700;color:#ffffff;font-variant-numeric:tabular-nums;margin-top:2px;}
.risk-item-sub{font-size:0.70rem;color:#cbd5e1;font-variant-numeric:tabular-nums;}
.stock-card{background:#ffffff;border:1px solid #e2dcd0;border-radius:8px;padding:10px 13px;margin-bottom:9px;box-shadow:0 1px 3px rgba(0,0,0,0.02);}
.ticker-link{font-size:1.08rem;font-weight:800;color:#0f291e !important;text-decoration:none !important;border-bottom:2px solid #c5a059;padding-bottom:1px;letter-spacing:0.01em;}
.ticker-link:hover{color:#15803d !important;border-bottom-color:#15803d;background-color:#f0fdf4;border-radius:3px;padding:1px 4px;}
.hero-ticker-link{font-size:1.65rem;font-weight:800;color:#ffffff !important;text-decoration:none !important;border-bottom:2px solid #c5a059;padding-bottom:1px;}
.badge{display:inline-block;padding:1px 7px;border-radius:3px;font-size:0.65rem;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;line-height:1.45;vertical-align:middle;}
.badge-breakout{background:#dcfce7;color:#14532d;border:1px solid #86efac;}
.badge-trend{background:#dbeafe;color:#1e3a8a;border:1px solid #93c5fd;}
.badge-candidate{background:#fef9c3;color:#854d0e;border:1px solid #fde047;}
.badge-caution{background:#fee2e2;color:#991b1b;border:1px solid #fca5a5;}
.badge-tct-buy{background:#0f5132;color:#ffffff;}
.badge-tct-watch{background:#fef3c7;color:#92400e;border:1px solid #f59e0b;}
.badge-tct-sell{background:#991b1b;color:#ffffff;}
.badge-rs-lead{background:#ecfdf5;color:#065f46;border:1px solid #6ee7b7;}
.badge-rs-lag{background:#f4f4f5;color:#52525b;border:1px solid #e4e4e7;}
.badge-earn-warn{background:#fff7ed;color:#c2410c;border:1px solid #fb923c;font-weight:700;}
.badge-pill-sig{display:inline-block;padding:2px 6px;border-radius:3px;font-size:0.66rem;font-weight:800;letter-spacing:0.03em;text-transform:uppercase;white-space:nowrap;}
.pill{display:inline-flex;align-items:center;background:#ebe6dc;color:#0f291e !important;text-decoration:none !important;padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:700;margin-right:4px;margin-bottom:4px;border:1px solid #d6cfc2;}
.pill:hover{background:#d6cfc2;}
.scroll-news-box{max-height:520px;overflow-y:auto;padding-right:4px;}
.ticker-news-badge{background:#ecfdf5;color:#065f46;border:1px solid #a7f3d0;padding:1px 5px;border-radius:3px;font-weight:700;font-size:0.68rem;margin-right:5px;}
.age-badge{background:#f1f5f9;color:#334155;padding:1px 5px;border-radius:3px;font-weight:600;font-size:0.66rem;margin-left:5px;}
.trade-ticket{background:#f7f4ec;border:1px solid #e2dcd0;border-radius:6px;padding:7px 10px;margin-top:6px;font-size:0.76rem;font-variant-numeric:tabular-nums;}
.live-status-bar{display:flex;align-items:center;gap:10px;font-size:0.80rem;color:#334155;font-weight:600;padding:4px 0;}
.live-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#15803d;}
/* DENSE 2-COLUMN LIVE WATCHBOARD TABLE */
.live-board-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;width:100%;margin-top:2px;}
@media (max-width:900px){.live-board-grid{grid-template-columns:1fr;}}
.live-quote-table{width:100%;border-collapse:collapse;background:#ffffff;border:1px solid #d4cec3;border-radius:6px;overflow:hidden;font-size:1.02rem;table-layout:auto;}
.live-quote-table thead th{background:#0f291e;color:#f4efe6;font-weight:700;font-size:0.74rem;text-transform:uppercase;letter-spacing:0.04em;padding:5px 6px;text-align:right;white-space:nowrap;}
.live-quote-table thead th:nth-child(1), .live-quote-table thead th:nth-child(2){text-align:left;}
.live-quote-table tbody tr{border-bottom:1px solid #eae5dc;line-height:1.22;}
.live-quote-table tbody tr:nth-child(even){background-color:#faf8f5;}
.live-quote-table tbody tr:hover{background-color:#ecfdf5;}
.live-quote-table td{padding:4px 6px;text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums;}
.live-quote-table td:nth-child(1){text-align:left;padding-left:6px;padding-right:4px;}
.live-quote-table td:nth-child(2){text-align:left;font-weight:800;padding-left:4px;padding-right:4px;}
.rt-sym-link{color:#0f291e !important;text-decoration:none !important;font-weight:800;font-size:1.06rem;border-bottom:2px solid #c5a059;}
.rt-sym-link:hover{color:#15803d !important;background:#dcfce7;padding:1px 4px;border-radius:3px;}
.rt-price-link{text-decoration:none !important;font-weight:800;border-bottom:1px dashed rgba(15,41,30,0.35);padding-bottom:1px;}
.rt-price-link:hover{background:#dcfce7;padding:1px 4px;border-radius:3px;}
.chat-bubble-user{background:#0f291e;color:#f8fafc;border-radius:8px;padding:8px 12px;margin:5px 0 5px 12%;font-size:0.84rem;line-height:1.45;}
.chat-bubble-ai{background:#ffffff;color:#1a1a1a;border:1px solid #dcd6cb;border-left:3px solid #c5a059;border-radius:8px;padding:9px 12px;margin:5px 4% 8px 0;font-size:0.84rem;line-height:1.50;}
[data-testid="InputInstructions"]{display:none !important;}
[data-testid="stToolbarActions"],[data-testid="stActionButtonIcon"],[data-testid="stHeaderActionElements"],[data-testid="manage-app-button"],[data-testid="stMainMenu"],.stDeployButton,.stAppDeployButton,header a[href*="github.com"],div[class*="viewerBadge"],a[class*="viewerBadge"],div[class*="StatusWidget"]{display:none !important;visibility:hidden !important;}
</style>
""", unsafe_allow_html=True)

# --- WATCHLISTS & GITHUB AUTO-SYNC ---
DEFAULT_WATCHLISTS = {
  "Active Portfolio": [
    "SLV", "VRT", "COHR", "SKHY", "SNDK", "MU", "DRAM", "HOOD", "SOFI",
    "PLTR", "GLW", "LRCX", "MRVL", "CLS", "CRCL", "LITE", "ADPT", "SPCX",
    "STX", "WDC", "TEM", "IREN", "CBRS", "CDE", "SOXL", "IONQ", "QUBT",
    "AMD", "APP", "COIN", "MSTR", "CRDO", "NVDA"
  ],
  "Opportunity Radar": ["PLTR", "MU", "HOOD", "LRCX", "SOFI", "MRVL", "AVGO", "COST"],
  "Options Radar": ["MSFT", "NVDA", "APP", "AXP", "ABBV", "AMD", "MU", "PLTR", "AVGO", "COHR", "VRT", "HOOD", "ADPT"],
  "Special Case Stocks": ["COIN", "MSTR", "SOXL", "IONQ"],
  "Active Positions": []
}


def get_github_token():
  try:
    if "GITHUB_TOKEN" in st.secrets:
      return str(st.secrets["GITHUB_TOKEN"]).strip()
  except Exception:
    pass
  return os.environ.get("GITHUB_TOKEN", "").strip()


def sync_file_to_github(data, filename):
  save_json(filename, data)
  token = get_github_token()
  target_repo = get_target_repo()
  if not token:
    return False, f"Saved locally (Add GITHUB_TOKEN in Streamlit Secrets for permanent cloud sync of {filename})."
  api_url = f"https://api.github.com/repos/{target_repo}/contents/{filename}"
  headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json", "User-Agent": "Quality-Momentum-Cockpit"}
  try:
    sha = None
    try:
      with urllib.request.urlopen(urllib.request.Request(f"{api_url}?ref={GITHUB_BRANCH}", headers=headers), timeout=6) as resp:
        sha = json.loads(resp.read().decode("utf-8")).get("sha")
    except Exception:
      pass
    payload = {
      "message": f"Auto-sync {filename} ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
      "content": base64.b64encode(json.dumps(data, indent=2).encode("utf-8")).decode("utf-8"),
      "branch": GITHUB_BRANCH
    }
    if sha:
      payload["sha"] = sha
    req_put = urllib.request.Request(api_url, data=json.dumps(payload).encode("utf-8"), headers={**headers, "Content-Type": "application/json"}, method="PUT")
    with urllib.request.urlopen(req_put, timeout=8) as resp:
      if resp.status in (200, 201):
        return True, f"Permanently synced to GitHub {filename}."
  except Exception as e:
    return False, f"Saved locally (GitHub sync error: {str(e)[:60]})"
  return False, "Saved locally."


watchlists = load_json(DATA_FILE, DEFAULT_WATCHLISTS)
for k_def, v_def in DEFAULT_WATCHLISTS.items():
  if k_def not in watchlists or not isinstance(watchlists[k_def], list):
    watchlists[k_def] = v_def
positions = load_json(POSITIONS_FILE, [])
trade_ledger = load_json(LEDGER_FILE, [])
if not isinstance(trade_ledger, list):
  trade_ledger = []
options_positions = load_json(OPTIONS_POSITIONS_FILE, [])
if not isinstance(options_positions, list):
  options_positions = []
options_ledger = load_json(OPTIONS_LEDGER_FILE, [])
if not isinstance(options_ledger, list):
  options_ledger = []


def get_all_monitored_tickers():
  combined = []
  for folder_syms in watchlists.values():
    if isinstance(folder_syms, list):
      combined.extend([str(s).strip().upper() for s in folder_syms if str(s).strip()])
  return list(dict.fromkeys(combined))


DEFAULT_NTFY_TOPIC = "2026_USstockspicks" if not ACTIVE_USER else f"stocks_{ACTIVE_USER}"
AI_MODEL_CHOICES = ["Flash", "Hydrogen", "Neon"]
AI_MODEL_ID_MAP = {
  "Flash": "gemini-3.8-flash",
  "Hydrogen": "gemini-4-hydrogen",
  "Neon": "gemini-4-neon"
}
AI_THINKING_CHOICES = ["High Thinking", "Medium Thinking", "Low Thinking (Fast)"]
AI_THINKING_LEVEL_MAP = {
  "High Thinking": "HIGH",
  "Medium Thinking": "MEDIUM",
  "Low Thinking (Fast)": "LOW"
}

settings = load_json(SETTINGS_FILE, {
  "w_fund": 40, "w_tech": 40, "w_mom": 20, "account_size": 100000,
  "news_limit": 60, "max_news_age_hours": 72, "alert_breakout": True, "alert_support": True,
  "notif_channel": "ntfy Push", "ntfy_topic": DEFAULT_NTFY_TOPIC,
  "tg_bot_token": "", "tg_chat_id": "",
  "ai_model": "Flash", "ai_thinking_mode": "High Thinking", "ai_web_search": True
})
for k_s, v_s in [
  ("account_size", 100000), ("news_limit", 60), ("max_news_age_hours", 72),
  ("w_fund", 40), ("w_tech", 40), ("w_mom", 20),
  ("notif_channel", "ntfy Push"), ("ntfy_topic", DEFAULT_NTFY_TOPIC),
  ("tg_bot_token", ""), ("tg_chat_id", ""),
  ("ai_model", "Flash"), ("ai_thinking_mode", "High Thinking"), ("ai_web_search", True)
]:
  if k_s not in settings:
    settings[k_s] = v_s
if settings.get("ai_model") in ("Argon", "gemini-4-argon"):
  settings["ai_model"] = "Neon"
elif settings.get("ai_model") == "gemini-4-hydrogen":
  settings["ai_model"] = "Hydrogen"
elif settings.get("ai_model") == "gemini-3.8-flash":
  settings["ai_model"] = "Flash"
if settings.get("ai_model") not in AI_MODEL_CHOICES:
  settings["ai_model"] = "Flash"
if settings.get("ai_thinking_mode") not in AI_THINKING_CHOICES:
  settings["ai_thinking_mode"] = "High Thinking"


def get_active_ai_config():
  m_lbl = settings.get("ai_model", "Flash")
  if m_lbl not in AI_MODEL_CHOICES:
    m_lbl = "Flash"
  t_lbl = settings.get("ai_thinking_mode", "High Thinking")
  if t_lbl not in AI_THINKING_CHOICES:
    t_lbl = "High Thinking"
  w_search = bool(settings.get("ai_web_search", True))
  return m_lbl, AI_MODEL_ID_MAP[m_lbl], t_lbl, AI_THINKING_LEVEL_MAP[t_lbl], w_search


def send_ntfy_alert(message, title="Daily Portfolio Briefing"):
  ch = settings.get("notif_channel", "ntfy Push")
  if ch == "Disabled (In-App Toast Only)":
    return True, "External push disabled (In-App Toast Only mode)."
  statuses = []
  any_ok = False
  ascii_title = title.encode("ascii", "ignore").decode("ascii").strip() or "Market Alert"

  if ch in ("ntfy Push", "Both ntfy & Telegram"):
    topic = str(settings.get("ntfy_topic", "")).strip()
    if topic:
      try:
        req = urllib.request.Request(
          f"https://ntfy.sh/{urllib.parse.quote(topic)}",
          data=message.encode("utf-8"),
          headers={
            "Title": ascii_title,
            "Priority": "high",
            "Content-Type": "text/plain; charset=utf-8"
          },
          method="POST"
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
          any_ok = True
          statuses.append(f"ntfy '{topic}' (HTTP {resp.status})")
      except Exception as e:
        statuses.append(f"ntfy error: {str(e)[:60]}")
    else:
      statuses.append("ntfy topic is empty")

  if ch in ("Telegram Bot", "Both ntfy & Telegram"):
    tg_token = str(settings.get("tg_bot_token", "")).strip()
    tg_chat = str(settings.get("tg_chat_id", "")).strip()
    if tg_token and tg_chat:
      try:
        tg_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        tg_payload = json.dumps({
          "chat_id": tg_chat,
          "text": f"*{title}*\n{message}",
          "parse_mode": "Markdown"
        }).encode("utf-8")
        req_tg = urllib.request.Request(
          tg_url,
          data=tg_payload,
          headers={"Content-Type": "application/json"},
          method="POST"
        )
        with urllib.request.urlopen(req_tg, timeout=8) as resp_tg:
          any_ok = True
          statuses.append(f"Telegram (HTTP {resp_tg.status})")
      except Exception as e:
        statuses.append(f"Telegram error: {str(e)[:60]}")
    else:
      statuses.append("Telegram Bot Token or Chat ID missing")

  return any_ok, " | ".join(statuses) if statuses else "No notification channel configured."


GICS_SECTORS = {
  "AI, Semiconductors & Hardware": [
    "NVDA", "AVGO", "AMD", "MU", "TSM", "ASML", "AMAT", "LRCX", "KLAC", "MRVL",
    "ARM", "QCOM", "TXN", "ADI", "ON", "MPWR", "NXPI", "MCHP", "TER", "ENTG",
    "CRDO", "VRT", "COHR", "LITE", "CIEN", "FN", "ANET", "SMCI", "DELL", "HPE",
    "SNDK", "STX", "WDC", "NTAP", "PSTG", "GLW", "CLS", "JBL", "FLEX", "APH"
  ],
  "Software, Cloud & Cybersecurity": [
    "MSFT", "ORCL", "CRM", "ADBE", "NOW", "INTU", "PLTR", "APP", "SNOW", "PANW",
    "CRWD", "FTNT", "ZS", "NET", "DDOG", "MDB", "TEAM", "WDAY", "HUBS", "TTD",
    "IOT", "DUOL", "MNDY", "PATH", "CFLT", "GTLB", "S", "OKTA", "CYBR", "DOCU"
  ],
  "Quantum, Space & Next-Gen Tech": [
    "IONQ", "QUBT", "RGTI", "QBTS", "ARQQ", "RKLB", "ASTS", "LUNR", "PL", "SPIR",
    "JOBY", "ACHR", "SERV", "SOUN", "BBAI", "SYM", "UPST", "AFRM", "RDDT", "ALAB"
  ],
  "Crypto, Fintech & Financials": [
    "COIN", "MSTR", "HOOD", "SOFI", "PYPL", "MARA", "RIOT", "CLSK", "IREN", "CORZ",
    "HUT", "WULF", "CIFR", "JPM", "GS", "MS", "BLK", "BX", "KKR", "APO",
    "ARES", "V", "MA", "AXP", "BAC", "WFC", "C", "SCHW"
  ],
  "Communication & Internet Leaders": [
    "GOOGL", "META", "NFLX", "AMZN", "AAPL", "TSLA", "SPOT", "UBER", "DASH", "ABNB",
    "BKNG", "EXPE", "TMUS", "DIS", "CMCSA", "RBLX", "U", "EA", "TTWO", "PINS"
  ],
  "Energy, Nuclear & Precious Metals": [
    "CEG", "VST", "NRG", "TLN", "OKLO", "SMR", "CCJ", "UEC", "NXE", "DNN",
    "NEE", "SO", "DUK", "GEV", "XOM", "CVX", "COP", "EOG", "SLB", "HAL",
    "NEM", "AEM", "WPM", "FNV", "PAAS", "AG", "CDE", "HL", "FCX", "SLV", "GLD"
  ],
  "Industrials, Defense & Infrastructure": [
    "GE", "CAT", "ETN", "PWR", "EME", "FIX", "URI", "PH", "TT", "CARR",
    "RTX", "LMT", "NOC", "GD", "LHX", "HII", "AXON", "TDG", "HEI", "HWM",
    "UNP", "CSX", "FDX", "UPS", "DE", "HON", "WM", "RSG"
  ],
  "Health Care & Biotech Innovators": [
    "LLY", "NVO", "VRTX", "REGN", "AMGN", "GILD", "ISRG", "SYK", "BSX", "MDT",
    "ABT", "TMO", "DHR", "UNH", "ELV", "CI", "HCA", "IDXX", "DXCM", "PODD",
    "ADPT", "TEM", "EXAS", "NTRA", "GH", "TWST", "CRSP", "NTLA", "BEAM", "VKTX"
  ],
  "Consumer & Retail Powerhouses": [
    "WMT", "COST", "TGT", "HD", "LOW", "TJX", "ROST", "NKE", "ONON", "DECK",
    "LULU", "SBUX", "CMG", "CAVA", "SHAK", "MCD", "YUM", "DPZ", "PG", "KO", "PEP", "PM"
  ],
  "Indexes, Commodities, Metals & Crypto": [
    "^GSPC", "^DJI", "^IXIC", "GC=F", "SI=F", "HG=F", "PL=F", "GLD", "SLV",
    "CL=F", "BZ=F", "NG=F", "URA", "USO", "ZW=F", "ZC=F", "ZS=F",
    "BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DX-Y.NYB", "JPY=X", "EURUSD=X"
  ]
}

NON_EQUITY_ETFS = {
  "SLV", "GLD", "SOXL", "SPCX", "DRAM", "SPY", "QQQ", "IWM", "DIA", "TQQQ",
  "XLE", "XLI", "ITA", "XLF", "XLV", "XLU", "URA", "EWJ", "EWY", "FXI",
  "VGK", "EEM", "USO", "TLT", "UUP"
}

BLOCKED_NEWS_SOURCES = {
  "marketbeat", "zacks", "defense world", "etf daily news", "ticker report",
  "american banking news", "simply wall st", "stocknews.com", "wall street zen",
  "holdings channel", "transcript daily", "modern readers", "watch list news",
  "stocktwits", "stockwits"
}
STALE_HEADLINE_PATTERNS = [
  "if you invested", "years ago", "last year",
  "months ago", "why shares plunged in ", "heres how much "
]


def _safe_parallel_map(fn, items, max_workers=4):
  if not items:
    return []
  try:
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
      return list(executor.map(fn, items))
  except Exception:
    return [fn(x) for x in items]


def _fetch_rss_raw(query, max_per_query=15, ticker_tag=None, max_age_hours=72):
  q_with_time = query if "when:" in query else f"{query} when:3d"
  url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q_with_time)}&hl=en-US&gl=US&ceid=US:en"
  req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
  articles = []
  now_utc = datetime.now(timezone.utc)
  try:
    with urllib.request.urlopen(req, timeout=3.5) as response:
      root = ET.fromstring(response.read())
    for item in root.findall(".//item")[:max_per_query]:
      raw_title = item.find("title").text if item.find("title") is not None else ""
      link = item.find("link").text if item.find("link") is not None else "#"
      pub_date_raw = item.find("pubDate").text if item.find("pubDate") is not None else ""
      source = item.find("source").text if item.find("source") is not None else "News"
      if not raw_title or not pub_date_raw:
        continue
      if any(bad in source.lower().strip() for bad in BLOCKED_NEWS_SOURCES):
        continue
      clean_title = raw_title.rsplit(" - ", 1)[0] if " - " in raw_title else raw_title
      if any(pat in clean_title.lower() for pat in STALE_HEADLINE_PATTERNS):
        continue
      try:
        dt_obj = email.utils.parsedate_to_datetime(pub_date_raw)
        if dt_obj.tzinfo is None:
          dt_obj = dt_obj.replace(tzinfo=timezone.utc)
      except Exception:
        continue
      age_hours = (now_utc - dt_obj).total_seconds() / 3600.0
      if age_hours < -1.0 or age_hours > max_age_hours:
        continue
      age_label = f"{max(1, int(age_hours * 60))}m ago" if age_hours < 1.0 else (f"{int(age_hours)}h ago" if age_hours < 24.0 else f"{int(age_hours // 24)}d ago")
      articles.append({
        "title": clean_title, "link": link, "publisher": source,
        "date": dt_obj.strftime("%b %d · %H:%M UTC"), "age": age_label,
        "timestamp": dt_obj.timestamp(), "ticker": ticker_tag or "MARKET"
      })
  except Exception:
    pass
  return articles


@st.cache_data(ttl=600, show_spinner=False)
def fetch_google_news_rss(query, max_items=60, max_age_hours=72):
  queries = [
    f"{query} when:3d",
    "S&P 500 Nasdaq stock market today when:3d",
    "Wall Street stocks earnings Federal Reserve when:3d",
    "US tech stocks semiconductors market news when:3d"
  ]
  pool, seen_links, seen_titles = [], set(), set()
  results = _safe_parallel_map(lambda q: _fetch_rss_raw(q, 25, "MARKET", max_age_hours), queries, max_workers=2)
  for batch in results:
    for item in batch:
      norm_t = item["title"][:45].lower()
      if item["link"] not in seen_links and norm_t not in seen_titles:
        seen_links.add(item["link"]); seen_titles.add(norm_t); pool.append(item)
  return sorted(pool, key=lambda x: x["timestamp"], reverse=True)[:max_items]


@st.cache_data(ttl=600, show_spinner=False)
def fetch_watchlist_news_pool(tickers, max_items=60, max_age_hours=72):
  if not tickers:
    return []
  unique_syms = [str(s).strip().upper() for s in dict.fromkeys(tickers) if str(s).strip()][:18]
  pool, seen_links, seen_titles = [], set(), set()
  results = _safe_parallel_map(
    lambda sym: _fetch_rss_raw(f'"{sym}" stock when:3d', 4, sym, max_age_hours),
    unique_syms,
    max_workers=4
  )
  for batch in results:
    for item in batch:
      norm_t = item["title"][:45].lower()
      if item["link"] not in seen_links and norm_t not in seen_titles:
        seen_links.add(item["link"]); seen_titles.add(norm_t); pool.append(item)
  return sorted(pool, key=lambda x: x["timestamp"], reverse=True)[:max_items]


@st.cache_data(ttl=600, show_spinner=False)
def fetch_metals_crypto_fx_news(max_items=50, max_age_hours=72):
  queries = [
    ("gold silver copper prices commodities market when:3d", "METALS"),
    ("Bitcoin Ethereum Solana XRP crypto market when:3d", "CRYPTO"),
    ("US Dollar Index DXY USD JPY EUR USD forex when:3d", "FX/USD")
  ]
  pool, seen_links, seen_titles = [], set(), set()
  results = _safe_parallel_map(lambda qt: _fetch_rss_raw(qt[0], 22, qt[1], max_age_hours), queries, max_workers=2)
  for batch in results:
    for item in batch:
      norm_t = item["title"][:45].lower()
      if item["link"] not in seen_links and norm_t not in seen_titles:
        seen_links.add(item["link"]); seen_titles.add(norm_t); pool.append(item)
  return sorted(pool, key=lambda x: x["timestamp"], reverse=True)[:max_items]


def _parse_nasdaq_earnings_time(raw_t):
  s = str(raw_t or "").strip().lower()
  if "pre-market" in s or "bmo" in s or "before" in s:
    return "BMO"
  if "after-hours" in s or "amc" in s or "after" in s:
    return "AMC"
  return "TBD"


def _fetch_nasdaq_calendar_single_day(date_str):
  """Fetches all NYSE/Nasdaq earnings scheduled for YYYY-MM-DD from Nasdaq's public calendar API."""
  url = f"https://api.nasdaq.com/api/calendar/earnings?date={urllib.parse.quote(date_str)}"
  hdrs = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/"
  }
  out_rows = []
  try:
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=5.5) as resp:
      payload = json.loads(resp.read().decode("utf-8"))
    rows = ((payload.get("data") or {}).get("rows")) or []
    for rw in rows:
      sym = str(rw.get("symbol", "") or "").strip().upper()
      if sym:
        out_rows.append((sym, date_str, _parse_nasdaq_earnings_time(rw.get("time", ""))))
  except Exception:
    pass
  return out_rows


def _fetch_nasdaq_market_earnings_window(days_ahead=30, force_refresh=False):
  """Fetches the entire US earnings calendar for the next `days_ahead` days from Nasdaq. Never caches empty results."""
  now_et_date = datetime.now(ZoneInfo("America/New_York")).date()
  cache_key = f"nasdaq_{now_et_date.isoformat()}_{int(days_ahead)}"
  store = st.session_state.get("earnings_cache_store", {})
  if not isinstance(store, dict):
    store = {}
  cached = store.get(cache_key)
  if (not force_refresh) and cached and isinstance(cached, dict):
    age_sec = time.time() - float(cached.get("ts", 0))
    if age_sec < 14400 and cached.get("data"):
      return cached["data"], cached.get("meta", {})

  target_dates = []
  for d_off in range(0, int(days_ahead) + 1):
    d_obj = now_et_date + pd.Timedelta(days=d_off)
    if d_obj.weekday() < 5:
      target_dates.append(d_obj.strftime("%Y-%m-%d"))

  all_batches = _safe_parallel_map(_fetch_nasdaq_calendar_single_day, target_dates, max_workers=6)
  nasdaq_map = {}
  days_ok = 0
  for batch in all_batches:
    if batch:
      days_ok += 1
    for sym, dt_s, sess in batch:
      if sym not in nasdaq_map or dt_s < nasdaq_map[sym][0]:
        nasdaq_map[sym] = (dt_s, sess)

  meta = {
    "source": "Nasdaq Earnings Calendar",
    "days_ahead": int(days_ahead),
    "days_ok": days_ok,
    "total_market_events": len(nasdaq_map),
    "updated_hkt": datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%H:%M:%S HKT")
  }
  if nasdaq_map:
    store[cache_key] = {"ts": time.time(), "data": nasdaq_map, "meta": meta}
    st.session_state["earnings_cache_store"] = store
  return nasdaq_map, meta


def _fetch_single_yahoo_earnings(sym, now_et_date, days_ahead=30):
  """Fallback earnings date lookup via yfinance calendar & get_earnings_dates."""
  try:
    t_obj = yf.Ticker(sym)
    cand_dates = []
    try:
      cal = t_obj.calendar
      if isinstance(cal, dict) and "Earnings Date" in cal:
        raw_d = cal["Earnings Date"]
        if isinstance(raw_d, list):
          cand_dates.extend(raw_d)
        elif raw_d is not None:
          cand_dates.append(raw_d)
      elif isinstance(cal, pd.DataFrame) and "Earnings Date" in cal.index:
        cand_dates.append(cal.loc["Earnings Date"].iloc[0])
    except Exception:
      pass
    if not cand_dates:
      try:
        ed_df = t_obj.get_earnings_dates(limit=4)
        if ed_df is not None and not ed_df.empty:
          cand_dates.extend(list(ed_df.index))
      except Exception:
        pass
    valid_hits = []
    for raw_date in cand_dates:
      if raw_date is None:
        continue
      try:
        ts_p = pd.to_datetime(raw_date)
        dt_d = ts_p.tz_convert("America/New_York").date() if ts_p.tzinfo is not None else ts_p.date()
        days_diff = (dt_d - now_et_date).days
        if 0 <= days_diff <= int(days_ahead):
          valid_hits.append((days_diff, dt_d.strftime("%Y-%m-%d"), "TBD"))
      except Exception:
        continue
    if valid_hits:
      valid_hits.sort(key=lambda x: x[0])
      return sym, valid_hits[0]
  except Exception:
    pass
  return sym, None


def fetch_upcoming_earnings_map(tickers, days_ahead=30, force_refresh=False):
  """Returns {sym: (days_left, YYYY-MM-DD, BMO/AMC/TBD)} for ALL tracked tickers (next 30 days) via Nasdaq primary + Yahoo fallback."""
  if not tickers:
    return {}
  clean_syms = list(dict.fromkeys([
    str(s).strip().upper() for s in tickers
    if str(s).strip() and not any(ch in str(s) for ch in ["=X", "=F", "-USD", "^", "."]) and str(s).strip().upper() not in NON_EQUITY_ETFS
  ]))
  if not clean_syms:
    return {}

  now_et_date = datetime.now(ZoneInfo("America/New_York")).date()
  nasdaq_map, meta = _fetch_nasdaq_market_earnings_window(days_ahead=days_ahead, force_refresh=force_refresh)
  out = {}
  missing_syms = []
  for sym in clean_syms:
    if sym in nasdaq_map:
      dt_s, sess = nasdaq_map[sym]
      try:
        dt_d = datetime.strptime(dt_s, "%Y-%m-%d").date()
        days_diff = (dt_d - now_et_date).days
        if 0 <= days_diff <= int(days_ahead):
          out[sym] = (days_diff, dt_s, sess)
          continue
      except Exception:
        pass
    missing_syms.append(sym)

  # Only hit Yahoo fallback if Nasdaq returned 0 market events OR if querying a single dossier ticker not found in Nasdaq
  if (not nasdaq_map and missing_syms) or (len(clean_syms) == 1 and missing_syms):
    yf_targets = missing_syms[:60]
    for sym, res in _safe_parallel_map(lambda s: _fetch_single_yahoo_earnings(s, now_et_date, days_ahead=days_ahead), yf_targets, max_workers=4):
      if res is not None:
        out[sym] = res
  return out


@st.cache_data(ttl=14400, show_spinner=False)
def fetch_batch_fundamental_scores(tickers_tuple):
  """Cached real fundamental quality scoring (0-100): Valuation vs Growth, ROE/Margins, Debt/Equity."""
  tickers_list = list(dict.fromkeys([str(t).strip().upper() for t in tickers_tuple if str(t).strip()]))
  if not tickers_list:
    return {}

  def _score_one(sym):
    if any(ch in sym for ch in ["=X", "=F", "-USD", "^", "."]) or sym in NON_EQUITY_ETFS:
      return sym, (75, "ETF/Macro Neutral")
    try:
      info = yf.Ticker(sym).info or {}
      q_type = str(info.get("quoteType", "")).upper()
      if q_type in ("ETF", "INDEX", "CRYPTOCURRENCY", "FUTURE", "CURRENCY"):
        return sym, (75, f"{q_type} Neutral")
      f_pe = info.get("forwardPE") or info.get("forwardPe")
      rev_g = info.get("revenueGrowth")
      earn_g = info.get("earningsGrowth")
      roe = info.get("returnOnEquity")
      op_m = info.get("operatingMargins")
      d_e = info.get("debtToEquity")

      # 1. Valuation vs Growth (0-35 pts)
      val_pts = 18
      growth_ref = earn_g if isinstance(earn_g, (int, float)) else (rev_g if isinstance(rev_g, (int, float)) else None)
      if isinstance(f_pe, (int, float)) and f_pe > 0:
        if growth_ref is not None and growth_ref > 0.02:
          peg_est = f_pe / (growth_ref * 100.0)
          if peg_est <= 1.2:
            val_pts = 35
          elif peg_est <= 2.0:
            val_pts = 28
          elif peg_est <= 3.2:
            val_pts = 20
          else:
            val_pts = 12
        else:
          if f_pe <= 18:
            val_pts = 28
          elif f_pe <= 30:
            val_pts = 22
          elif f_pe <= 50:
            val_pts = 14
          else:
            val_pts = 8
      elif isinstance(f_pe, (int, float)) and f_pe < 0:
        val_pts = 6
      elif isinstance(rev_g, (int, float)) and rev_g >= 0.25:
        val_pts = 22

      # 2. Profitability: ROE & Operating Margins (0-35 pts)
      prof_pts = 18
      sub_p = []
      if isinstance(roe, (int, float)):
        if roe >= 0.22:
          sub_p.append(35)
        elif roe >= 0.12:
          sub_p.append(27)
        elif roe >= 0.05:
          sub_p.append(18)
        elif roe >= 0.0:
          sub_p.append(12)
        else:
          sub_p.append(4)
      if isinstance(op_m, (int, float)):
        if op_m >= 0.22:
          sub_p.append(35)
        elif op_m >= 0.12:
          sub_p.append(27)
        elif op_m >= 0.04:
          sub_p.append(18)
        elif op_m >= 0.0:
          sub_p.append(11)
        else:
          sub_p.append(4)
      if sub_p:
        prof_pts = int(round(sum(sub_p) / len(sub_p)))

      # 3. Balance Sheet: Debt/Equity (0-30 pts)
      bs_pts = 18
      if isinstance(d_e, (int, float)):
        if d_e < 40:
          bs_pts = 30
        elif d_e < 90:
          bs_pts = 24
        elif d_e < 160:
          bs_pts = 15
        elif d_e < 250:
          bs_pts = 9
        else:
          bs_pts = 4

      total_sc = max(15, min(100, int(val_pts + prof_pts + bs_pts)))
      parts = []
      if isinstance(f_pe, (int, float)) and f_pe > 0:
        parts.append(f"FwdPE {f_pe:.1f}")
      if isinstance(op_m, (int, float)):
        parts.append(f"OpM {op_m*100:.0f}%")
      if isinstance(roe, (int, float)):
        parts.append(f"ROE {roe*100:.0f}%")
      if isinstance(d_e, (int, float)):
        parts.append(f"D/E {d_e:.0f}")
      note = " | ".join(parts) if parts else "Limited filings"
      return sym, (total_sc, note)
    except Exception:
      return sym, (65, "Fallback")

  out = {}
  for sym, val in _safe_parallel_map(_score_one, tickers_list[:60], max_workers=6):
    out[sym] = val
  return out


def analyze_six_playbooks(df, account_size=100000, spy_ret_63d=0.0, df_1h=None):
  n = len(df)
  close_arr = df["Close"].values.astype(float)
  high_arr = df["High"].values.astype(float)
  low_arr = df["Low"].values.astype(float)
  open_arr = df["Open"].values.astype(float)
  vol_arr = np.nan_to_num(df["Volume"].values.astype(float), nan=0.0)
  curr_close = float(close_arr[-1])
  prev_close = float(close_arr[-2]) if n >= 2 else curr_close
  lookback_rs = min(63, n - 1)
  stock_ret_63d = ((curr_close - float(close_arr[-1 - lookback_rs])) / float(close_arr[-1 - lookback_rs])) * 100.0 if lookback_rs > 5 and close_arr[-1 - lookback_rs] > 0 else 0.0
  rs_diff = stock_ret_63d - spy_ret_63d
  rs_leader = bool(rs_diff >= 2.0)
  dollar_vol_20 = float(pd.Series(close_arr[-20:] * vol_arr[-20:]).median()) if n >= 20 else 0.0
  liq_pass = bool(dollar_vol_20 >= 50_000_000)

  # 30-Day Realized Volatility (annualized)
  try:
    rv_slice = close_arr[-31:] if n >= 31 else close_arr
    rv_slice = rv_slice[rv_slice > 0]
    if len(rv_slice) >= 10:
      log_rets = np.diff(np.log(rv_slice))
      rv30 = float(np.std(log_rets, ddof=1) * math.sqrt(252.0))
      rv30 = min(max(rv30, 0.08), 2.50)
    else:
      rv30 = 0.35
  except Exception:
    rv30 = 0.35

  tr = pd.concat([
    df["High"] - df["Low"],
    (df["High"] - df["Close"].shift(1)).abs(),
    (df["Low"] - df["Close"].shift(1)).abs()
  ], axis=1).max(axis=1)
  atr14_daily = float(tr.rolling(14).mean().iloc[-1])
  if np.isnan(atr14_daily) or atr14_daily <= 0:
    atr14_daily = curr_close * 0.025
  atr14_1h_est = atr14_daily / 2.55
  ema20 = float(df["EMA20"].iloc[-1])
  ema50 = float(df["EMA50"].iloc[-1])
  ema200 = float(df["EMA200"].iloc[-1]) if len(df) >= 200 else ema50
  if "SMA150" not in df.columns:
    df["SMA150"] = df["Close"].rolling(150, min_periods=1).mean()
  sma150_arr = df["SMA150"].values.astype(float)
  sma150 = float(sma150_arr[-1])
  sma150_20d_ago = float(sma150_arr[-20]) if n >= 20 else sma150
  sma150_rising = bool(sma150 >= sma150_20d_ago * 0.9985)
  below_sma150 = bool(curr_close < sma150)
  ma5 = float(pd.Series(close_arr[-10:]).rolling(5, min_periods=1).mean().iloc[-1])
  ma10 = float(pd.Series(close_arr[-15:]).rolling(10, min_periods=1).mean().iloc[-1])
  delta = df["Close"].diff()
  g2 = delta.where(delta > 0, 0.0).ewm(alpha=1 / 2, adjust=False).mean()
  l2 = (-delta.where(delta < 0, 0.0)).ewm(alpha=1 / 2, adjust=False).mean()
  rsi2_series = 100 - (100 / (1 + (g2 / (l2 + 1e-9))))
  rsi2 = float(rsi2_series.iloc[-1]) if not np.isnan(rsi2_series.iloc[-1]) else 50.0
  rsi14 = float(df["RSI"].iloc[-1]) if not np.isnan(df["RSI"].iloc[-1]) else 50.0
  bb_width = ((df["BB_Upper"] - df["BB_Lower"]) / (df["BB_Mid"] + 1e-9)).values
  curr_bb_w = float(bb_width[-1]) if not np.isnan(bb_width[-1]) else 0.10
  min_bb_w20 = float(np.nanmin(bb_width[-25:])) if n >= 25 else curr_bb_w
  is_bb_squeeze = bool(curr_bb_w <= min_bb_w20 * 1.18)
  vol20 = float(df["Vol20"].iloc[-1]) if not np.isnan(df["Vol20"].iloc[-1]) else 0.0
  now_utc = datetime.now(timezone.utc)
  if 13 <= now_utc.hour <= 20 and now_utc.weekday() < 5:
    mins_open = max(25.0, min(390.0, (now_utc.hour * 60 + now_utc.minute) - (13 * 60 + 30)))
    pace_factor = max(0.20, mins_open / 390.0)
  else:
    pace_factor = 1.0
  paced_rvol = float(vol_arr[-1] / (vol20 * pace_factor)) if vol20 > 0 else 1.0
  swing_lows = [(i, float(low_arr[i])) for i in range(3, n - 3) if low_arr[i] == np.min(low_arr[i - 3:i + 4])]
  lookback = min(n, 130)
  start_idx = n - lookback
  peak_idx = start_idx + int(np.argmax(high_arr[start_idx:max(start_idx + 1, n - 20)]))
  peak_price = float(high_arr[peak_idx])
  recent_lows = [(idx, val) for idx, val in swing_lows if idx > peak_idx]
  tct_valid_range, slow_decline_25 = False, False
  tap1_price, tap2_price, tap3_price, range_high, bos_level = None, None, None, None, None
  if len(recent_lows) >= 2 and curr_close <= peak_price * 0.92:
    for i_l in range(len(recent_lows) - 1):
      t1_idx, t1_val = recent_lows[i_l]
      for j_l in range(i_l + 1, len(recent_lows)):
        t2_idx, t2_val = recent_lows[j_l]
        if t2_idx - t1_idx < 3 or (n - t2_idx) > 45:
          continue
        r_high = float(np.max(high_arr[t1_idx:t2_idx + 1]))
        rng_height = r_high - t1_val
        if rng_height <= t1_val * 0.03 or rng_height >= t1_val * 0.38 or (peak_price - t1_val) < 0.30 * rng_height:
          continue
        if t2_val <= t1_val * 1.015 and float(np.min(close_arr[t1_idx:t2_idx + 1])) >= (t1_val - 0.30 * rng_height):
          if (t2_idx - peak_idx) < 25:
            continue
          slow_decline_25 = True
          tap1_price, tap2_price, range_high = t1_val, t2_val, r_high
          tap3_price = float(np.min(low_arr[t2_idx:]))
          if df_1h is not None and len(df_1h) >= 15:
            h1_highs = df_1h["High"].values.astype(float)
            h1_swings = [float(h1_highs[k]) for k in range(3, len(h1_highs) - 3) if h1_highs[k] == np.max(h1_highs[k - 3:k + 4])]
            recent_h1 = [v for v in h1_swings[-6:] if tap3_price * 1.005 <= v <= range_high * 0.96]
            bos_level = float(recent_h1[-1]) if recent_h1 else float(np.max(high_arr[-4:-1]))
          else:
            bos_level = max(min(float(np.max(high_arr[-5:-1])), tap3_price + 0.35 * rng_height), tap3_price * 1.012)
          if (tap2_price - 0.30 * (range_high - tap2_price)) <= curr_close <= range_high * 0.98:
            tct_valid_range = True
            break
      if tct_valid_range:
        break
  high_20d_prev = float(np.max(high_arr[-21:-1])) if n >= 22 else curr_close
  high_20d_curr = float(np.max(high_arr[-20:])) if n >= 20 else curr_close
  high_5d_prev = float(np.max(high_arr[-6:-1])) if n >= 7 else curr_close
  high_3d_prev = float(np.max(high_arr[-4:-1])) if n >= 5 else curr_close
  low_3d = float(np.min(low_arr[-3:]))

  # --- STAGE 2 & 150-DAY MA STRATEGIES ---
  lb_rev = min(n, 30)
  bars_below_150 = int(np.sum(close_arr[-lb_rev:-1] < sma150_arr[-lb_rev:-1])) if lb_rev > 3 else 0
  is_150ma_reversal_radar = bool(
    (curr_close >= sma150) and
    (curr_close <= sma150 * 1.075) and
    (bars_below_150 >= 3)
  )
  recent_pb_low = float(np.min(low_arr[-12:])) if n >= 12 else float(low_arr[-1])
  prior_pb_low = float(np.min(low_arr[-38:-12])) if n >= 38 else sma150
  pulled_back_from_high = (recent_pb_low <= high_20d_curr * 0.982) and (curr_close <= high_20d_curr * 0.994)
  near_rising_support = (recent_pb_low <= max(ema20, ema50) * 1.032) and (recent_pb_low > sma150 * 1.002)
  higher_low_intact = recent_pb_low > prior_pb_low * 1.002
  turning_up_trigger = (curr_close > recent_pb_low * 1.003) and (curr_close >= open_arr[-1] or curr_close > prev_close or ma5 >= ma10 * 0.998)
  is_stage2_higher_low = bool(
    (curr_close > sma150 * 1.015) and
    sma150_rising and
    (ema50 >= sma150 * 0.985) and
    higher_low_intact and
    pulled_back_from_high and
    near_rising_support and
    turning_up_trigger
  )
  is_pure_momentum = (curr_close > ema20) and (curr_close > ema50) and (curr_close > ema200) and rs_leader and (55 <= rsi14 <= 75)
  is_20d_breakout = (curr_close >= high_20d_prev) and (paced_rvol >= 1.25) and (curr_close > ema50)
  is_holy_grail_pullback = (curr_close > ema50) and (ema20 > ema50) and (abs(low_arr[-1] - ema20) / ema20 <= 0.022 or abs(curr_close - ema20) / ema20 <= 0.022) and (curr_close >= open_arr[-1] or curr_close > prev_close)
  is_squeeze_breakout = is_bb_squeeze and (curr_close > ema50) and (curr_close >= high_3d_prev)
  is_rsi2_snapback = (curr_close > ema200 * 0.96) and (rsi2 <= 18.0 or low_arr[-1] <= float(df["BB_Lower"].iloc[-1]))
  day_rng = max(high_arr[-1] - low_arr[-1], 1e-6)
  is_gap_ignition = ((curr_close - prev_close) / prev_close >= 0.032) and (paced_rvol >= 1.7) and ((curr_close - low_arr[-1]) / day_rng >= 0.55) and (curr_close > ema50)
  playbook_cat = "TREND"
  if tct_valid_range and range_high and bos_level and tap3_price:
    playbook_name = "Playbook 1: TCT Bottom Box"
    playbook_cat = "TCT"
    entry_ref = float(bos_level)
    effective_stop = max(min(tap3_price - (0.5 * atr14_1h_est), entry_ref * 0.98), entry_ref * 0.93)
    target_price = max(float(range_high), entry_ref + 2.0 * (entry_ref - effective_stop))
  elif is_stage2_higher_low:
    playbook_name = "Playbook 7: Stage 2 Higher Low"
    playbook_cat = "STAGE2_HL"
    bos_level = max(float(high_arr[-2]) if n >= 2 else curr_close, curr_close) if curr_close < prev_close else curr_close
    entry_ref = float(bos_level)
    effective_stop = max(min(recent_pb_low - 0.35 * atr14_daily, sma150), entry_ref * 0.935)
    target_price = max(high_20d_curr * 1.03, entry_ref + 2.5 * (entry_ref - effective_stop))
  elif is_150ma_reversal_radar:
    playbook_name = "Playbook 8: 150-MA Reversal Radar"
    playbook_cat = "REVERSAL_150"
    bos_level = high_5d_prev if curr_close < high_5d_prev else curr_close
    entry_ref = float(bos_level)
    effective_stop = max(min(sma150 - 0.5 * atr14_daily, entry_ref * 0.975), entry_ref * 0.93)
    target_price = max(high_20d_curr * 1.02, entry_ref + 2.5 * (entry_ref - effective_stop))
  elif is_20d_breakout:
    playbook_name = "Playbook 2: 20D Momentum Breakout"
    playbook_cat = "BREAKOUT"
    bos_level = curr_close if curr_close >= high_20d_prev else high_20d_prev
    entry_ref = float(bos_level)
    effective_stop = max(min(ema20, entry_ref - 1.5 * atr14_daily), entry_ref * 0.94)
    target_price = entry_ref + 2.5 * (entry_ref - effective_stop)
  elif is_gap_ignition:
    playbook_name = "Playbook 6: High-Vol Gap Ignition"
    playbook_cat = "BREAKOUT"
    bos_level = float(high_arr[-1]) if curr_close < high_arr[-1] else curr_close
    entry_ref = float(bos_level)
    effective_stop = max(float(low_arr[-1]) - 0.2 * atr14_daily, entry_ref * 0.94)
    target_price = entry_ref + 2.5 * (entry_ref - effective_stop)
  elif is_squeeze_breakout:
    playbook_name = "Playbook 4: Volatility Squeeze Coil"
    playbook_cat = "SWING_PULLBACK"
    bos_level = curr_close if curr_close >= high_3d_prev else high_3d_prev
    entry_ref = float(bos_level)
    effective_stop = max(low_3d - 0.3 * atr14_daily, entry_ref * 0.95)
    target_price = entry_ref + 2.8 * (entry_ref - effective_stop)
  elif is_holy_grail_pullback:
    playbook_name = "Playbook 3: 20-EMA Pullback Swing"
    playbook_cat = "SWING_PULLBACK"
    bos_level = max(float(high_arr[-2]) if n >= 2 else curr_close, curr_close) if curr_close < prev_close else curr_close
    entry_ref = float(bos_level)
    effective_stop = max(min(low_3d, ema20) - 0.5 * atr14_daily, entry_ref * 0.95)
    target_price = max(high_20d_prev * 1.02, entry_ref + 2.4 * (entry_ref - effective_stop))
  elif is_rsi2_snapback:
    playbook_name = f"Playbook 5: RSI-2 Oversold Bounce (RSI2={rsi2:.0f})"
    playbook_cat = "OVERSOLD"
    bos_level = curr_close
    entry_ref = float(bos_level)
    effective_stop = max(entry_ref - 1.5 * atr14_daily, entry_ref * 0.945)
    target_price = max(ema20, entry_ref + 2.0 * (entry_ref - effective_stop))
  else:
    playbook_name = "Standard Trend Swing"
    bos_level = curr_close if curr_close >= high_5d_prev else high_5d_prev
    entry_ref = float(bos_level)
    effective_stop = max(min(entry_ref - 1.5 * atr14_daily, entry_ref * 0.978), entry_ref * 0.935)
    target_price = entry_ref + 2.5 * (entry_ref - effective_stop)

  risk_per_share = max(entry_ref - effective_stop, 0.0001)
  reward_per_share = max(target_price - entry_ref, 0.0)
  r_multiple = reward_per_share / risk_per_share
  bos_2d = round(float(bos_level), 2)
  tgt_2d = round(float(target_price), 2)
  stp_2d = round(float(effective_stop), 2)
  pot_reward = max(tgt_2d - bos_2d, 0.0)
  pot_risk = max(bos_2d - stp_2d, 0.01)
  potential_rr = int(((pot_reward / pot_risk) + 1e-9) * 100) / 100.0
  suggested_shares = max(1, int((account_size * 0.005) / risk_per_share))
  position_value = suggested_shares * entry_ref
  target_gain_pct = ((target_price - entry_ref) / entry_ref) * 100.0
  stop_loss_pct = ((effective_stop - entry_ref) / entry_ref) * 100.0
  crossed_5d = (curr_close >= high_5d_prev) and (prev_close < high_5d_prev)

  # Zero-emoji institutional signal pills
  if tct_valid_range and curr_close >= bos_level and r_multiple >= 1.9:
    act, badge, short_s, sig_bg, sig_fg, prio = "BUY NOW (TCT BOS)", "badge-tct-buy", "BUY TCT", "#0f5132", "#ffffff", 0
    expl = f"TCT accumulation breakout above BOS (${bos_level:,.2f}) targeting Range High (${target_price:,.2f})."
  elif is_stage2_higher_low:
    act, badge, short_s, sig_bg, sig_fg, prio = "STAGE 2 HIGHER LOW", "badge-tct-buy", "STAGE 2 HL", "#0f5132", "#ffffff", 0
    expl = f"Stage 2 Higher Low above rising 150-MA (${sma150:,.2f}); higher low at ${recent_pb_low:,.2f} > prior low (${prior_pb_low:,.2f})."
  elif is_20d_breakout or is_gap_ignition:
    act, badge, short_s, sig_bg, sig_fg, prio = "BUY NOW (BREAKOUT)", "badge-tct-buy", "BREAKOUT", "#0f5132", "#ffffff", 0
    expl = f"{playbook_name}: Breakout above ${bos_level:,.2f} on {paced_rvol:.1f}x pace volume."
  elif is_squeeze_breakout or is_holy_grail_pullback:
    act, badge, short_s, sig_bg, sig_fg, prio = "SWING BUY (PULLBACK/COIL)", "badge-tct-buy", "SWING BUY", "#047857", "#ffffff", 0
    expl = f"{playbook_name}: High-probability swing entry near ${entry_ref:,.2f}, stop ${effective_stop:,.2f}."
  elif is_150ma_reversal_radar:
    act, badge, short_s, sig_bg, sig_fg, prio = "150-MA REVERSAL RADAR", "badge-tct-watch", "150MA RADAR", "#fef3c7", "#92400e", 1
    expl = f"Reclaimed 150-Day MA (${sma150:,.2f}). Early trend reversal radar — monitor for Stage 2 Higher Low."
  elif is_rsi2_snapback:
    act, badge, short_s, sig_bg, sig_fg, prio = "OVERSOLD BOUNCE", "badge-tct-watch", "OVERSOLD", "#fef3c7", "#92400e", 1
    expl = f"RSI-2 extreme oversold ({rsi2:.0f}) above 200-EMA. Target bounce to ${target_price:,.2f}."
  elif tct_valid_range and curr_close < bos_level:
    act, badge, short_s, sig_bg, sig_fg, prio = "WATCHING TCT BOX", "badge-tct-watch", "TCT BOX", "#fef3c7", "#854d0e", 1
    expl = f"Valid 25+ bar TCT bottom box formed. Buy if price closes above BOS ${bos_level:,.2f}."
  elif is_pure_momentum:
    act, badge, short_s, sig_bg, sig_fg, prio = "MOMENTUM LEADER", "badge-rs-lead", "MOMENTUM", "#ecfdf5", "#065f46", 2
    expl = f"Institutional momentum leader (RS+, Price>20/50/200 EMA). Trailing stop ${effective_stop:,.2f}."
  elif curr_close > ema50 and (curr_close >= ema20 * 0.99 or crossed_5d):
    act, badge, short_s, sig_bg, sig_fg, prio = "HOLD / BUY DIP", "badge-trend", "UPTREND", "#dbeafe", "#1e3a8a", 2
    expl = f"Uptrend above 20 & 50 EMA. Swing target ${target_price:,.2f}, stop ${effective_stop:,.2f}."
  elif below_sma150 and not tct_valid_range and not is_rsi2_snapback:
    act, badge, short_s, sig_bg, sig_fg, prio = "CUT <150-MA", "badge-tct-sell", "CUT <150MA", "#991b1b", "#ffffff", 4
    expl = f"Stage 4 Warning: Below 150-day MA (${sma150:,.2f}). Cut loss / avoid until price reclaims 150-MA."
  elif curr_close < ema50 and not tct_valid_range and not is_rsi2_snapback:
    act, badge, short_s, sig_bg, sig_fg, prio = "BELOW 50-MA", "badge-tct-sell", "BELOW 50MA", "#fee2e2", "#991b1b", 4
    expl = f"Below 50-day EMA (${ema50:,.2f}) without a valid TCT bottom box. Protect capital."
  else:
    act, badge, short_s, sig_bg, sig_fg, prio = "WAIT FOR TRIGGER", "badge-candidate", "WAIT", "#fef9c3", "#854d0e", 3
    expl = f"Consolidating. Wait for a clean move above ${bos_level:,.2f} before entering."

  return {
    "TCT_Valid_Range": tct_valid_range, "TCT_Model": playbook_name, "Playbook_Cat": playbook_cat,
    "TCT_Slow_25": slow_decline_25, "TCT_Liq_50M": liq_pass, "TCT_2R_Pass": bool(r_multiple >= 2.0),
    "TCT_Action": act, "TCT_Badge": badge, "TCT_Short_Sig": short_s,
    "TCT_Sig_Bg": sig_bg, "TCT_Sig_Color": sig_fg,
    "TCT_Explain": expl, "TCT_Priority": prio, "BOS_Entry": entry_ref, "BOS_Level": bos_level,
    "Target_Price": target_price, "Stop_Price": effective_stop, "R_Multiple": r_multiple,
    "Potential_RR": potential_rr, "Pot_Reward": pot_reward, "Pot_Risk": pot_risk,
    "Target_Pct": target_gain_pct, "Stop_Pct": stop_loss_pct, "Shares_05Pct": suggested_shares,
    "Pos_Value": position_value, "Dollar_Vol_M": dollar_vol_20 / 1e6, "RS_Diff": rs_diff,
    "RS_Leader": rs_leader, "RSI2": rsi2, "Paced_RVOL": paced_rvol,
    "ATR14": atr14_daily, "RV30": rv30, "RV30_Pct": round(rv30 * 100.0, 1),
    "Is_Oversold_Swing": is_rsi2_snapback, "Is_Pure_Momentum": is_pure_momentum,
    "Is_Stage2_Higher_Low": is_stage2_higher_low, "Is_150MA_Reversal_Radar": is_150ma_reversal_radar,
    "Below_SMA150": below_sma150, "Is_BB_Squeeze": is_bb_squeeze
  }


def check_and_fire_active_position_alerts(records):
  if not records or not positions:
    return
  try:
    now_et = datetime.now(ZoneInfo("America/New_York"))
    if now_et.weekday() >= 5 or not ((now_et.hour == 9 and now_et.minute >= 30) or (10 <= now_et.hour < 16)):
      return
    today_et = now_et.strftime("%Y-%m-%d")
    state = load_json(STATE_FILE, {"date": today_et, "alerted": []})
    if state.get("date") != today_et:
      state = {"date": today_et, "alerted": []}
    alerted = set(state.get("alerted", []))
    lines = []
    for pos in positions:
      sym = pos["Ticker"]
      if sym not in records:
        continue
      d = records[sym]
      live_price = d["Price"]
      target15 = pos["Target15"]
      stop_price = pos["StopLoss"]
      ema20 = d["EMA20_Val"]
      pos_id = pos["id"]
      if live_price <= stop_price and f"{pos_id}_STOP" not in alerted:
        lines.append(f"STOP HIT: {sym} dropped to ${live_price:,.2f} (Stop was ${stop_price:,.2f})")
        alerted.add(f"{pos_id}_STOP")
      if live_price >= target15 and not pos.get("HalfSold", False) and f"{pos_id}_TGT15" not in alerted:
        lines.append(f"+15% GAIN: {sym} reached ${live_price:,.2f}. Sell 50% ({int(pos['Shares'] * 0.5)} shs) and raise stop.")
        alerted.add(f"{pos_id}_TGT15")
      if live_price < ema20 and d["Change"] < 0 and f"{pos_id}_EMA20" not in alerted:
        lines.append(f"BROKE 20-EMA: {sym} dropped to ${live_price:,.2f} (EMA20: ${ema20:,.2f}). Trailing Exit Triggered.")
        alerted.add(f"{pos_id}_EMA20")
    if lines:
      for ln in lines:
        try:
          st.toast(ln)
        except Exception:
          pass
      send_ntfy_alert("\n".join(lines), "Active Position Rule Alert")
      state["alerted"] = sorted(list(alerted))
      save_json(STATE_FILE, state)
  except Exception:
    pass


def check_and_fire_live_ntfy(records):
  if not records:
    return
  try:
    now_et = datetime.now(ZoneInfo("America/New_York"))
    if now_et.weekday() >= 5 or not ((now_et.hour == 9 and now_et.minute >= 30) or (10 <= now_et.hour < 16)):
      return
    today_et = now_et.strftime("%Y-%m-%d")
    state = load_json(STATE_FILE, {"date": today_et, "alerted": []})
    if state.get("date") != today_et:
      state = {"date": today_et, "alerted": []}
    alerted = set(state.get("alerted", []))
    new_buys, new_reversals, new_targets, new_stops = [], [], [], []
    for sym, d in records.items():
      if d["TCT_Priority"] == 0 and f"{sym}_BUY" not in alerted:
        new_buys.append(f"{sym} ({d['TCT_Short_Sig']} @ ${d['Price']:,.2f} -> Tgt ${d['Target_Price']:,.2f})")
        alerted.add(f"{sym}_BUY")
      if d.get("Is_150MA_Reversal_Radar") and f"{sym}_REV150" not in alerted:
        new_reversals.append(f"{sym} (${d['Price']:,.2f} > 150MA ${d.get('SMA150_Val', d['Price']):,.2f})")
        alerted.add(f"{sym}_REV150")
      if d["Price"] >= d["Target_Price"] * 0.996 and f"{sym}_TGT" not in alerted:
        new_targets.append(f"{sym} Hit Target (${d['Price']:,.2f} >= ${d['Target_Price']:,.2f})")
        alerted.add(f"{sym}_TGT")
      if d["Price"] <= d["Stop_Price"] and f"{sym}_STOP" not in alerted:
        new_stops.append(f"{sym} Hit Stop (${d['Price']:,.2f} <= ${d['Stop_Price']:,.2f})")
        alerted.add(f"{sym}_STOP")
    if new_buys or new_reversals or new_targets or new_stops:
      lines = []
      if new_buys:
        lines.append("INSTANT BUY / STAGE 2 HL: " + ", ".join(new_buys[:6]))
      if new_reversals:
        lines.append("150-MA REVERSAL RADAR: " + ", ".join(new_reversals[:6]))
      if new_targets:
        lines.append("TAKE PROFIT HIT: " + ", ".join(new_targets[:6]))
      if new_stops:
        lines.append("STOP-LOSS TRIGGERED: " + ", ".join(new_stops[:6]))
      for ln in lines:
        try:
          st.toast(ln)
        except Exception:
          pass
      send_ntfy_alert("\n".join(lines), "Live Intraday Trigger Alert")
      state["alerted"] = sorted(list(alerted))
      save_json(STATE_FILE, state)
  except Exception:
    pass


def _extract_ticker_df(data, ticker, total_tickers):
  if data is None or data.empty:
    return pd.DataFrame()
  if not isinstance(data.columns, pd.MultiIndex):
    return data.copy() if total_tickers == 1 else pd.DataFrame()
  if ticker in data.columns.get_level_values(0):
    return data[ticker].copy()
  if ticker in data.columns.get_level_values(1):
    return data.xs(ticker, axis=1, level=1).copy()
  return pd.DataFrame()


@st.cache_data(ttl=60, show_spinner=False)
def _fetch_batch_market_data_cached(clean_tickers_tuple, account_size=100000, w_fund_pct=40, w_tech_pct=40, w_mom_pct=20, refresh_bucket=0):
  clean_tickers = list(clean_tickers_tuple)
  if not clean_tickers:
    return {}
  download_list = list(dict.fromkeys(clean_tickers + ["^GSPC"]))
  try:
    data = yf.download(download_list, period="1y", interval="1d", group_by="ticker", progress=False)
    now_utc = datetime.now(timezone.utc)
    data_intraday = None
    if now_utc.hour in (13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 0, 1, 2, 3, 4, 5, 6):
      try:
        data_intraday = yf.download(clean_tickers[:60], period="5d", interval="5m", group_by="ticker", progress=False)
      except Exception:
        data_intraday = None
  except Exception:
    return {}

  fund_scores_map = fetch_batch_fundamental_scores(tuple(clean_tickers[:60]))

  spy_ret_63d = 0.0
  try:
    spy_df = _extract_ticker_df(data, "^GSPC", len(download_list)).dropna(subset=["Close"])
    if len(spy_df) >= 64:
      spy_ret_63d = ((float(spy_df["Close"].iloc[-1]) - float(spy_df["Close"].iloc[-64])) / float(spy_df["Close"].iloc[-64])) * 100.0
  except Exception:
    pass

  w_fund, w_tech, w_mom = w_fund_pct / 100.0, w_tech_pct / 100.0, w_mom_pct / 100.0
  results = {}
  for t in clean_tickers:
    try:
      df = _extract_ticker_df(data, t, len(download_list))
      if df is None or df.empty:
        try:
          df = yf.Ticker(t).history(period="1mo", interval="1d")
        except Exception:
          df = pd.DataFrame()
      if df is None or df.empty:
        continue
      df.dropna(subset=["Close", "High", "Low"], inplace=True)
      if len(df) < 1:
        continue
      if data_intraday is not None:
        try:
          df_intra = _extract_ticker_df(data_intraday, t, len(clean_tickers[:60])).dropna(subset=["Close"])
          if not df_intra.empty:
            idx_i = pd.to_datetime(df_intra.index)
            if idx_i.tz is not None:
              intra_dates = idx_i.tz_convert("America/New_York").tz_localize(None).normalize()
            else:
              intra_dates = idx_i.tz_localize("UTC").tz_convert("America/New_York").tz_localize(None).normalize()
            last_intra_date = intra_dates[-1]
            idx_d_last = pd.to_datetime(df.index[-1])
            last_1d_date = (idx_d_last.tz_localize(None) if idx_d_last.tz is not None else idx_d_last).normalize()
            ts = df_intra[intra_dates == last_intra_date]
            if not ts.empty:
              if last_intra_date > last_1d_date:
                new_r = pd.DataFrame({
                  "Open": [float(ts["Open"].iloc[0])], "High": [float(ts["High"].max())],
                  "Low": [float(ts["Low"].min())], "Close": [float(ts["Close"].iloc[-1])],
                  "Volume": [float(ts["Volume"].sum())]
                }, index=[last_intra_date])
                df = pd.concat([df, new_r])
              elif last_intra_date == last_1d_date:
                df.iloc[-1, df.columns.get_loc("Close")] = float(ts["Close"].iloc[-1])
                df.iloc[-1, df.columns.get_loc("High")] = max(float(df["High"].iloc[-1]), float(ts["High"].max()))
                df.iloc[-1, df.columns.get_loc("Low")] = min(float(df["Low"].iloc[-1]), float(ts["Low"].min()))
        except Exception:
          pass
      close = float(df["Close"].iloc[-1])
      prev_close = float(df["Close"].iloc[-2]) if len(df) >= 2 else close
      day_high = float(df["High"].iloc[-1])
      day_low = float(df["Low"].iloc[-1])
      change = close - prev_close
      change_pct = (change / prev_close) * 100.0 if prev_close != 0 else 0.0
      df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
      df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
      df["EMA150"] = df["Close"].ewm(span=150, adjust=False).mean()
      df["SMA150"] = df["Close"].rolling(150, min_periods=1).mean()
      df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()
      df["High20"] = df["High"].rolling(20, min_periods=1).max()
      df["High52"] = df["High"].rolling(252, min_periods=1).max()
      df["Vol20"] = df["Volume"].fillna(0).rolling(20, min_periods=1).mean()
      df["BB_Mid"] = df["Close"].rolling(20, min_periods=1).mean()
      df["BB_Std"] = df["Close"].rolling(20, min_periods=1).std().fillna(0.0)
      df["BB_Upper"] = df["BB_Mid"] + (df["BB_Std"] * 2)
      df["BB_Lower"] = df["BB_Mid"] - (df["BB_Std"] * 2)
      delta = df["Close"].diff()
      gain = delta.where(delta > 0, 0).rolling(14, min_periods=1).mean()
      loss = (-delta.where(delta < 0, 0)).rolling(14, min_periods=1).mean()
      df["RSI"] = 100 - (100 / (1 + (gain / (loss + 1e-9))))
      rsi = float(df["RSI"].iloc[-1]) if not np.isnan(df["RSI"].iloc[-1]) else 50.0
      ema12 = df["Close"].ewm(span=12, adjust=False).mean()
      ema26 = df["Close"].ewm(span=26, adjust=False).mean()
      df["MACD"] = ema12 - ema26
      df["MACD_Signal"] = df["MACD"].ewm(span=9, adjust=False).mean()
      df["MACD_Hist"] = df["MACD"] - df["MACD_Signal"]
      macd_above_zero = float(df["MACD"].iloc[-1]) > 0
      macd_cross = float(df["MACD"].iloc[-1]) > float(df["MACD_Signal"].iloc[-1])
      vol20 = float(df["Vol20"].iloc[-1]) if not np.isnan(df["Vol20"].iloc[-1]) else 0.0
      rvol = float(df["Volume"].iloc[-1] / vol20) if vol20 > 0 else 1.0
      high20_prev = float(df["High20"].iloc[-2]) if len(df) >= 22 else close
      ema20_val = float(df["EMA20"].iloc[-1])
      ema50_val = float(df["EMA50"].iloc[-1])
      ema150_val = float(df["EMA150"].iloc[-1])
      sma150_val = float(df["SMA150"].iloc[-1])
      pullback_ema = (abs(close - ema20_val) / ema20_val <= 0.025) or (abs(close - ema50_val) / ema50_val <= 0.025)
      above_ema50 = close > ema50_val
      above_ema200 = close > float(df["EMA200"].iloc[-1]) if len(df) >= 200 else True
      within_52w = (close / float(df["High52"].iloc[-1])) >= 0.90 if float(df["High52"].iloc[-1]) > 0 else False
      pb_info = analyze_six_playbooks(df, account_size=account_size, spy_ret_63d=spy_ret_63d)
      is_breakout = (close >= high20_prev) and (pb_info["Paced_RVOL"] >= 1.25)
      if is_breakout and above_ema50:
        state, badge_class, reason = "Confirmed Breakout", "badge-breakout", f"Closed above 20D high (${high20_prev:,.2f}) on {pb_info['Paced_RVOL']:.1f}x volume"
      elif above_ema50 and close > ema20_val:
        state, badge_class, reason = "Active Trend", "badge-trend", "Holding above 20-day & 50-day EMA support"
      elif close < ema50_val:
        state, badge_class, reason = "Support Break", "badge-caution", "Violated 50-day EMA support level"
      else:
        state, badge_class, reason = "Entry Candidate", "badge-candidate", "Consolidating below resistance"
      fund_score, fund_note = fund_scores_map.get(t, (70, "Cached"))
      tech_score = (30 if above_ema50 else 0) + (40 if 45 <= rsi <= 70 else 10) + (30 if pb_info["Paced_RVOL"] >= 1.2 else 10)
      mom_score = (50 if is_breakout else 15) + (50 if within_52w else 20)
      composite = int((fund_score * w_fund) + (tech_score * w_tech) + (mom_score * w_mom))
      record = {
        "Ticker": t, "Price": close, "Change": change, "Change_Pct": change_pct,
        "Day_High": day_high, "Day_Low": day_low, "RSI": rsi, "RVOL": rvol,
        "EMA20_Val": ema20_val, "EMA50_Val": ema50_val, "EMA150_Val": ema150_val, "SMA150_Val": sma150_val,
        "MACD_Above_Zero": macd_above_zero, "MACD_Cross": macd_cross,
        "Above_EMA50": above_ema50, "Above_EMA200": above_ema200,
        "Is_Breakout": is_breakout, "Pullback_EMA50": pullback_ema,
        "Within_52W": within_52w, "State": state, "Badge": badge_class,
        "Reason": reason, "Score": composite,
        "Fund_Score": fund_score, "Fund_Note": fund_note,
        "Sparkline": df["Close"].iloc[-15:].tolist(), "History": df
      }
      record.update(pb_info)
      results[t] = record
    except Exception:
      continue
  return results


def fetch_batch_market_data(tickers, account_size=100000, refresh_bucket=0):
  clean_tickers = [str(t).strip().upper() for t in tickers if str(t).strip()]
  pos_tickers = [str(p["Ticker"]).strip().upper() for p in positions if str(p.get("Ticker")).strip()]
  opt_tickers = [str(op["Ticker"]).strip().upper() for op in options_positions if str(op.get("Ticker")).strip()]
  clean_tickers = list(dict.fromkeys(clean_tickers + pos_tickers + opt_tickers))
  if not clean_tickers:
    return {}
  results = _fetch_batch_market_data_cached(
    tuple(clean_tickers),
    account_size=account_size,
    w_fund_pct=int(settings.get("w_fund", 40)),
    w_tech_pct=int(settings.get("w_tech", 40)),
    w_mom_pct=int(settings.get("w_mom", 20)),
    refresh_bucket=refresh_bucket
  )
  # Overlay lightweight Yahoo v8/finance/chart live quotes onto watchlists (<=60 tickers)
  # Fixes post-split (e.g. SNDK) & post-holiday day-change discrepancies without touching tk.info
  if results and len(clean_tickers) <= 60:
    try:
      v8_live_map = fetch_v8_quotes_batch(tuple(clean_tickers), refresh_bucket=refresh_bucket)
      if v8_live_map:
        patched = {}
        for k_sym, rec_v in results.items():
          q_v8 = v8_live_map.get(k_sym)
          if q_v8 is not None and q_v8.get("Price", 0) > 0:
            rec_c = dict(rec_v)
            rec_c["Price"] = q_v8["Price"]
            rec_c["Prev_Close"] = q_v8["Prev_Close"]
            rec_c["Change"] = q_v8["Change"]
            rec_c["Change_Pct"] = q_v8["Change_Pct"]
            rec_c["Day_High"] = q_v8["Day_High"]
            rec_c["Day_Low"] = q_v8["Day_Low"]
            patched[k_sym] = rec_c
          else:
            patched[k_sym] = rec_v
        results = patched
    except Exception:
      pass
  if results:
    if "last_good_data" in st.session_state:
      st.session_state.last_good_data.update(results)
    check_and_fire_live_ntfy(results)
    check_and_fire_active_position_alerts(results)
    return results
  return {k: v for k, v in st.session_state.get("last_good_data", {}).items() if k in clean_tickers}


@st.cache_data(ttl=180, show_spinner=False)
def _fetch_single_ticker_history_cached(sym, period="5y", interval="1d"):
  try:
    t = yf.Ticker(sym)
    df = t.history(period=period, interval=interval)
    if df is None or df.empty:
      df = t.history(period="1mo", interval="1d")
    if df is None or df.empty or len(df) < 1:
      return None, None
    try:
      df_1h = t.history(period="1mo", interval="1h")
    except Exception:
      df_1h = None
    return df, df_1h
  except Exception:
    return None, None


def fetch_single_ticker_data(sym, account_size=100000, period="5y", interval="1d"):
  res = fetch_batch_market_data([sym], account_size=account_size)
  base_rec = res.get(sym) if sym in res else None
  if period == "1y" and interval == "1d" and base_rec is not None and "EMA150" in base_rec["History"].columns:
    return base_rec
  df_raw, df_1h = _fetch_single_ticker_history_cached(sym, period=period, interval=interval)
  if (df_raw is None or df_raw.empty or len(df_raw) < 1) and base_rec is not None:
    return base_rec
  if df_raw is None or df_raw.empty or len(df_raw) < 1:
    return None
  try:
    df = df_raw.copy()
    close = float(df["Close"].iloc[-1])
    prev_close = float(df["Close"].iloc[-2]) if len(df) >= 2 else close
    df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["EMA150"] = df["Close"].ewm(span=150, adjust=False).mean()
    df["SMA150"] = df["Close"].rolling(150, min_periods=1).mean()
    df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()
    df["Vol20"] = df["Volume"].fillna(0).rolling(20, min_periods=1).mean()
    df["BB_Mid"] = df["Close"].rolling(20, min_periods=1).mean()
    df["BB_Std"] = df["Close"].rolling(20, min_periods=1).std().fillna(0.0)
    df["BB_Upper"] = df["BB_Mid"] + (df["BB_Std"] * 2)
    df["BB_Lower"] = df["BB_Mid"] - (df["BB_Std"] * 2)
    delta = df["Close"].diff()
    df["RSI"] = 100 - (100 / (1 + (delta.where(delta > 0, 0).rolling(14, min_periods=1).mean() / ((-delta.where(delta < 0, 0)).rolling(14, min_periods=1).mean() + 1e-9))))
    df["MACD"] = df["Close"].ewm(span=12, adjust=False).mean() - df["Close"].ewm(span=26, adjust=False).mean()
    df["MACD_Signal"] = df["MACD"].ewm(span=9, adjust=False).mean()
    df["MACD_Hist"] = df["MACD"] - df["MACD_Signal"]
    if base_rec is not None:
      rec = dict(base_rec)
      rec["History"] = df
      rec["EMA150_Val"] = float(df["EMA150"].iloc[-1])
      rec["SMA150_Val"] = float(df["SMA150"].iloc[-1])
      return rec
    pb_info = analyze_six_playbooks(df, account_size=account_size, df_1h=df_1h)
    f_map = fetch_batch_fundamental_scores((sym,))
    f_sc, f_nt = f_map.get(sym, (70, "Cached"))
    rec = {
      "Ticker": sym, "Price": close, "Change": close - prev_close,
      "Change_Pct": ((close - prev_close) / prev_close) * 100 if prev_close else 0,
      "Day_High": float(df["High"].iloc[-1]), "Day_Low": float(df["Low"].iloc[-1]),
      "RSI": float(df["RSI"].iloc[-1]), "RVOL": 1.0,
      "EMA20_Val": float(df["EMA20"].iloc[-1]), "EMA50_Val": float(df["EMA50"].iloc[-1]),
      "EMA150_Val": float(df["EMA150"].iloc[-1]), "SMA150_Val": float(df["SMA150"].iloc[-1]),
      "State": "Active Trend", "Badge": "badge-trend", "Reason": pb_info["TCT_Explain"],
      "Score": int(f_sc * 0.4 + 48), "Fund_Score": f_sc, "Fund_Note": f_nt, "History": df
    }
    rec.update(pb_info)
    return rec
  except Exception:
    return base_rec


@st.cache_data(ttl=14400, show_spinner=False)
def fetch_ticker_fundamentals(ticker_symbol):
  data = {
    "Company Name": ticker_symbol, "Market Cap": "N/A", "Trailing P/E": "N/A",
    "Forward P/E": "N/A", "EPS (TTM)": "N/A", "Target Price": "N/A",
    "52W High": "N/A", "52W Low": "N/A", "All-Time High": "N/A", "All-Time Low": "N/A",
    "Earnings Date": "No upcoming (30d)", "Debt/Equity": "N/A",
    "ROE": "N/A", "Operating Margin": "N/A",
    "Business Summary": "No corporate overview provided."
  }
  try:
    t = yf.Ticker(ticker_symbol)
    info = {}
    try:
      info = t.info or {}
    except Exception:
      info = {}
    fast = getattr(t, "fast_info", None)
    c_name = info.get("shortName") or info.get("longName") or ticker_symbol
    data["Company Name"] = str(c_name).strip()
    data["Market Cap"] = info.get("marketCap") or (getattr(fast, "market_cap", None) if fast else "N/A") or "N/A"
    data["Trailing P/E"] = info.get("trailingPE") or info.get("trailingPe") or "N/A"
    data["Forward P/E"] = info.get("forwardPE") or info.get("forwardPe") or "N/A"
    data["EPS (TTM)"] = info.get("trailingEps") or "N/A"
    data["Target Price"] = info.get("targetMeanPrice") or "N/A"
    data["52W High"] = info.get("fiftyTwoWeekHigh") or (getattr(fast, "year_high", None) if fast else "N/A") or "N/A"
    data["52W Low"] = info.get("fiftyTwoWeekLow") or (getattr(fast, "year_low", None) if fast else "N/A") or "N/A"
    data["Debt/Equity"] = info.get("debtToEquity", "N/A")
    data["ROE"] = info.get("returnOnEquity", "N/A")
    data["Operating Margin"] = info.get("operatingMargins", "N/A")
    data["Business Summary"] = info.get("longBusinessSummary", "No corporate overview provided.")
    try:
      h_max = t.history(period="max", interval="1mo")
      if h_max is not None and not h_max.empty:
        data["All-Time High"] = float(h_max["High"].max())
        data["All-Time Low"] = float(h_max["Low"].min())
    except Exception:
      pass
    e_map = fetch_upcoming_earnings_map([ticker_symbol], days_ahead=30)
    if ticker_symbol in e_map:
      d_left, d_str, d_sess = e_map[ticker_symbol]
      s_tag = f" {d_sess}" if d_sess and d_sess != "TBD" else ""
      data["Earnings Date"] = f"{d_str}{s_tag} (in {d_left}d)"
  except Exception:
    pass
  return data


def render_sparkline(prices, is_positive):
  fig = go.Figure(go.Scatter(y=prices, mode='lines', line=dict(color="#15803d" if is_positive else "#b91c1c", width=1.8)))
  fig.update_layout(height=40, width=110, margin=dict(l=0, r=0, t=0, b=0), xaxis=dict(visible=False), yaxis=dict(visible=False), paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)')
  return fig


def _render_news_box(articles, show_ticker=True):
  items_html = []
  for a in articles:
    t_badge = f'<span class="ticker-news-badge">{a.get("ticker", "NEWS")}</span>' if show_ticker else ''
    items_html.append(
      f'<div style="background:white;border:1px solid #e2dcd0;border-radius:6px;padding:8px 12px;margin-bottom:6px;">'
      f'<div style="display:flex;justify-content:space-between;font-size:0.70rem;color:#64748b;">'
      f'<span style="font-weight:600;color:#0f291e;">{t_badge}{a["publisher"]}'
      f'<span class="age-badge">{a["age"]}</span></span><span>{a["date"]}</span></div>'
      f'<div style="font-weight:600;font-size:0.86rem;margin-top:3px;">'
      f'<a href="{a["link"]}" target="_blank" style="color:#0f291e;text-decoration:none;">'
      f'{a["title"]}</a></div></div>'
    )
  st.markdown('<div class="scroll-news-box">' + "".join(items_html) + '</div>', unsafe_allow_html=True)


def render_watchlist_reorder_panel(folder_name, key_prefix="wl"):
  st.markdown('<div style="background:#ffffff;border:1px solid #dcd6cb;border-radius:6px;padding:10px 14px;margin-bottom:10px;">', unsafe_allow_html=True)
  c_top1, c_top2, c_top3 = st.columns([2.2, 2.2, 1.6])
  with c_top1:
    st.markdown(f"**Editing Watchlist: `{folder_name}`**")
    st.caption("Tap Top, Up, Dn, or Del to arrange your exact order.")
  with c_top2:
    new_list_name = st.text_input("Create New Watchlist Folder", placeholder="e.g. AI & Semis", key=f"{key_prefix}_new_folder_in", label_visibility="collapsed")
    if st.button("Create New Watchlist", key=f"{key_prefix}_btn_new_folder") and new_list_name.strip():
      clean_name = new_list_name.strip()
      if clean_name not in watchlists:
        watchlists[clean_name] = []
        ok, msg = sync_file_to_github(watchlists, DATA_FILE)
        st.toast(msg)
        st.rerun()
  with c_top3:
    if st.button("Save & Sync Order to GitHub", type="primary", use_container_width=True, key=f"{key_prefix}_sync_gh"):
      ok, msg = sync_file_to_github(watchlists, DATA_FILE)
      if ok:
        st.success(msg)
      else:
        st.warning(msg)
  syms = watchlists.get(folder_name, [])
  if not syms:
    st.info("This watchlist is currently empty. Add a stock symbol above.")
  else:
    e_col1, e_col2 = st.columns(2)
    half = (len(syms) + 1) // 2
    for i, s in enumerate(syms):
      with (e_col1 if i < half else e_col2):
        r1, r2, r3, r4, r5 = st.columns([2.4, 1, 1, 1, 1])
        r1.markdown(f"**{i + 1}. {s}**")
        if r2.button("Top", key=f"{key_prefix}_top_{folder_name}_{s}_{i}", disabled=(i == 0)):
          syms.pop(i); syms.insert(0, s); save_json(DATA_FILE, watchlists); st.rerun()
        if r3.button("Up", key=f"{key_prefix}_up_{folder_name}_{s}_{i}", disabled=(i == 0)):
          syms[i - 1], syms[i] = syms[i], syms[i - 1]; save_json(DATA_FILE, watchlists); st.rerun()
        if r4.button("Dn", key=f"{key_prefix}_dn_{folder_name}_{s}_{i}", disabled=(i == len(syms) - 1)):
          syms[i + 1], syms[i] = syms[i], syms[i + 1]; save_json(DATA_FILE, watchlists); st.rerun()
        if r5.button("Del", key=f"{key_prefix}_del_{folder_name}_{s}_{i}"):
          syms.pop(i); sync_file_to_github(watchlists, DATA_FILE); st.rerun()
  st.markdown('</div>', unsafe_allow_html=True)


# --- COMPLETE BLACK-SCHOLES GREEKS (DELTA, GAMMA, THETA, VEGA) & OPTIONS ANALYTICS ---
def _norm_cdf(x):
  return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x):
  return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _bs_greeks(S, K, T_years, r=0.045, sigma=0.40, opt_type="CALL"):
  S = max(float(S), 0.01)
  K = max(float(K), 0.01)
  T = max(float(T_years), 1.0 / 365.0)
  iv = float(sigma) if (sigma and not np.isnan(sigma) and float(sigma) > 0.05) else 0.40
  iv = min(max(iv, 0.08), 3.00)
  sqrt_T = math.sqrt(T)
  d1 = (math.log(S / K) + (r + 0.5 * iv * iv) * T) / (iv * sqrt_T)
  d2 = d1 - iv * sqrt_T
  pdf_d1 = _norm_pdf(d1)
  gamma = pdf_d1 / (S * iv * sqrt_T)
  vega_1pct = (S * pdf_d1 * sqrt_T) / 100.0
  is_put = str(opt_type).upper().startswith("P")
  if is_put:
    delta = _norm_cdf(d1) - 1.0
    theo = K * math.exp(-r * T) * _norm_cdf(-d2) - S * _norm_cdf(-d1)
    theta_annual = -(S * pdf_d1 * iv) / (2.0 * sqrt_T) + r * K * math.exp(-r * T) * _norm_cdf(-d2)
    intrinsic = max(K - S, 0.0)
  else:
    delta = _norm_cdf(d1)
    theo = S * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    theta_annual = -(S * pdf_d1 * iv) / (2.0 * sqrt_T) - r * K * math.exp(-r * T) * _norm_cdf(d2)
    intrinsic = max(S - K, 0.0)
  theta_daily = theta_annual / 365.0
  return {
    "price": max(theo, intrinsic, 0.01),
    "delta": float(delta),
    "gamma": float(gamma),
    "theta": float(theta_daily),
    "vega": float(vega_1pct),
    "intrinsic": float(intrinsic)
  }


def _extract_contract_metrics(row, S, K, T_years, opt_type="CALL", rv30=0.38):
  bid = float(row.get("bid", 0.0) or 0.0)
  ask = float(row.get("ask", 0.0) or 0.0)
  last_p = float(row.get("lastPrice", 0.0) or 0.0)
  raw_iv = float(row.get("impliedVolatility", 0.0) or 0.0)
  fallback_iv = float(rv30) if (rv30 and 0.08 <= float(rv30) <= 2.50) else 0.38
  iv = raw_iv if (0.06 <= raw_iv <= 3.5) else fallback_iv
  gk = _bs_greeks(S, K, T_years, r=0.045, sigma=iv, opt_type=opt_type)
  has_two_sided = (bid > 0 and ask > 0 and ask >= bid)
  if has_two_sided:
    mid = 0.5 * (bid + ask)
    spread_pct = ((ask - bid) / max(mid, 0.01)) * 100.0
  elif last_p > 0:
    mid = last_p
    spread_pct = None
  else:
    mid = gk["price"]
    spread_pct = None
  intrinsic = gk["intrinsic"]
  mid = max(mid, intrinsic, 0.05)
  extrinsic = max(mid - intrinsic, 0.0)
  raw_vol = row.get("volume", 0)
  raw_oi = row.get("openInterest", 0)
  vol = int(raw_vol) if (raw_vol is not None and not np.isnan(raw_vol)) else 0
  oi = int(raw_oi) if (raw_oi is not None and not np.isnan(raw_oi)) else 0
  vol_oi = round(vol / max(oi, 1), 2) if vol > 0 else 0.0
  iv_rv_ratio = round(iv / max(fallback_iv, 0.08), 2)
  return {
    "Bid": round(bid, 2),
    "Ask": round(ask, 2),
    "Last": round(last_p, 2),
    "Mid": round(mid, 2),
    "Spread_Pct": round(spread_pct, 1) if spread_pct is not None else None,
    "Has_Quote": has_two_sided,
    "IV_Pct": round(iv * 100.0, 1),
    "IV_Raw": iv,
    "RV30_Pct": round(fallback_iv * 100.0, 1),
    "IV_RV": iv_rv_ratio,
    "Delta": round(gk["delta"], 3),
    "Gamma": round(gk["gamma"], 4),
    "Theta": round(gk["theta"], 3),
    "Vega": round(gk["vega"], 3),
    "Intrinsic": round(intrinsic, 2),
    "Extrinsic": round(extrinsic, 2),
    "Extrinsic_Pct": round((extrinsic / S) * 100.0, 2) if S > 0 else 0.0,
    "Volume": vol,
    "OpenInterest": oi,
    "Vol_OI": vol_oi
  }


@st.cache_data(ttl=120, show_spinner=False)
def _fetch_live_option_contract_quote_cached(sym, exp_str, strike_val, opt_type, stock_price, rv30=0.38, refresh_bucket=0):
  now_dt = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
  try:
    dt_e = datetime.strptime(str(exp_str)[:10], "%Y-%m-%d")
    dte = max(0, (dt_e - now_dt).days)
  except Exception:
    dte = 30
  T_yrs = max(dte / 365.0, 1.0 / 365.0)
  K = float(strike_val)
  S = float(stock_price)
  try:
    tk = yf.Ticker(sym)
    if str(exp_str)[:10] in (tk.options or []):
      ch = tk.option_chain(str(exp_str)[:10])
      df_side = ch.puts if str(opt_type).upper().startswith("P") else ch.calls
      if df_side is not None and not df_side.empty:
        sub = df_side.iloc[(df_side["strike"] - K).abs().argsort()[:1]]
        if not sub.empty:
          row = sub.iloc[0]
          m_info = _extract_contract_metrics(row, S, float(row["strike"]), T_yrs, opt_type, rv30=rv30)
          m_info["DTE"] = dte
          return m_info
  except Exception:
    pass
  iv_use = float(rv30) if (rv30 and 0.08 <= float(rv30) <= 2.50) else 0.38
  gk = _bs_greeks(S, K, T_yrs, r=0.045, sigma=iv_use, opt_type=opt_type)
  return {
    "Bid": round(gk["price"] * 0.97, 2),
    "Ask": round(gk["price"] * 1.03, 2),
    "Last": round(gk["price"], 2),
    "Mid": round(gk["price"], 2),
    "Spread_Pct": 6.0,
    "IV_Pct": round(iv_use * 100.0, 1),
    "IV_Raw": iv_use,
    "RV30_Pct": round(iv_use * 100.0, 1),
    "IV_RV": 1.0,
    "Delta": round(gk["delta"], 3),
    "Gamma": round(gk["gamma"], 4),
    "Theta": round(gk["theta"], 3),
    "Vega": round(gk["vega"], 3),
    "DTE": dte
  }


def compute_unified_portfolio_risk(stock_data_map):
  """Computes combined Stocks + Options Net Delta Exposure ($) and Daily Options Theta Bleed ($/day)."""
  stock_delta_usd = 0.0
  for p in positions:
    sym = p["Ticker"]
    px = float(stock_data_map.get(sym, {}).get("Price", p["BuyPrice"]))
    stock_delta_usd += int(p["Shares"]) * px

  opt_delta_usd = 0.0
  opt_theta_daily_usd = 0.0
  opt_vega_usd = 0.0
  opt_quotes = {}
  bucket_120 = int(time.time() // 120)

  def _q_one(op):
    s_tk = op["Ticker"]
    s_rec = stock_data_map.get(s_tk, {})
    s_px = float(s_rec.get("Price", op.get("Stock_Entry", 100.0)))
    rv30 = float(s_rec.get("RV30", 0.38))
    q = _fetch_live_option_contract_quote_cached(
      s_tk, op["Expiration"], op["Strike"], op["Option_Type"], s_px, rv30=rv30, refresh_bucket=bucket_120
    )
    return op["id"], s_px, op, q

  for op_id, s_px, op, q in _safe_parallel_map(_q_one, options_positions, max_workers=6):
    opt_quotes[op_id] = q
    qty = int(op.get("Contracts", 1))
    opt_delta_usd += qty * 100.0 * float(q.get("Delta", 0.0)) * s_px
    opt_theta_daily_usd += qty * 100.0 * float(q.get("Theta", 0.0))
    opt_vega_usd += qty * 100.0 * float(q.get("Vega", 0.0))

  return {
    "stock_delta_usd": stock_delta_usd,
    "opt_delta_usd": opt_delta_usd,
    "net_delta_usd": stock_delta_usd + opt_delta_usd,
    "opt_theta_daily_usd": opt_theta_daily_usd,
    "opt_vega_usd": opt_vega_usd,
    "opt_quotes": opt_quotes
  }


def render_unified_portfolio_risk_strip(stock_data_map):
  risk = compute_unified_portfolio_risk(stock_data_map)
  net_d = risk["net_delta_usd"]
  st_d = risk["stock_delta_usd"]
  op_d = risk["opt_delta_usd"]
  th_d = risk["opt_theta_daily_usd"]
  vg_d = risk["opt_vega_usd"]
  acc_sz = max(float(settings.get("account_size", 100000)), 1.0)
  net_lev = net_d / acc_sz
  th_clr = "#f87171" if th_d < 0 else "#4ade80"
  op_d_clr = "#4ade80" if op_d >= 0 else "#f87171"
  st.markdown(
    f'<div class="risk-strip">'
    f'<div><div class="risk-item-lbl">Combined Net Delta ($)</div>'
    f'<div class="risk-item-val">${net_d:+,.0f}</div>'
    f'<div class="risk-item-sub">{net_lev:.2f}x Account Size</div></div>'
    f'<div><div class="risk-item-lbl">Stocks Delta ($)</div>'
    f'<div class="risk-item-val">${st_d:,.0f}</div>'
    f'<div class="risk-item-sub">{len(positions)} Open Stock Positions</div></div>'
    f'<div><div class="risk-item-lbl">Options Net Delta ($)</div>'
    f'<div class="risk-item-val" style="color:{op_d_clr};">${op_d:+,.0f}</div>'
    f'<div class="risk-item-sub">{len(options_positions)} Open Option Contracts</div></div>'
    f'<div><div class="risk-item-lbl">Daily Theta Bleed</div>'
    f'<div class="risk-item-val" style="color:{th_clr};">${th_d:+,.2f} / day</div>'
    f'<div class="risk-item-sub">Weekly est: ${th_d * 7:+,.0f}</div></div>'
    f'<div><div class="risk-item-lbl">Options Net Vega</div>'
    f'<div class="risk-item-val">${vg_d:+,.1f} / 1% IV</div>'
    f'<div class="risk-item-sub">Portfolio IV Sensitivity</div></div>'
    f'</div>',
    unsafe_allow_html=True
  )
  return risk


# --- ACTIVE POSITIONS MANAGER ---
def log_ledger_entry(action_type, ticker, shares, buy_price, sell_price, pnl_dollar, pnl_pct, stop_loss, remarks, dt_str=None):
  entry = {
    "Date": dt_str or datetime.now().strftime("%Y-%m-%d"),
    "Timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
    "Action": action_type,
    "Ticker": ticker,
    "Shares": int(shares),
    "BuyPrice": round(float(buy_price), 4),
    "SellPrice": round(float(sell_price), 4) if sell_price is not None else None,
    "Gain_Loss_USD": round(float(pnl_dollar), 2) if pnl_dollar is not None else 0.0,
    "Gain_Loss_Pct": round(float(pnl_pct), 2) if pnl_pct is not None else 0.0,
    "StopLoss": round(float(stop_loss), 4) if stop_loss is not None else 0.0,
    "Remarks": str(remarks or "").strip()
  }
  trade_ledger.append(entry)
  sync_file_to_github(trade_ledger, LEDGER_FILE)


def render_active_positions_manager(key_prefix="ap"):
  st.markdown("<h1>Active Portfolio & Trade Ledger</h1>", unsafe_allow_html=True)
  pos_syms = [p["Ticker"] for p in positions]
  opt_syms = [op["Ticker"] for op in options_positions]
  all_syms = list(dict.fromkeys(pos_syms + opt_syms))
  data_dict = fetch_batch_market_data(all_syms, account_size=settings["account_size"]) if all_syms else {}
  render_unified_portfolio_risk_strip(data_dict)

  tot_invested = sum(p["Shares"] * p["BuyPrice"] for p in positions)
  tot_value = sum(p["Shares"] * data_dict.get(p["Ticker"], {}).get("Price", p["BuyPrice"]) for p in positions)
  daily_pnl = sum(p["Shares"] * data_dict.get(p["Ticker"], {}).get("Change", 0.0) for p in positions)
  prev_port_val = tot_value - daily_pnl
  daily_pct = (daily_pnl / prev_port_val * 100.0) if prev_port_val > 0 else 0.0
  unreal_pnl = tot_value - tot_invested
  unreal_pct = (unreal_pnl / tot_invested * 100.0) if tot_invested > 0 else 0.0
  realized_total = sum(float(x.get("Gain_Loss_USD", 0.0)) for x in trade_ledger if x.get("Action") in ("SELL PARTIAL", "CLOSE"))
  m1, m2, m3, m4, m5 = st.columns(5)
  m1.metric("Total Invested Cost", f"${tot_invested:,.2f}")
  m2.metric("Current Market Value", f"${tot_value:,.2f}")
  m3.metric("Today's Daily Gain/Loss", f"${daily_pnl:+,.2f}", f"{daily_pct:+.2f}%")
  m4.metric("Unrealized P&L", f"${unreal_pnl:+,.2f}", f"{unreal_pct:+.2f}%")
  m5.metric("Closed Realized P&L", f"${realized_total:+,.2f}")

  with st.expander("Log a New Position (With Remarks / Trade Thesis)", expanded=not bool(positions)):
    c_in1, c_in2, c_in3, c_in4, c_in5 = st.columns([1.2, 1.2, 1.1, 1.3, 1.2])
    new_pos_sym = c_in1.text_input("Ticker", placeholder="e.g. NVDA", key=f"{key_prefix}_nsym").upper().strip()
    new_pos_px = c_in2.number_input("Buy Price ($)", min_value=0.01, value=100.0, step=1.0, key=f"{key_prefix}_npx")
    new_pos_shs = c_in3.number_input("Shares", min_value=1, value=100, step=10, key=f"{key_prefix}_nshs")
    new_pos_stop = c_in4.number_input("Initial Stop ($)", min_value=0.01, value=round(new_pos_px * 0.92, 2), step=0.5, key=f"{key_prefix}_nstp")
    new_pos_dt = c_in5.date_input("Buy Date", key=f"{key_prefix}_ndt")
    c_rmk, c_btn = st.columns([4.2, 1.2])
    new_pos_rmk = c_rmk.text_input(
      "Remarks / Why I Bought This Trade",
      placeholder="e.g. Stage 2 Higher Low bounce off rising 20-EMA, strong RVOL",
      key=f"{key_prefix}_nrmk"
    )
    if c_btn.button("Save Trade", type="primary", use_container_width=True, key=f"{key_prefix}_nsave"):
      if new_pos_sym:
        dt_s = new_pos_dt.strftime("%Y-%m-%d")
        new_trade = {
          "id": f"{new_pos_sym}_{int(time.time())}",
          "Ticker": new_pos_sym,
          "BuyPrice": float(new_pos_px),
          "Shares": int(new_pos_shs),
          "BuyDate": dt_s,
          "StopLoss": float(new_pos_stop),
          "Target15": float(new_pos_px) * 1.15,
          "HalfSold": False,
          "Remarks": new_pos_rmk.strip()
        }
        positions.append(new_trade)
        sync_file_to_github(positions, POSITIONS_FILE)
        log_ledger_entry("BUY", new_pos_sym, new_pos_shs, new_pos_px, None, 0.0, 0.0, new_pos_stop, new_pos_rmk, dt_str=dt_s)
        if new_pos_sym not in watchlists["Active Positions"]:
          watchlists["Active Positions"].append(new_pos_sym)
          sync_file_to_github(watchlists, DATA_FILE)
        st.success(f"Logged {new_pos_shs} shs of {new_pos_sym} @ ${new_pos_px:,.2f}.")
        st.rerun()
  st.markdown("---")
  if positions:
    for idx, p in enumerate(positions):
      sym = p["Ticker"]
      bp = float(p["BuyPrice"])
      shares = int(p["Shares"])
      live_price = float(data_dict.get(sym, {}).get("Price", bp))
      day_chg = float(data_dict.get(sym, {}).get("Change", 0.0))
      day_pct = float(data_dict.get(sym, {}).get("Change_Pct", 0.0))
      ema20 = float(data_dict.get(sym, {}).get("EMA20_Val", bp))
      pos_day_pnl = day_chg * shares
      pnl = (live_price - bp) * shares
      pnl_pct = ((live_price - bp) / bp) * 100.0 if bp > 0 else 0.0
      clr_pnl = "#15803d" if pnl >= 0 else "#b91c1c"
      clr_day = "#15803d" if pos_day_pnl >= 0 else "#b91c1c"
      rmk_str = p.get("Remarks", "") or "No remarks recorded."
      c_p1, c_p2, c_p3 = st.columns([1.5, 4.7, 1.8])
      with c_p1:
        st.markdown(
          f"**<a href='?inspect={sym}' target='_self' class='ticker-link'>{sym}</a>**<br>"
          f"<span class='num' style='font-size:1.2rem;font-weight:800;'>${live_price:,.2f}</span> "
          f"<span class='num' style='font-size:0.78rem;color:{clr_day};font-weight:700;'>({day_pct:+.2f}%)</span><br>"
          f"<span style='font-size:0.72rem;color:#64748b;'>Bought: {p.get('BuyDate', 'N/A')}</span>",
          unsafe_allow_html=True
        )
      with c_p2:
        st.markdown(
          f"<div style='display:flex;justify-content:space-between;padding:6px 10px;background:#ffffff;border-radius:6px;border:1px solid #e2dcd0;font-variant-numeric:tabular-nums;'>"
          f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Avg Cost & Size</span><br><b>${bp:,.2f}</b> <span style='font-size:0.74rem;'>({shares} shs)</span></div>"
          f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Stop-Loss</span><br><b style='color:#dc2626;'>${p['StopLoss']:,.2f}</b></div>"
          f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>+15% Target</span><br><b style='color:#059669;'>${p['Target15']:,.2f}</b></div>"
          f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Today's Gain</span><br><b style='color:{clr_day};'>${pos_day_pnl:+,.2f}</b></div>"
          f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Unrealized P&L</span><br><b style='color:{clr_pnl};'>${pnl:+,.2f} ({pnl_pct:+.2f}%)</b></div>"
          f"</div>"
          f"<div style='font-size:0.76rem;color:#334155;margin-top:4px;'><b>Thesis:</b> <i>{rmk_str}</i> | <b>20-EMA:</b> ${ema20:,.2f}</div>",
          unsafe_allow_html=True
        )
        if live_price <= p["StopLoss"]:
          st.error(f"STOP-LOSS HIT: {sym} (${live_price:,.2f}) is at/below your stop (${p['StopLoss']:,.2f}).")
        elif live_price >= p["Target15"] and not p.get("HalfSold", False):
          st.warning(f"+15% Target Reached. Open Manage Trade to Sell 50% ({max(1, shares // 2)} shs), lock profit stop, or add.")
        elif live_price < ema20:
          st.error(f"Trailing Warning: {sym} dropped below its 20-day EMA (${ema20:,.2f}).")
      with c_p3:
        with st.popover("Manage Trade", use_container_width=True):
          st.markdown(f"**Manage `{sym}` ({shares} shs @ ${bp:,.2f})**")
          t_sell, t_trail, t_add, t_close = st.tabs(["Sell/Trim", "Trail Stop", "Add Batch", "Note/Close"])
          with t_sell:
            sell_shs = st.number_input("Shares to Sell", min_value=1, max_value=max(1, shares), value=max(1, shares // 2), key=f"{key_prefix}_sshs_{p['id']}")
            sell_px = st.number_input("Sell Price ($)", min_value=0.01, value=float(round(live_price, 2)), step=0.5, key=f"{key_prefix}_spx_{p['id']}")
            stop_rule_after_sell = st.selectbox(
              "Auto-Raise Stop on Remaining Shares",
              [
                f"Breakeven Cost (${bp:,.2f})",
                f"Lock +5% Gain (${bp * 1.05:,.2f})",
                f"20-Day EMA (${ema20:,.2f})",
                f"Keep Current Stop (${p['StopLoss']:,.2f})"
              ],
              key=f"{key_prefix}_srule_{p['id']}"
            )
            sell_rmk = st.text_input("Trim Note", value=f"Sold {sell_shs} shs @ ${sell_px:,.2f}; raised stop", key=f"{key_prefix}_srmk_{p['id']}")
            if st.button("Execute Partial Sale & Raise Stop", type="primary", use_container_width=True, key=f"{key_prefix}_sbtn_{p['id']}"):
              realized_d = (sell_px - bp) * sell_shs
              realized_p = ((sell_px - bp) / bp) * 100.0 if bp > 0 else 0.0
              if stop_rule_after_sell.startswith("Breakeven"):
                new_st = bp
              elif stop_rule_after_sell.startswith("Lock +5%"):
                new_st = bp * 1.05
              elif stop_rule_after_sell.startswith("20-Day EMA"):
                new_st = ema20
              else:
                new_st = float(p["StopLoss"])
              rem_shs = shares - sell_shs
              log_ledger_entry("SELL PARTIAL", sym, sell_shs, bp, sell_px, realized_d, realized_p, new_st, sell_rmk)
              if rem_shs <= 0:
                positions.pop(idx)
              else:
                positions[idx]["Shares"] = rem_shs
                positions[idx]["HalfSold"] = True
                positions[idx]["StopLoss"] = round(float(new_st), 2)
                positions[idx]["Remarks"] = f"{rmk_str} | {sell_rmk}".strip(" |")
              sync_file_to_github(positions, POSITIONS_FILE)
              st.rerun()
          with t_trail:
            trail_mode = st.radio(
              "Select Profit-Protection Stop Rule",
              [
                f"Breakeven Cost (${bp:,.2f})",
                f"Lock +5% Gain (${bp * 1.05:,.2f})",
                f"Lock +10% Gain (${bp * 1.10:,.2f})",
                f"Trail 20-Day EMA (${ema20:,.2f})",
                f"Trail 8% Below Live Price (${live_price * 0.92:,.2f})",
                "Custom Stop Price ($)"
              ],
              key=f"{key_prefix}_tmode_{p['id']}"
            )
            custom_st = st.number_input("Custom Stop ($)", min_value=0.01, value=float(round(p["StopLoss"], 2)), step=0.5, key=f"{key_prefix}_tcust_{p['id']}")
            if st.button("Update Stop-Loss & Arm Alert", type="primary", use_container_width=True, key=f"{key_prefix}_tbtn_{p['id']}"):
              if trail_mode.startswith("Breakeven"):
                chosen_st = bp
              elif trail_mode.startswith("Lock +5%"):
                chosen_st = bp * 1.05
              elif trail_mode.startswith("Lock +10%"):
                chosen_st = bp * 1.10
              elif trail_mode.startswith("Trail 20-Day"):
                chosen_st = ema20
              elif trail_mode.startswith("Trail 8%"):
                chosen_st = live_price * 0.92
              else:
                chosen_st = custom_st
              positions[idx]["StopLoss"] = round(float(chosen_st), 2)
              sync_file_to_github(positions, POSITIONS_FILE)
              st.rerun()
          with t_add:
            add_shs = st.number_input("Added Shares", min_value=1, value=max(10, shares // 2), step=5, key=f"{key_prefix}_ashs_{p['id']}")
            add_px = st.number_input("Add Buy Price ($)", min_value=0.01, value=float(round(live_price, 2)), step=0.5, key=f"{key_prefix}_apx_{p['id']}")
            new_tot_shs = shares + add_shs
            new_avg_bp = ((shares * bp) + (add_shs * add_px)) / new_tot_shs
            st.info(f"New Blended Cost: `${new_avg_bp:,.2f}` ({new_tot_shs} total shs)")
            add_stop_rule = st.selectbox(
              "Auto-Recalculate Stop for Combined Position",
              [
                f"New Blended Breakeven (${new_avg_bp:,.2f})",
                f"20-Day EMA Support (${ema20:,.2f})",
                f"5% Below New Blended Cost (${new_avg_bp * 0.95:,.2f})",
                f"8% Below Add Price (${add_px * 0.92:,.2f})"
              ],
              key=f"{key_prefix}_arule_{p['id']}"
            )
            add_rmk = st.text_input("Add Batch Note", value=f"Added {add_shs} shs @ ${add_px:,.2f}", key=f"{key_prefix}_armk_{p['id']}")
            if st.button("Confirm Add & Recalculate Stop", type="primary", use_container_width=True, key=f"{key_prefix}_abtn_{p['id']}"):
              if add_stop_rule.startswith("New Blended"):
                calc_st = new_avg_bp
              elif add_stop_rule.startswith("20-Day EMA"):
                calc_st = ema20
              elif add_stop_rule.startswith("5% Below"):
                calc_st = new_avg_bp * 0.95
              else:
                calc_st = add_px * 0.92
              positions[idx]["Shares"] = int(new_tot_shs)
              positions[idx]["BuyPrice"] = round(float(new_avg_bp), 4)
              positions[idx]["StopLoss"] = round(float(calc_st), 2)
              positions[idx]["Target15"] = round(float(new_avg_bp * 1.15), 2)
              positions[idx]["Remarks"] = f"{rmk_str} | {add_rmk}".strip(" |")
              sync_file_to_github(positions, POSITIONS_FILE)
              log_ledger_entry("ADD", sym, add_shs, add_px, None, 0.0, 0.0, calc_st, add_rmk)
              st.rerun()
          with t_close:
            upd_rmk = st.text_input("Edit Trade Remarks / Thesis", value=rmk_str, key=f"{key_prefix}_urmk_{p['id']}")
            if st.button("Save Remarks", use_container_width=True, key=f"{key_prefix}_srmk_btn_{p['id']}"):
              positions[idx]["Remarks"] = upd_rmk.strip()
              sync_file_to_github(positions, POSITIONS_FILE)
              st.rerun()
            st.markdown("---")
            exit_px = st.number_input("Full Exit Sell Price ($)", min_value=0.01, value=float(round(live_price, 2)), step=0.5, key=f"{key_prefix}_xpx_{p['id']}")
            exit_rmk = st.text_input("Exit Remarks / Lesson", value="Closed full position", key=f"{key_prefix}_xrmk_{p['id']}")
            if st.button("Close Full Position & Log to Ledger", type="primary", use_container_width=True, key=f"{key_prefix}_xbtn_{p['id']}"):
              realized_d = (exit_px - bp) * shares
              realized_p = ((exit_px - bp) / bp) * 100.0 if bp > 0 else 0.0
              log_ledger_entry("CLOSE", sym, shares, bp, exit_px, realized_d, realized_p, p["StopLoss"], f"{rmk_str} | {exit_rmk}".strip(" |"))
              positions.pop(idx)
              sync_file_to_github(positions, POSITIONS_FILE)
              st.rerun()
            if st.button("Delete Without Logging", use_container_width=True, key=f"{key_prefix}_del_{p['id']}"):
              positions.pop(idx)
              sync_file_to_github(positions, POSITIONS_FILE)
              st.rerun()
      st.markdown("<hr style='margin:6px 0;'>", unsafe_allow_html=True)
  else:
    st.info("No active positions currently open. Use Log a New Position above to start tracking.")

  st.markdown("### Complete Trade Ledger & Excel Export")
  lc1, lc2, lc3 = st.columns([1.4, 1.4, 2.2])
  default_start = datetime(2025, 1, 1).date()
  default_end = datetime.now().date()
  from_dt = lc1.date_input("From Date", value=default_start, key=f"{key_prefix}_lfrom")
  to_dt = lc2.date_input("To Date", value=default_end, key=f"{key_prefix}_lto")
  ledger_filter = lc3.selectbox(
    "Filter Ledger View",
    ["All Records (Open Positions + Closed/Historical)", "Open Positions Only", "Closed & Partial Sales Only", "Buys & Adds Only"],
    key=f"{key_prefix}_lflt"
  )
  combined_rows = []
  from_str, to_str = from_dt.strftime("%Y-%m-%d"), to_dt.strftime("%Y-%m-%d")
  if ledger_filter in ("All Records (Open Positions + Closed/Historical)", "Open Positions Only"):
    for p in positions:
      b_dt = str(p.get("BuyDate", datetime.now().strftime("%Y-%m-%d")))[:10]
      if from_str <= b_dt <= to_str:
        sym = p["Ticker"]
        bp = float(p["BuyPrice"])
        shs = int(p["Shares"])
        lv_px = float(data_dict.get(sym, {}).get("Price", bp))
        u_pnl = (lv_px - bp) * shs
        u_pct = ((lv_px - bp) / bp) * 100.0 if bp > 0 else 0.0
        combined_rows.append({
          "Date": b_dt,
          "Status / Action": "OPEN POSITION",
          "Ticker": sym,
          "Shares": shs,
          "Buy Price ($)": round(bp, 2),
          "Sell / Live Price ($)": round(lv_px, 2),
          "Gain / Loss ($)": round(u_pnl, 2),
          "Gain / Loss (%)": round(u_pct, 2),
          "Stop-Loss ($)": round(float(p.get("StopLoss", 0.0)), 2),
          "Remarks / Thesis": p.get("Remarks", "")
        })
  if ledger_filter != "Open Positions Only":
    for entry in reversed(trade_ledger):
      e_dt = str(entry.get("Date", ""))[:10]
      act = entry.get("Action", "BUY")
      if not (from_str <= e_dt <= to_str):
        continue
      if ledger_filter == "Closed & Partial Sales Only" and act not in ("SELL PARTIAL", "CLOSE"):
        continue
      if ledger_filter == "Buys & Adds Only" and act not in ("BUY", "ADD"):
        continue
      combined_rows.append({
        "Date": e_dt,
        "Status / Action": act,
        "Ticker": entry.get("Ticker", ""),
        "Shares": int(entry.get("Shares", 0)),
        "Buy Price ($)": round(float(entry.get("BuyPrice", 0.0)), 2),
        "Sell / Live Price ($)": round(float(entry["SellPrice"]), 2) if entry.get("SellPrice") is not None else round(float(entry.get("BuyPrice", 0.0)), 2),
        "Gain / Loss ($)": round(float(entry.get("Gain_Loss_USD", 0.0)), 2),
        "Gain / Loss (%)": round(float(entry.get("Gain_Loss_Pct", 0.0)), 2),
        "Stop-Loss ($)": round(float(entry.get("StopLoss", 0.0)), 2),
        "Remarks / Thesis": entry.get("Remarks", "")
      })
  if combined_rows:
    df_ledger = pd.DataFrame(combined_rows)
    st.dataframe(df_ledger, use_container_width=True, hide_index=True)
    tot_gl = df_ledger["Gain / Loss ($)"].sum()
    st.markdown(f"**Filtered Period Net Gain / Loss:** `${tot_gl:+,.2f}` across `{len(df_ledger)}` records.")
    dl_c1, dl_c2 = st.columns(2)
    try:
      excel_buf = io.BytesIO()
      with pd.ExcelWriter(excel_buf, engine="openpyxl") as writer:
        df_ledger.to_excel(writer, sheet_name="Trade_Ledger", index=False)
        summary_df = pd.DataFrame([
          {"Metric": "Report Date Interval", "Value": f"{from_str} to {to_str}"},
          {"Metric": "Total Invested Cost (Open)", "Value": round(tot_invested, 2)},
          {"Metric": "Current Market Value (Open)", "Value": round(tot_value, 2)},
          {"Metric": "Today's Daily Portfolio Gain ($)", "Value": round(daily_pnl, 2)},
          {"Metric": "Total Unrealized P&L ($)", "Value": round(unreal_pnl, 2)},
          {"Metric": "Total Closed Realized P&L ($)", "Value": round(realized_total, 2)},
          {"Metric": "Combined Net P&L ($)", "Value": round(unreal_pnl + realized_total, 2)}
        ])
        summary_df.to_excel(writer, sheet_name="Portfolio_Summary", index=False)
      dl_c1.download_button(
        "Download Trade Ledger Excel (.xlsx)",
        data=excel_buf.getvalue(),
        file_name=f"trade_ledger_{from_str}_to_{to_str}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        use_container_width=True,
        key=f"{key_prefix}_dl_xlsx"
      )
    except Exception:
      pass
    dl_c2.download_button(
      "Download Trade Ledger CSV (.csv)",
      data=df_ledger.to_csv(index=False).encode("utf-8"),
      file_name=f"trade_ledger_{from_str}_to_{to_str}.csv",
      mime="text/csv",
      use_container_width=True,
      key=f"{key_prefix}_dl_csv"
    )
  else:
    st.caption("No ledger entries found in the selected date range.")


# --- 5 OPTION SAMURAI PRESETS (PARALLEL ENGINE + SCENARIO OPTIMIZER + EARNINGS GUARD) ---
def log_options_ledger_entry(action_type, ticker, opt_type, exp_str, strike, contracts, buy_prem, sell_prem, pnl_dollar, pnl_pct, opt_stop, stock_stop, remarks, dt_str=None):
  entry = {
    "Date": dt_str or datetime.now().strftime("%Y-%m-%d"),
    "Timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
    "Action": action_type,
    "Ticker": ticker,
    "Option_Type": opt_type,
    "Expiration": str(exp_str)[:10],
    "Strike": round(float(strike), 2),
    "Contracts": int(contracts),
    "Buy_Premium": round(float(buy_prem), 2),
    "Sell_Or_Live_Premium": round(float(sell_prem), 2) if sell_prem is not None else round(float(buy_prem), 2),
    "Gain_Loss_USD": round(float(pnl_dollar), 2) if pnl_dollar is not None else 0.0,
    "Gain_Loss_Pct": round(float(pnl_pct), 2) if pnl_pct is not None else 0.0,
    "Option_Stop": round(float(opt_stop), 2) if opt_stop is not None else 0.0,
    "Stock_Stop": round(float(stock_stop), 2) if stock_stop is not None else 0.0,
    "Remarks": str(remarks or "").strip()
  }
  options_ledger.append(entry)
  sync_file_to_github(options_ledger, OPTIONS_LEDGER_FILE)


def _fetch_yf_v7_options_json(sym, exp_epoch=None):
  """Direct lightweight fallback to Yahoo Finance v7/finance/options endpoint."""
  hdrs = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json"
  }
  enc_sym = urllib.parse.quote(str(sym).strip().upper())
  qs = f"?date={int(exp_epoch)}" if exp_epoch else ""
  for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
    url = f"https://{host}/v7/finance/options/{enc_sym}{qs}"
    try:
      req = urllib.request.Request(url, headers=hdrs)
      with urllib.request.urlopen(req, timeout=5.5) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
      res = ((payload.get("optionChain") or {}).get("result")) or []
      if res:
        return res[0]
    except Exception:
      continue
  return None


def _fetch_option_expirations_resilient(sym):
  """Returns sorted list of YYYY-MM-DD option expiration dates via yfinance with v7 JSON fallback. Never caches empty."""
  cache = st.session_state.get("opt_chain_cache", {})
  if not isinstance(cache, dict):
    cache = {}
  c_key = f"exp_{sym}"
  hit = cache.get(c_key)
  if hit and (time.time() - float(hit.get("ts", 0)) < 600) and hit.get("data"):
    return hit["data"]

  exps = []
  try:
    exps = list(yf.Ticker(sym).options or [])
  except Exception:
    exps = []
  if not exps:
    v7 = _fetch_yf_v7_options_json(sym)
    if v7:
      for ep in (v7.get("expirationDates") or []):
        try:
          exps.append(datetime.fromtimestamp(int(ep), tz=timezone.utc).strftime("%Y-%m-%d"))
        except Exception:
          continue
  exps = sorted(list(dict.fromkeys([str(e)[:10] for e in exps if e])))
  if exps:
    cache[c_key] = {"ts": time.time(), "data": exps}
    st.session_state["opt_chain_cache"] = cache
  return exps


def _fetch_option_chain_resilient(sym, exp_str):
  """Returns (calls_df, puts_df) for (sym, exp_str) via yfinance with v7 JSON fallback. Never caches empty chains."""
  cache = st.session_state.get("opt_chain_cache", {})
  if not isinstance(cache, dict):
    cache = {}
  c_key = f"ch_{sym}_{exp_str}"
  hit = cache.get(c_key)
  if hit and (time.time() - float(hit.get("ts", 0)) < 300):
    c_df, p_df = hit.get("calls"), hit.get("puts")
    if (c_df is not None and not c_df.empty) or (p_df is not None and not p_df.empty):
      return c_df, p_df

  calls_df, puts_df = pd.DataFrame(), pd.DataFrame()
  try:
    ch = yf.Ticker(sym).option_chain(exp_str)
    if ch is not None:
      if ch.calls is not None and not ch.calls.empty:
        calls_df = ch.calls
      if ch.puts is not None and not ch.puts.empty:
        puts_df = ch.puts
  except Exception:
    pass

  if calls_df.empty and puts_df.empty:
    try:
      ep_dt = datetime.strptime(exp_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
      v7 = _fetch_yf_v7_options_json(sym, exp_epoch=int(ep_dt.timestamp()))
      if v7 and (v7.get("options") or []):
        opt0 = v7["options"][0]
        if opt0.get("calls"):
          calls_df = pd.DataFrame(opt0["calls"])
        if opt0.get("puts"):
          puts_df = pd.DataFrame(opt0["puts"])
    except Exception:
      pass

  if (not calls_df.empty) or (not puts_df.empty):
    cache[c_key] = {"ts": time.time(), "calls": calls_df, "puts": puts_df}
    st.session_state["opt_chain_cache"] = cache
  return calls_df, puts_df


def _select_target_expirations(exp_list, now_dt):
  exp_with_dte = []
  for e_str in exp_list:
    try:
      dte = (datetime.strptime(e_str, "%Y-%m-%d") - now_dt).days
      if dte >= 3:
        exp_with_dte.append((dte, e_str))
    except Exception:
      continue
  if not exp_with_dte:
    return []
  chosen_exps = []
  leaps_pool = [x for x in exp_with_dte if 240 <= x[0] <= 600]
  if not leaps_pool:
    leaps_pool = [x for x in exp_with_dte if x[0] >= 160]
  if leaps_pool:
    chosen_exps.append(sorted(leaps_pool, key=lambda x: abs(x[0] - 365))[0])

  short_pool = [x for x in exp_with_dte if 14 <= x[0] <= 45]
  if not short_pool:
    short_pool = [x for x in exp_with_dte if 5 <= x[0] <= 60]
  if short_pool:
    s1 = sorted(short_pool, key=lambda x: abs(x[0] - 25))[0]
    chosen_exps.append(s1)
    s2_pool = [x for x in short_pool if x[1] != s1[1]]
    if s2_pool:
      chosen_exps.append(sorted(s2_pool, key=lambda x: abs(x[0] - 42))[0])

  med_pool = [x for x in exp_with_dte if 50 <= x[0] <= 130]
  if med_pool:
    chosen_exps.append(sorted(med_pool, key=lambda x: abs(x[0] - 75))[0])

  if not chosen_exps:
    chosen_exps = exp_with_dte[:3]

  seen_e, uniq_exps = set(), []
  for dte, e_s in chosen_exps:
    if e_s not in seen_e:
      seen_e.add(e_s)
      uniq_exps.append((dte, e_s))
  return uniq_exps


def _scan_single_ticker_option_presets(
  sym, stock_price, target_price, stop_price, sma150, ema50, atr14, rv30,
  playbook_cat, tct_action, below_sma150, is_stage2_hl, is_squeeze,
  earnings_days=None, scenario_days=14, custom_target=None, unrestricted_scenario=False
):
  """Scans a single ticker's option chains across all 5 presets (off-hours safe). Returns (preset_hits, all_liquid, chain_ok)."""
  candidates = []
  all_liquid = []
  chain_ok = False
  try:
    exp_list = _fetch_option_expirations_resilient(sym)
    if not exp_list:
      return candidates, all_liquid, False
    now_dt = datetime.now(ZoneInfo("America/New_York")).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    uniq_exps = _select_target_expirations(exp_list, now_dt)
    if not uniq_exps:
      return candidates, all_liquid, False

    eff_target = float(custom_target) if (custom_target and float(custom_target) > 0) else float(target_price)
    bear_target = float(custom_target) if (unrestricted_scenario and custom_target and float(custom_target) > 0) else min(float(stop_price) * 0.94, stock_price * 0.90)
    bear_stop = max(float(ema50) * 1.02, stock_price * 1.04)

    for dte, e_str in uniq_exps:
      calls_df, puts_df = _fetch_option_chain_resilient(sym, e_str)
      if calls_df.empty and puts_df.empty:
        continue
      chain_ok = True
      T_yr = max(dte / 365.0, 2.0 / 365.0)

      # Preset 5: Earnings Expected-Move Guard (ATM Straddle Implied Move)
      earn_in_dte = (earnings_days is not None and 0 <= int(earnings_days) <= dte)
      implied_move_pct = None
      if earn_in_dte and not calls_df.empty and not puts_df.empty:
        try:
          ac = calls_df.iloc[(calls_df["strike"] - stock_price).abs().argsort()[:1]].iloc[0]
          ap = puts_df.iloc[(puts_df["strike"] - stock_price).abs().argsort()[:1]].iloc[0]
          cm = _extract_contract_metrics(ac, stock_price, float(ac["strike"]), T_yr, "CALL", rv30=rv30)["Mid"]
          pm = _extract_contract_metrics(ap, stock_price, float(ap["strike"]), T_yr, "PUT", rv30=rv30)["Mid"]
          implied_move_pct = round(((cm + pm) / stock_price) * 100.0, 1)
        except Exception:
          pass
      earn_guard_str = f"EARN {int(earnings_days)}d (+/-{implied_move_pct:.1f}%)" if (earn_in_dte and implied_move_pct) else (f"EARN {int(earnings_days)}d" if earn_in_dte else "Clear")

      def _eval_side(df_side, opt_type):
        if df_side is None or df_side.empty:
          return
        is_call = (opt_type == "CALL")
        k_min = stock_price * (0.35 if dte >= 160 and is_call else 0.80)
        k_max = stock_price * (1.20 if is_call else 1.18)
        sub_df = df_side[(df_side["strike"] >= k_min) & (df_side["strike"] <= k_max)]
        for _, rw in sub_df.iterrows():
          K = float(rw.get("strike", 0.0) or 0.0)
          if K <= 0:
            continue
          m = _extract_contract_metrics(rw, stock_price, K, T_yr, opt_type, rv30=rv30)
          abs_d = abs(m["Delta"])
          if abs_d < 0.22 or abs_d > 0.95:
            continue
          mid = m["Mid"]
          spr_val = m["Spread_Pct"]
          has_activity = (m["OpenInterest"] >= 5) or (m["Volume"] >= 5) or (m["Last"] > 0) or m["Has_Quote"]
          if not has_activity:
            continue

          def _spr_ok(max_s):
            if spr_val is not None:
              return spr_val <= max_s
            # Off-hours / missing bid-ask fallback: accept if contract has verified trading/OI activity
            return (m["OpenInterest"] >= 10) or (m["Volume"] >= 5) or (m["Last"] > 0)

          be = round(K + mid, 2) if is_call else round(K - mid, 2)
          be_dist = abs(be - stock_price)
          ann_fin_cost = round(((m["Extrinsic"] / max(K, 0.01)) * (365.0 / max(dte, 1))) * 100.0, 2) if is_call else 0.0

          hold_d = min(max(int(scenario_days), 2), max(dte - 1, 1))
          T_scen = max((dte - hold_d) / 365.0, 1.0 / 365.0)
          scen_tgt_s = eff_target if is_call else bear_target
          scen_stp_s = float(stop_price) if is_call else bear_stop
          proj_tgt = _bs_greeks(scen_tgt_s, K, T_scen, r=0.045, sigma=m["IV_Raw"], opt_type=opt_type)["price"]
          proj_stp = _bs_greeks(scen_stp_s, K, max((dte - min(hold_d, 5)) / 365.0, 1.0 / 365.0), r=0.045, sigma=m["IV_Raw"], opt_type=opt_type)["price"]
          if dte <= 60:
            proj_stp = min(proj_stp, mid * 0.72)
          proj_ret_pct = round(((proj_tgt - mid) / max(mid, 0.05)) * 100.0, 1)
          opt_risk = max(mid - proj_stp, mid * 0.10, 0.05)
          opt_reward = max(proj_tgt - mid, 0.01)
          opt_rr = round(opt_reward / opt_risk, 2)
          share_ret_pct = abs((scen_tgt_s - stock_price) / max(stock_price, 0.01)) * 100.0
          lev_vs_shares = round(proj_ret_pct / max(share_ret_pct, 0.5), 2)

          presets_hit = []
          # 1. LEAPS Stock Replacement
          if (
            is_call and (240 <= dte <= 600) and (0.80 <= m["Delta"] <= 0.93)
            and (m["Extrinsic_Pct"] <= 9.0) and _spr_ok(8.5)
            and ((m["OpenInterest"] >= 25) or (m["Volume"] >= 10) or (m["Last"] > 0))
            and (not below_sma150)
          ):
            presets_hit.append("LEAPS Stock Replacement")

          # 2. Cheap Volatility Directional (IV <= 1.05x RV)
          bull_dir = (not below_sma150)
          bear_dir = below_sma150 or (stock_price < ema50)
          if (
            (14 <= dte <= 60) and (0.40 <= abs_d <= 0.70)
            and (m["IV_RV"] <= 1.05) and _spr_ok(12.0)
            and ((is_call and bull_dir) or ((not is_call) and bear_dir))
          ):
            presets_hit.append("Cheap Vol Directional (IV<RV)")

          # 3. Unusual Options Volume / Smart Money
          if (
            (m["Volume"] >= 250) and (m["Vol_OI"] >= 1.2)
            and (be_dist <= max(2.0 * atr14, stock_price * 0.05))
          ):
            presets_hit.append("Unusual Volume / Smart Money")

          # 4. Stock Scenario Optimizer (liquid directional contracts)
          if (
            _spr_ok(15.0) and ((m["OpenInterest"] >= 10) or (m["Volume"] >= 5) or (m["Last"] > 0))
            and (proj_ret_pct >= 10.0) and (opt_rr >= 1.25)
            and ((is_call and bull_dir) or ((not is_call) and bear_dir))
          ):
            presets_hit.append("Scenario Optimizer")

          # 5. Earnings Expected-Move Guard
          if earn_in_dte and (0.35 <= abs_d <= 0.70) and _spr_ok(15.0):
            presets_hit.append("Earnings Guard")

          spr_pen = min(spr_val, 20.0) if spr_val is not None else 4.0
          rank_score = (
            (30.0 if "LEAPS Stock Replacement" in presets_hit else 0.0)
            + (26.0 if "Cheap Vol Directional (IV<RV)" in presets_hit else 0.0)
            + (24.0 if "Unusual Volume / Smart Money" in presets_hit else 0.0)
            + min(opt_rr, 6.0) * 6.0
            + min(max(proj_ret_pct, 0.0), 150.0) * 0.15
            - spr_pen * 1.0
            - (12.0 if (earn_in_dte and dte <= 45 and "LEAPS Stock Replacement" not in presets_hit) else 0.0)
          )
          row_obj = {
            "Ticker": sym,
            "Preset": (" | ".join([p for p in presets_hit if p != "Earnings Guard"][:2]) or ("Earnings Guard" if "Earnings Guard" in presets_hit else "Liquid Contract")),
            "Presets_List": presets_hit,
            "Type": opt_type,
            "Exp": e_str,
            "DTE": dte,
            "Strike": round(K, 2),
            "Stock_Px": round(stock_price, 2),
            "Mid": m["Mid"],
            "Bid": m["Bid"],
            "Ask": m["Ask"],
            "Spread_%": spr_val if spr_val is not None else np.nan,
            "Cost_1x": round(m["Mid"] * 100.0, 0),
            "Delta": m["Delta"],
            "Gamma": m["Gamma"],
            "Theta/d": m["Theta"],
            "Vega": m["Vega"],
            "IV_%": m["IV_Pct"],
            "RV30_%": m["RV30_Pct"],
            "IV/RV": m["IV_RV"],
            "Ext_%": m["Extrinsic_Pct"],
            "AnnFin_%": ann_fin_cost,
            "Vol": m["Volume"],
            "OI": m["OpenInterest"],
            "Vol/OI": m["Vol_OI"],
            "BE": be,
            "Target_S": round(scen_tgt_s, 2),
            "Stop_S": round(scen_stp_s, 2),
            "Proj_Opt": round(proj_tgt, 2),
            "Stop_Opt": round(proj_stp, 2),
            "Proj_%": proj_ret_pct,
            "Opt_RR": opt_rr,
            "vs_Shares": lev_vs_shares,
            "Earn_Guard": earn_guard_str,
            "Implied_Move": implied_move_pct,
            "IV_Raw": m["IV_Raw"],
            "Hold_Days": hold_d,
            "Playbook": tct_action,
            "Rank_Score": round(rank_score, 2)
          }
          all_liquid.append(row_obj)
          if presets_hit or unrestricted_scenario:
            candidates.append(row_obj)

      _eval_side(calls_df, "CALL")
      _eval_side(puts_df, "PUT")
  except Exception:
    pass
  return candidates, all_liquid, chain_ok


def run_parallel_options_scanner(symbols, stock_data_map, earnings_map, scenario_days=14, custom_target_map=None, unrestricted_scenario=False, return_meta=False):
  custom_target_map = custom_target_map or {}
  valid_syms = [s for s in symbols if s in stock_data_map and not any(c in s for c in ["=X", "=F", "-USD", "^"])]

  def _worker(sym):
    d = stock_data_map[sym]
    e_days = earnings_map[sym][0] if sym in earnings_map else None
    return _scan_single_ticker_option_presets(
      sym,
      float(d["Price"]),
      float(d["Target_Price"]),
      float(d["Stop_Price"]),
      float(d["SMA150_Val"]),
      float(d["EMA50_Val"]),
      float(d.get("ATR14", d["Price"] * 0.025)),
      float(d.get("RV30", 0.38)),
      str(d.get("Playbook_Cat", "TREND")),
      str(d.get("TCT_Action", "WAIT")),
      bool(d.get("Below_SMA150", False)),
      bool(d.get("Is_Stage2_Higher_Low", False)),
      bool(d.get("Is_BB_Squeeze", False)),
      earnings_days=e_days,
      scenario_days=scenario_days,
      custom_target=custom_target_map.get(sym),
      unrestricted_scenario=unrestricted_scenario
    )

  all_rows = []
  all_liquid = []
  ok_count = 0
  # Use max_workers=3 so Yahoo options endpoints do not rate-limit Streamlit Cloud
  for cands, liq, ok_flag in _safe_parallel_map(_worker, valid_syms, max_workers=3):
    if ok_flag:
      ok_count += 1
    if cands:
      all_rows.extend(cands)
    if liq:
      all_liquid.extend(liq)
  if return_meta:
    meta = {
      "tickers_total": len(valid_syms),
      "tickers_loaded": ok_count,
      "liquid_evaluated": len(all_liquid),
      "preset_hits": len(all_rows)
    }
    return all_rows, all_liquid, meta
  return all_rows


def render_option_scenario_pl_chart(row_dict):
  """Interactive Plotly P/L Scenario Curve for any selected contract row."""
  sym = row_dict["Ticker"]
  opt_type = row_dict["Type"]
  K = float(row_dict["Strike"])
  S0 = float(row_dict["Stock_Px"])
  mid = float(row_dict["Mid"])
  dte = int(row_dict["DTE"])
  iv = float(row_dict.get("IV_Raw", row_dict["IV_%"] / 100.0))
  hold_d = int(row_dict.get("Hold_Days", min(14, max(dte - 1, 1))))
  tgt_s = float(row_dict["Target_S"])
  stp_s = float(row_dict["Stop_S"])
  be = float(row_dict["BE"])

  s_min = max(0.5, min(S0 * 0.78, stp_s * 0.94))
  s_max = max(S0 * 1.25, tgt_s * 1.08)
  s_grid = np.linspace(s_min, s_max, 80)
  T_hold = max((dte - hold_d) / 365.0, 1.0 / 365.0)
  T_half = max((dte * 0.5) / 365.0, 1.0 / 365.0)

  pnl_hold_pct, pnl_half_pct, pnl_exp_pct = [], [], []
  pnl_hold_usd = []
  for s_val in s_grid:
    p_h = _bs_greeks(s_val, K, T_hold, r=0.045, sigma=iv, opt_type=opt_type)["price"]
    p_m = _bs_greeks(s_val, K, T_half, r=0.045, sigma=iv, opt_type=opt_type)["price"]
    p_e = max(s_val - K, 0.0) if opt_type == "CALL" else max(K - s_val, 0.0)
    pnl_hold_pct.append(((p_h - mid) / max(mid, 0.05)) * 100.0)
    pnl_half_pct.append(((p_m - mid) / max(mid, 0.05)) * 100.0)
    pnl_exp_pct.append(((p_e - mid) / max(mid, 0.05)) * 100.0)
    pnl_hold_usd.append((p_h - mid) * 100.0)

  fig = go.Figure()
  fig.add_trace(go.Scatter(
    x=s_grid, y=pnl_hold_pct, mode="lines",
    name=f"Projected P&L in {hold_d}d (%)",
    line=dict(color="#0f5132", width=2.6),
    customdata=np.array(pnl_hold_usd),
    hovertemplate="Stock: $%{x:.2f}<br>Option Return: %{y:+.1f}%<br>P&L / Contract: $%{customdata:+,.0f}<extra></extra>"
  ))
  fig.add_trace(go.Scatter(
    x=s_grid, y=pnl_half_pct, mode="lines",
    name=f"Mid-Life ({int(dte * 0.5)} DTE rem)",
    line=dict(color="#c5a059", width=1.6, dash="dot")
  ))
  fig.add_trace(go.Scatter(
    x=s_grid, y=pnl_exp_pct, mode="lines",
    name="At Expiration",
    line=dict(color="#64748b", width=1.5, dash="dash")
  ))
  fig.add_hline(y=0, line_color="#1a1a1a", line_width=1)
  fig.add_vline(x=S0, line_color="#334155", line_dash="dot", annotation_text=f"Now ${S0:.2f}", annotation_position="top")
  fig.add_vline(x=tgt_s, line_color="#15803d", line_dash="dash", annotation_text=f"Target ${tgt_s:.2f}", annotation_position="top right")
  fig.add_vline(x=stp_s, line_color="#b91c1c", line_dash="dash", annotation_text=f"Stop ${stp_s:.2f}", annotation_position="bottom left")
  fig.add_vline(x=be, line_color="#2563eb", line_dash="dot", annotation_text=f"BE ${be:.2f}", annotation_position="bottom right")
  fig.update_layout(
    title=dict(text=f"Scenario P&L Curve: {sym} {row_dict['Exp']} ${K:g} {opt_type} (Entry ${mid:.2f} | {dte} DTE | IV {row_dict['IV_%']:.1f}%)", font=dict(size=13, color="#0f291e")),
    height=330,
    margin=dict(l=12, r=18, t=42, b=16),
    xaxis_title=f"{sym} Underlying Price ($)",
    yaxis_title="Option Return (%)",
    paper_bgcolor="#ffffff",
    plot_bgcolor="#fbf9f4",
    legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0, font=dict(size=10))
  )
  st.plotly_chart(fig, use_container_width=True)


def _build_qqq_vxn_hedge_candidates(account_size=100000):
  """Fetches live QQQ 60-90 DTE Long Put, Bear Put Spread, and PSQ hedge suggestions sized to 2-3% of account."""
  quotes = fetch_v8_quotes_batch(("QQQ", "^VXN", "^VIX", "PSQ"), refresh_bucket=int(time.time() // 45))
  qqq_q = quotes.get("QQQ") or {"Price": 650.0, "Change_Pct": 0.0}
  vxn_q = quotes.get("^VXN") or {"Price": 24.0, "Change_Pct": 0.0}
  vix_q = quotes.get("^VIX") or {"Price": 20.0, "Change_Pct": 0.0}
  psq_q = quotes.get("PSQ") or {"Price": 35.0, "Change_Pct": 0.0}

  qqq_px = float(qqq_q["Price"])
  vxn_val = float(vxn_q["Price"])
  vix_val = float(vix_q["Price"])
  psq_px = float(psq_q["Price"])
  budget_2pct = max(200.0, float(account_size) * 0.02)
  budget_3pct = max(300.0, float(account_size) * 0.03)

  if vxn_val < 22.0:
    zone = "CALM"
    zone_title = "CALM ZONE (VXN < 22) — BUY CHEAP PUT INSURANCE"
    zone_action = "Best window to buy 60–90 DTE OTM QQQ Long Puts (7%–10% OTM) sized to 2%–3% of account."
    zone_bg, zone_fg, zone_bd = "#dcfce7", "#14532d", "#86efac"
  elif vxn_val < 25.0:
    zone = "UNEASY"
    zone_title = "UNEASY ZONE (VXN 22–25) — USE BEAR PUT SPREADS OR PSQ"
    zone_action = "Outright puts are getting pricier. Switch to 60–90 DTE QQQ Bear Put Spreads (~8% / ~15% OTM) or PSQ (-1x ETF) to avoid overpaying for IV."
    zone_bg, zone_fg, zone_bd = "#fef9c3", "#854d0e", "#fde047"
  elif vxn_val <= 35.0:
    zone = "STRESSED"
    zone_title = "STRESSED ZONE (VXN 25–35) — DO NOT CHASE OVERPRICED PUTS"
    zone_action = "Put premiums are elevated. Do NOT buy new outright puts here. Hold existing hedges and start scaling out profits in pieces at 2x–5x."
    zone_bg, zone_fg, zone_bd = "#ffedd5", "#9a3412", "#fdba74"
  else:
    zone = "CRISIS"
    zone_title = "CRISIS ZONE (VXN > 35) — HARVEST REMAINING HEDGES INTO PANIC"
    zone_action = "Peak fear spike. Buy NO new puts — take profits on remaining hedges into the panic and prepare to redeploy into quality leaders / LEAPS."
    zone_bg, zone_fg, zone_bd = "#fee2e2", "#991b1b", "#fca5a5"

  long_puts = []
  bear_spreads = []
  chosen_exp_str, chosen_dte = None, 75
  try:
    exps = _fetch_option_expirations_resilient("QQQ")
    now_dt = datetime.now(ZoneInfo("America/New_York")).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    exp_dtes = []
    for e_s in exps:
      try:
        d_l = (datetime.strptime(e_s, "%Y-%m-%d") - now_dt).days
        if 45 <= d_l <= 115:
          exp_dtes.append((d_l, e_s))
      except Exception:
        continue
    if not exp_dtes and exps:
      for e_s in exps:
        try:
          d_l = (datetime.strptime(e_s, "%Y-%m-%d") - now_dt).days
          if d_l >= 25:
            exp_dtes.append((d_l, e_s))
        except Exception:
          continue
    if exp_dtes:
      chosen_dte, chosen_exp_str = sorted(exp_dtes, key=lambda x: abs(x[0] - 75))[0]
      _, puts_df = _fetch_option_chain_resilient("QQQ", chosen_exp_str)
      if puts_df is not None and not puts_df.empty:
        T_yr = max(chosen_dte / 365.0, 2.0 / 365.0)
        k_low = qqq_px * 0.80
        k_high = qqq_px * 0.96
        sub_p = puts_df[(puts_df["strike"] >= k_low) & (puts_df["strike"] <= k_high)].sort_values("strike", ascending=False)
        parsed_puts = []
        for _, rw in sub_p.iterrows():
          K = float(rw.get("strike", 0.0) or 0.0)
          if K <= 0:
            continue
          m = _extract_contract_metrics(rw, qqq_px, K, T_yr, "PUT", rv30=max(vxn_val / 100.0, 0.22))
          otm_pct = ((qqq_px - K) / qqq_px) * 100.0
          parsed_puts.append((K, otm_pct, m))

        # Long Put candidates: ~6% to 11% OTM
        lp_pool = [x for x in parsed_puts if 5.5 <= x[1] <= 11.5]
        if not lp_pool:
          lp_pool = sorted(parsed_puts, key=lambda x: abs(x[1] - 8.0))[:4]
        for K, otm_pct, m in sorted(lp_pool, key=lambda x: abs(x[1] - 8.0))[:4]:
          cost_1 = m["Mid"] * 100.0
          qty_sug = max(1, int(budget_2pct // max(cost_1, 1.0)))
          # Estimate payout if QQQ drops 15% over 30d with IV +35%
          T_crash = max((chosen_dte - min(30, chosen_dte - 5)) / 365.0, 1.0 / 365.0)
          crash_iv = min(m["IV_Raw"] * 1.35, 1.20)
          p_15 = _bs_greeks(qqq_px * 0.85, K, T_crash, r=0.045, sigma=crash_iv, opt_type="PUT")["price"]
          mult_15 = round(p_15 / max(m["Mid"], 0.05), 1)
          long_puts.append({
            "Exp": chosen_exp_str, "DTE": chosen_dte, "Strike": round(K, 1),
            "OTM_%": f"-{otm_pct:.1f}%", "Mid": m["Mid"], "Cost_1x": round(cost_1, 0),
            "Qty_2%": qty_sug, "Total_Debit": round(qty_sug * cost_1, 0),
            "Delta": m["Delta"], "IV_%": m["IV_Pct"],
            "Est_If_QQQ_-15%": f"${p_15:.2f} ({mult_15:.1f}x)",
            "Take_Profit_2x_5x": f"${m['Mid']*2:.2f} – ${m['Mid']*5:.2f}"
          })

        # Bear Put Spread candidates: Buy ~7-9% OTM, Sell ~14-17% OTM
        long_leg_cands = sorted(parsed_puts, key=lambda x: abs(x[1] - 8.0))[:2]
        short_leg_cands = sorted(parsed_puts, key=lambda x: abs(x[1] - 15.0))[:2]
        for K_l, otm_l, m_l in long_leg_cands:
          for K_s, otm_s, m_s in short_leg_cands:
            if K_s >= K_l - 10.0:
              continue
            net_deb = max(m_l["Mid"] - m_s["Mid"], 0.15)
            width = K_l - K_s
            max_prof = max(width - net_deb, 0.05)
            rr_sp = round(max_prof / net_deb, 2)
            cost_1 = net_deb * 100.0
            qty_sug = max(1, int(budget_2pct // max(cost_1, 1.0)))
            bear_spreads.append({
              "Exp": chosen_exp_str, "DTE": chosen_dte,
              "Spread": f"Buy ${K_l:g}P / Sell ${K_s:g}P",
              "Width": f"${width:g}", "Net_Debit": round(net_deb, 2),
              "Cost_1x": round(cost_1, 0), "Qty_2%": qty_sug,
              "Max_Profit_1x": round(max_prof * 100.0, 0),
              "Max_RR": f"{rr_sp:.1f}x",
              "Take_Profit_2x_3x": f"${net_deb*2:.2f} – ${min(width, net_deb*3):.2f}"
            })
  except Exception:
    pass

  return {
    "qqq_px": qqq_px, "vxn": vxn_val, "vix": vix_val, "psq_px": psq_px,
    "zone": zone, "zone_title": zone_title, "zone_action": zone_action,
    "zone_bg": zone_bg, "zone_fg": zone_fg, "zone_bd": zone_bd,
    "budget_2pct": budget_2pct, "budget_3pct": budget_3pct,
    "psq_shares_3pct": max(1, int(budget_3pct // max(psq_px, 1.0))),
    "exp": chosen_exp_str, "dte": chosen_dte,
    "long_puts": long_puts, "bear_spreads": bear_spreads[:4]
  }


def render_qqq_vxn_hedge_panel():
  h = _build_qqq_vxn_hedge_candidates(account_size=settings.get("account_size", 100000))
  vxn = h["vxn"]
  st.markdown(
    f'<div style="background:{h["zone_bg"]};border:1px solid {h["zone_bd"]};color:{h["zone_fg"]};'
    f'border-radius:8px;padding:11px 14px;margin:6px 0 10px 0;">'
    f'<div style="font-size:0.74rem;font-weight:800;letter-spacing:0.05em;text-transform:uppercase;">'
    f'LIVE VXN PUT INSURANCE GAUGE — QQQ ${h["qqq_px"]:,.2f} | VXN {vxn:.2f} | VIX {h["vix"]:.2f}</div>'
    f'<div style="font-size:0.96rem;font-weight:800;margin-top:3px;">{h["zone_title"]}</div>'
    f'<div style="font-size:0.82rem;margin-top:3px;">{h["zone_action"]}</div></div>',
    unsafe_allow_html=True
  )
  zones_meta = [
    ("CALM", "VXN < 22 (Calm)", "BUY LONG PUTS", "Insurance is cheap. Deploy 2%–3% into 60–90 DTE OTM QQQ Long Puts (~7%–10% OTM).", "#f0fdf4"),
    ("UNEASY", "VXN 22–25 (Uneasy)", "BEAR PUT SPREAD / PSQ", "IV rising. Finance put cost with a 60–90 DTE Bear Put Spread or buy PSQ (-1x ETF).", "#fffbeb"),
    ("STRESSED", "VXN 25–35 (Stressed)", "HOLD & SCALE OUT (2x–5x)", "Do NOT chase pricey puts. Hold active hedges and take partial profits at 2x–5x.", "#fff7ed"),
    ("CRISIS", "VXN > 35 (Crisis)", "HARVEST INTO PANIC", "Buy nothing new. Sell remaining puts into extreme fear & prepare to buy leaders.", "#fef2f2")
  ]
  cards_g = []
  for z_code, z_lbl, z_act, z_desc, z_bg in zones_meta:
    act_cls = " vxn-zone-active" if h["zone"] == z_code else ""
    now_tag = ' <span class="badge badge-tct-buy">NOW</span>' if h["zone"] == z_code else ""
    cards_g.append(
      f'<div class="vxn-zone-card{act_cls}" style="background:{z_bg};">'
      f'<div style="font-weight:800;color:#0f291e;">{z_lbl}{now_tag}</div>'
      f'<div style="font-weight:700;color:#b91c1c;margin:2px 0;">{z_act}</div>'
      f'<div style="color:#334155;">{z_desc}</div></div>'
    )
  st.markdown(f'<div class="vxn-gauge-grid">{"".join(cards_g)}</div>', unsafe_allow_html=True)

  if h["zone"] in ("STRESSED", "CRISIS"):
    st.warning(
      f"Timing Guard Active: VXN is {vxn:.2f} (above 25). Buying outright puts now means paying panic IV premiums. "
      f"The 60–90 DTE QQQ contracts below are shown strictly as reference strikes to watch once VXN cools back below 22–25."
    )

  st.markdown(f"#### 1. QQQ Long Put Insurance (Best When VXN < 22 | 2% Budget = ${h['budget_2pct']:,.0f})")
  if h["long_puts"]:
    st.dataframe(pd.DataFrame(h["long_puts"]), use_container_width=True, hide_index=True)
  else:
    st.caption("Could not load QQQ 60–90 DTE put chain right now. Tap Scan Top 10 Now to retry.")

  st.markdown(f"#### 2. QQQ Bear Put Spreads (Best When VXN 22–25 | Cuts Cost ~40%–50%)")
  if h["bear_spreads"]:
    st.dataframe(pd.DataFrame(h["bear_spreads"]), use_container_width=True, hide_index=True)
  else:
    st.caption("No QQQ bear put spread pairs loaded on this refresh.")

  st.markdown(
    f'<div class="stock-card">'
    f'<b>3. Non-Options Alternative — PSQ (-1x Inverse Nasdaq-100 ETF):</b> '
    f'Live Price <b class="num">${h["psq_px"]:,.2f}</b> | 3% Account Allocation (${h["budget_3pct"]:,.0f}) = '
    f'<b class="num">{h["psq_shares_3pct"]} shares</b>. '
    f'Click <a href="?inspect=PSQ" target="_self" class="ticker-link">PSQ</a> to view chart.'
    f'</div>',
    unsafe_allow_html=True
  )

  with st.expander("Plain-English Guide: Long Put vs. Bear Put Spread vs. PSQ vs. SQQQ (When to Buy & Sell)", expanded=True):
    st.markdown(
      "- **Long Put (`VXN < 22`, 60–90 DTE, ~7%–10% OTM):** Pure crash insurance. You pay a small fixed debit upfront (that debit is your maximum possible loss). If QQQ drops 10%–20%, you win twice: from the price drop *and* from rising fear (Implied Volatility spike), creating 3x–10x convexity.\n"
      "- **Bear Put Spread (`VXN 22–25`, Buy ~8% OTM Put + Sell ~15% OTM Put):** Used when volatility starts creeping up and outright puts cost too much. Selling the further-OTM put collects credit that cuts your upfront cost roughly in half and cushions IV crush. The trade-off: your maximum profit is capped at the lower strike (`Width - Net Debit`).\n"
      "- **`PSQ` (-1x Inverse Nasdaq ETF):** Moves roughly `+1%` for every `-1%` QQQ falls. Trades like a normal stock with **no expiration date**, no theta time decay, and no options spread approval needed — best simple hedge for 3%–5% of an account.\n"
      "- **`SQQQ` (-3x Inverse Nasdaq ETF — Caution):** Moves `-3x` daily, **but resets every single day**. In a choppy, sideways market, `SQQQ` leaks value relentlessly even if QQQ finishes flat. Treat `SQQQ` strictly as a short multi-day tactical tool, never as a buy-and-hold quarterly hedge.\n"
      "- **When to Sell / Harvest Hedges:** Never wait for expiration hoping for a bigger crash. Under `2x` gain: hold and let the insurance work. At **`2x–5x` gain** (or when **`VXN` spikes into 25–35+**): sell in pieces to lock in cash, and exit the final piece if `VXN > 35`."
    )


def render_options_cockpit_tab():
  st.markdown("<h1>Options Cockpit: Quantitative Presets & Active Ledger</h1>", unsafe_allow_html=True)
  if "Options Radar" not in watchlists or not isinstance(watchlists["Options Radar"], list):
    watchlists["Options Radar"] = ["MSFT", "NVDA", "APP", "AXP", "ABBV", "AMD", "MU", "PLTR", "AVGO", "COHR", "VRT", "HOOD", "ADPT"]

  radar_syms = list(watchlists["Options Radar"])
  active_wl_syms = list(watchlists.get("Active Portfolio", []))
  pos_opt_syms = [str(p.get("Ticker", "")).strip().upper() for p in options_positions if p.get("Ticker")]
  pos_stk_syms = [str(p.get("Ticker", "")).strip().upper() for p in positions if p.get("Ticker")]
  all_opt_syms = list(dict.fromkeys(radar_syms + active_wl_syms + pos_opt_syms + pos_stk_syms))
  stock_data_map = fetch_batch_market_data(all_opt_syms, account_size=settings["account_size"]) if all_opt_syms else {}
  earnings_map = fetch_upcoming_earnings_map(all_opt_syms) if all_opt_syms else {}

  risk_data = render_unified_portfolio_risk_strip(stock_data_map)

  opt_tab1, opt_tab2, opt_tab3 = st.tabs([
    f"1. Quantitative Preset Matrix ({len(radar_syms)} Radar)",
    "2. Stock Scenario Optimizer & Deep Chain",
    f"3. Active Options Portfolio & Ledger ({len(options_positions)} Open)"
  ])

  with opt_tab1:
    c_p1, c_p2, c_p3, c_p4, c_p5 = st.columns([1.8, 1.5, 1.5, 1.1, 0.9])
    with c_p1:
      preset_filter = st.selectbox(
        "Preset Model",
        [
          "All 5 Presets (Top Ranked)",
          "1. LEAPS Stock Replacement",
          "2. Cheap Vol Directional (IV < RV)",
          "3. Unusual Volume / Smart Money",
          "4. Scenario Optimizer (Playbook Target)",
          "5. Earnings Expected-Move Guard",
          "6. Portfolio Hedge / Insurance (QQQ VXN)"
        ],
        index=0,
        label_visibility="collapsed"
      )
    with c_p2:
      scan_universe_choice = st.selectbox(
        "Scan Source",
        ["Options Radar", "Active Portfolio", "All Watchlists Combined"],
        index=0,
        label_visibility="collapsed"
      )
    with c_p3:
      opt_add_key = "opt_radar_add_in"
      def _commit_opt_radar_add():
        raw_s = st.session_state.get(opt_add_key, "").upper().strip()
        if raw_s:
          added_any = False
          for tk in [x.strip() for x in raw_s.replace(",", " ").split() if x.strip()]:
            if tk not in watchlists["Options Radar"]:
              watchlists["Options Radar"].insert(0, tk)
              added_any = True
          if added_any:
            sync_file_to_github(watchlists, DATA_FILE)
            st.toast(f"Added {raw_s} to Options Radar")
          try:
            st.session_state[opt_add_key] = ""
          except Exception:
            pass
      st.text_input(
        "Add Ticker",
        placeholder="+ Add Ticker to Radar (e.g. NVDA, MU)",
        label_visibility="collapsed",
        key=opt_add_key,
        on_change=_commit_opt_radar_add
      )
    with c_p4:
      run_parallel_btn = st.button("Scan Top 10 Now", type="primary", use_container_width=True)
    with c_p5:
      manage_radar_list = st.checkbox("Edit List", value=False)

    if manage_radar_list:
      render_watchlist_reorder_panel("Options Radar", key_prefix="opt_rad")

    if preset_filter.startswith("6."):
      if run_parallel_btn:
        st.session_state["opt_chain_cache"] = {}
      render_qqq_vxn_hedge_panel()
    else:
      target_scan_syms = (
        radar_syms if scan_universe_choice == "Options Radar"
        else (active_wl_syms if scan_universe_choice == "Active Portfolio" else get_all_monitored_tickers()[:30])
      )

      need_opt_rescan = (
        run_parallel_btn
        or (st.session_state.opt_scan_results is None)
        or (st.session_state.get("opt_scan_source_last", "") != scan_universe_choice)
        or (not st.session_state.get("opt_scan_all_liquid"))
      )
      if need_opt_rescan:
        if run_parallel_btn:
          st.session_state["opt_chain_cache"] = {}
        with st.spinner(f"Scanning {len(target_scan_syms)} tickers across 5 quantitative presets..."):
          scanned_rows, scanned_liquid, scan_meta = run_parallel_options_scanner(
            target_scan_syms, stock_data_map, earnings_map, scenario_days=14, return_meta=True
          )
          st.session_state.opt_scan_results = scanned_rows
          st.session_state.opt_scan_all_liquid = scanned_liquid
          st.session_state.opt_scan_meta = scan_meta
          st.session_state.opt_scan_source_last = scan_universe_choice
          st.session_state.opt_scan_label = f"{scan_universe_choice} ({scan_meta['tickers_loaded']}/{scan_meta['tickers_total']} chains · {scan_meta['liquid_evaluated']} liquid contracts)"

      raw_rows = st.session_state.opt_scan_results or []
      all_liq_rows = st.session_state.get("opt_scan_all_liquid") or []
      used_closest_fallback = False
      filtered_rows = list(raw_rows)
      if preset_filter.startswith("1."):
        filtered_rows = [r for r in raw_rows if "LEAPS Stock Replacement" in r["Presets_List"]]
        filtered_rows.sort(key=lambda x: x["AnnFin_%"])
        if not filtered_rows and all_liq_rows:
          used_closest_fallback = True
          leaps_c = [r for r in all_liq_rows if r["Type"] == "CALL" and r["DTE"] >= 160 and r["Delta"] >= 0.70]
          filtered_rows = sorted(leaps_c, key=lambda x: (abs(x["Delta"] - 0.87), x["AnnFin_%"]))[:12]
      elif preset_filter.startswith("2."):
        filtered_rows = [r for r in raw_rows if "Cheap Vol Directional (IV<RV)" in r["Presets_List"]]
        filtered_rows.sort(key=lambda x: (x["IV/RV"], -x["Opt_RR"]))
        if not filtered_rows and all_liq_rows:
          used_closest_fallback = True
          cv_c = [r for r in all_liq_rows if 10 <= r["DTE"] <= 75 and 0.35 <= abs(r["Delta"]) <= 0.75]
          filtered_rows = sorted(cv_c, key=lambda x: (x["IV/RV"], -x["Opt_RR"]))[:12]
      elif preset_filter.startswith("3."):
        filtered_rows = [r for r in raw_rows if "Unusual Volume / Smart Money" in r["Presets_List"]]
        filtered_rows.sort(key=lambda x: (-x["Vol/OI"], -x["Vol"]))
        if not filtered_rows and all_liq_rows:
          used_closest_fallback = True
          filtered_rows = sorted(all_liq_rows, key=lambda x: (-x["Vol/OI"], -x["Vol"]))[:12]
      elif preset_filter.startswith("4."):
        filtered_rows = [r for r in raw_rows if "Scenario Optimizer" in r["Presets_List"]]
        filtered_rows.sort(key=lambda x: (-x["Opt_RR"], -x["Proj_%"]))
        if not filtered_rows and all_liq_rows:
          used_closest_fallback = True
          filtered_rows = sorted(all_liq_rows, key=lambda x: (-x["Opt_RR"], -x["Proj_%"]))[:12]
      elif preset_filter.startswith("5."):
        filtered_rows = [r for r in raw_rows if "Earnings Guard" in r["Presets_List"]]
        filtered_rows.sort(key=lambda x: (x["DTE"], -x["IV_%"]))
        if not filtered_rows and all_liq_rows:
          eg_any = [r for r in all_liq_rows if str(r.get("Earn_Guard", "")).startswith("EARN")]
          if eg_any:
            used_closest_fallback = True
            filtered_rows = sorted(eg_any, key=lambda x: (x["DTE"], -x["IV_%"]))[:12]
      else:
        pool_src = raw_rows if raw_rows else all_liq_rows
        if not raw_rows and all_liq_rows:
          used_closest_fallback = True
        sorted_all = sorted(pool_src, key=lambda x: -x["Rank_Score"])
        dedup, seen_k = [], set()
        for r in sorted_all:
          k = (r["Ticker"], r["Type"], "LEAPS" if r["DTE"] >= 180 else "SHORT")
          if k not in seen_k:
            seen_k.add(k)
            dedup.append(r)
        filtered_rows = dedup[:10] if run_parallel_btn else dedup[:25]

      st.caption(f"Source: {st.session_state.opt_scan_label} | Showing {len(filtered_rows)} ranked contracts (single-leg Calls & Puts only). Click any row to open its interactive P/L Scenario Curve & Log button.")
      if used_closest_fallback and filtered_rows:
        st.info("No exact strict preset matches on this session — showing the closest ranked liquid candidates for this preset.")

      if filtered_rows:
        disp_cols = [
          "Ticker", "Preset", "Type", "Exp", "DTE", "Strike", "Mid", "Spread_%",
          "Delta", "Theta/d", "IV_%", "RV30_%", "IV/RV", "Ext_%", "AnnFin_%",
          "Vol", "OI", "Vol/OI", "Proj_%", "Opt_RR", "Earn_Guard"
        ]
        df_matrix = pd.DataFrame([{k: r[k] for k in disp_cols} for r in filtered_rows])
        sel_event = st.dataframe(
          df_matrix,
          use_container_width=True,
          hide_index=True,
          on_select="rerun",
          selection_mode="single-row",
          key="opt_matrix_df"
        )
        sel_idx = sel_event.selection.rows[0] if (sel_event and sel_event.selection and sel_event.selection.rows) else 0
        chosen_row = filtered_rows[min(sel_idx, len(filtered_rows) - 1)]

        st.markdown("---")
        sc_c1, sc_c2 = st.columns([2.2, 1.1])
        with sc_c1:
          render_option_scenario_pl_chart(chosen_row)
        with sc_c2:
          spr_ticket_txt = f'{chosen_row["Spread_%"]:.1f}%' if pd.notna(chosen_row["Spread_%"]) else "Off-Hrs"
          st.markdown(
            f'<div class="stock-card">'
            f'<div style="font-size:0.70rem;font-weight:700;color:#c5a059;text-transform:uppercase;letter-spacing:0.06em;">SELECTED CONTRACT TICKET</div>'
            f'<div style="font-size:1.05rem;font-weight:800;color:#0f291e;margin-top:3px;">'
            f'<a href="?inspect={chosen_row["Ticker"]}" target="_self" class="ticker-link">{chosen_row["Ticker"]}</a> '
            f'{chosen_row["Exp"]} ${chosen_row["Strike"]:g} {chosen_row["Type"]}</div>'
            f'<div class="trade-ticket">'
            f'<b>Mid:</b> ${chosen_row["Mid"]:.2f} (Bid ${chosen_row["Bid"]:.2f} / Ask ${chosen_row["Ask"]:.2f} | Spr {spr_ticket_txt})<br>'
            f'<b>1x Cost:</b> ${chosen_row["Cost_1x"]:,.0f} | <b>BE:</b> ${chosen_row["BE"]:,.2f}<br>'
            f'<b>Greeks:</b> Delta {chosen_row["Delta"]:.3f} | Gamma {chosen_row["Gamma"]:.4f}<br>'
            f'<b>Theta:</b> ${chosen_row["Theta/d"]:.3f}/sh (${chosen_row["Theta/d"]*100:.1f}/d) | <b>Vega:</b> ${chosen_row["Vega"]:.2f}<br>'
            f'<b>Vol Edge:</b> IV {chosen_row["IV_%"]:.1f}% vs 30D RV {chosen_row["RV30_%"]:.1f}% (Ratio {chosen_row["IV/RV"]:.2f})<br>'
            f'<b>Scenario ({chosen_row["Hold_Days"]}d):</b> Target ${chosen_row["Target_S"]:.2f} -> Opt ${chosen_row["Proj_Opt"]:.2f} ({chosen_row["Proj_%"]:+.1f}%) | {chosen_row["Opt_RR"]:.2f}R ({chosen_row["vs_Shares"]:.1f}x vs Shares)<br>'
            f'<b>Earnings Guard:</b> {chosen_row["Earn_Guard"]}'
            f'</div></div>',
            unsafe_allow_html=True
          )
          if st.button(f"Log {chosen_row['Ticker']} ${chosen_row['Strike']:g} {chosen_row['Type']} to Active Options", type="primary", use_container_width=True, key="log_sel_matrix_opt"):
            new_opt = {
              "id": f"{chosen_row['Ticker']}_{chosen_row['Type']}_{int(time.time())}",
              "Ticker": chosen_row["Ticker"],
              "Option_Type": chosen_row["Type"],
              "Strategy": chosen_row["Preset"],
              "Expiration": chosen_row["Exp"],
              "Strike": float(chosen_row["Strike"]),
              "Contracts": 1,
              "Buy_Premium": float(chosen_row["Mid"]),
              "Buy_Date": datetime.now().strftime("%Y-%m-%d"),
              "Stock_Entry": float(chosen_row["Stock_Px"]),
              "Stock_Stop": float(chosen_row["Stop_S"]),
              "Stock_Target": float(chosen_row["Target_S"]),
              "Option_Stop": float(chosen_row["Stop_Opt"]),
              "Option_Target": float(chosen_row["Proj_Opt"]),
              "HalfSold": False,
              "Remarks": f"{chosen_row['Preset']} | {chosen_row['Delta']:.2f}D | IV/RV {chosen_row['IV/RV']:.2f}"
            }
            options_positions.append(new_opt)
            sync_file_to_github(options_positions, OPTIONS_POSITIONS_FILE)
            log_options_ledger_entry("BUY OPEN", chosen_row["Ticker"], chosen_row["Type"], chosen_row["Exp"], chosen_row["Strike"], 1, chosen_row["Mid"], chosen_row["Mid"], 0.0, 0.0, chosen_row["Stop_Opt"], chosen_row["Stop_S"], new_opt["Remarks"])
            st.success(f"Logged {chosen_row['Ticker']} {chosen_row['Exp']} ${chosen_row['Strike']:g} {chosen_row['Type']}.")
            st.rerun()
      else:
        s_meta = st.session_state.get("opt_scan_meta") or {}
        if s_meta.get("tickers_loaded", 0) == 0:
          st.warning("Option chains could not be fetched from Yahoo right now (temporary rate limit or off-hours feed gap). Tap Scan Top 10 Now to retry.")
        else:
          st.info("No contracts matched that filter (for Earnings Guard, this means none of the scanned tickers have earnings within these expirations). Switch preset or open Tab 2.")


  with opt_tab2:
    st.markdown("### Stock Scenario Optimizer (Rank Best Strike & Expiry for Your Price Target)")
    all_choices = sorted(list(dict.fromkeys(radar_syms + active_wl_syms))) or ["NVDA"]
    sc1, sc2, sc3, sc4 = st.columns([1.3, 1.3, 1.2, 1.2])
    scen_sym = sc1.selectbox("Ticker", all_choices, key="scen_opt_sym")
    sd_scen = stock_data_map.get(scen_sym)
    def_tgt = round(float(sd_scen["Target_Price"]), 2) if sd_scen else 150.0
    def_px = round(float(sd_scen["Price"]), 2) if sd_scen else 120.0
    scen_tgt_in = sc2.number_input(f"Target Price ($) [Now ${def_px:.2f}]", min_value=0.5, value=def_tgt, step=1.0, key=f"scen_tgt_px_{scen_sym}")
    scen_days_in = sc3.number_input("Target Holding Days", min_value=2, max_value=365, value=14, step=2, key="scen_hold_d")
    scen_dir = sc4.radio("Direction", ["CALL", "PUT"], index=(0 if scen_tgt_in >= def_px else 1), horizontal=True, key=f"scen_dir_rad_{scen_sym}")

    if sd_scen:
      scen_rows = run_parallel_options_scanner(
        [scen_sym], stock_data_map, earnings_map,
        scenario_days=int(scen_days_in),
        custom_target_map={scen_sym: float(scen_tgt_in)},
        unrestricted_scenario=True
      )
      scen_rows = [r for r in scen_rows if r["Type"] == scen_dir]
      scen_rows.sort(key=lambda x: (-x["Proj_%"], -x["Opt_RR"]))
      if scen_rows:
        df_sc = pd.DataFrame([{
          "Exp": r["Exp"], "DTE": r["DTE"], "Strike": r["Strike"], "Mid": r["Mid"],
          "Spread_%": r["Spread_%"], "Delta": r["Delta"], "Theta/d": r["Theta/d"],
          "IV_%": r["IV_%"], "IV/RV": r["IV/RV"], "Proj_Opt": r["Proj_Opt"],
          "Proj_%": r["Proj_%"], "Opt_RR": r["Opt_RR"], "vs_Shares": r["vs_Shares"],
          "Earn_Guard": r["Earn_Guard"]
        } for r in scen_rows[:15]])
        ev_sc = st.dataframe(df_sc, use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="scen_opt_df")
        s_idx = ev_sc.selection.rows[0] if (ev_sc and ev_sc.selection and ev_sc.selection.rows) else 0
        render_option_scenario_pl_chart(scen_rows[min(s_idx, len(scen_rows) - 1)])
      else:
        st.caption(f"No liquid {scen_dir} contracts passed liquidity/return criteria for {scen_sym} at target ${scen_tgt_in:.2f}.")

    st.markdown("---")
    with st.expander("Deep Single-Ticker Option Chain Explorer (Full Greeks & IV/RV)", expanded=False):
      dc1, dc2, dc3, dc4 = st.columns([1.3, 1.1, 1.4, 1.6])
      deep_sym = dc1.selectbox("Select Stock", all_choices, key="deep_opt_sym")
      deep_type = dc2.radio("Type", ["CALL", "PUT"], horizontal=True, key="deep_opt_type")
      deep_dte_mode = dc3.selectbox("Expiration Window", ["LEAPS (240-600 DTE)", "Short-Term (5-45 DTE)", "Medium-Term (46-239 DTE)"], key="deep_opt_dte")
      deep_delta_rng = dc4.slider("Target |Delta| Range", 0.15, 0.98, (0.80, 0.92) if deep_dte_mode.startswith("LEAPS") else (0.35, 0.65), 0.05, key="deep_opt_delta")
      if deep_sym in stock_data_map:
        sd = stock_data_map[deep_sym]
        try:
          all_exps = _fetch_option_expirations_resilient(deep_sym)
          now_d = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
          valid_exps = []
          for e_s in all_exps:
            d_left = (datetime.strptime(e_s, "%Y-%m-%d") - now_d).days
            if deep_dte_mode.startswith("LEAPS") and d_left >= 180:
              valid_exps.append((d_left, e_s))
            elif deep_dte_mode.startswith("Short-Term") and 3 <= d_left <= 55:
              valid_exps.append((d_left, e_s))
            elif deep_dte_mode.startswith("Medium-Term") and 45 <= d_left <= 240:
              valid_exps.append((d_left, e_s))
          if not valid_exps and all_exps:
            valid_exps = [((datetime.strptime(e_s, "%Y-%m-%d") - now_d).days, e_s) for e_s in all_exps[:4]]
          if valid_exps:
            chosen_dte, chosen_exp = st.selectbox("Expiration Date", valid_exps, format_func=lambda x: f"{x[1]} ({x[0]} DTE)", key="deep_exp_sel")
            c_df_d, p_df_d = _fetch_option_chain_resilient(deep_sym, chosen_exp)
            df_s = c_df_d if deep_type == "CALL" else p_df_d
            rows_deep = []
            T_y = max(chosen_dte / 365.0, 1.0 / 365.0)
            for _, rw in df_s.iterrows():
              K_v = float(rw.get("strike", 0.0) or 0.0)
              mi = _extract_contract_metrics(rw, sd["Price"], K_v, T_y, deep_type, rv30=sd.get("RV30", 0.38))
              if deep_delta_rng[0] <= abs(mi["Delta"]) <= deep_delta_rng[1]:
                be_px = K_v + mi["Mid"] if deep_type == "CALL" else K_v - mi["Mid"]
                rows_deep.append({
                  "Exp": chosen_exp, "DTE": chosen_dte, "Type": deep_type, "Strike": K_v,
                  "Mid": mi["Mid"], "Bid": mi["Bid"], "Ask": mi["Ask"], "Spread_%": mi["Spread_Pct"],
                  "Delta": mi["Delta"], "Gamma": mi["Gamma"], "Theta/d": mi["Theta"], "Vega": mi["Vega"],
                  "IV_%": mi["IV_Pct"], "IV/RV": mi["IV_RV"], "Ext_%": mi["Extrinsic_Pct"],
                  "BE": round(be_px, 2), "Vol": mi["Volume"], "OI": mi["OpenInterest"], "Vol/OI": mi["Vol_OI"]
                })
            if rows_deep:
              st.dataframe(pd.DataFrame(rows_deep), use_container_width=True, hide_index=True)
            else:
              st.caption("No strikes matched that Delta filter on this expiration.")
        except Exception as e:
          st.caption(f"Chain note: {str(e)[:80]}")

  with opt_tab3:
    st.markdown("### Active Options Positions & Rule Enforcer")
    tot_opt_cost = 0.0
    tot_opt_val = 0.0
    live_opt_quotes = risk_data["opt_quotes"]
    for op in options_positions:
      q_info = live_opt_quotes.get(op["id"], {"Mid": op.get("Buy_Premium", 1.0)})
      qty = int(op.get("Contracts", 1))
      b_prem = float(op.get("Buy_Premium", 1.0))
      lv_prem = float(q_info.get("Mid", b_prem))
      tot_opt_cost += qty * b_prem * 100.0
      tot_opt_val += qty * lv_prem * 100.0

    opt_unreal_pnl = tot_opt_val - tot_opt_cost
    opt_unreal_pct = (opt_unreal_pnl / tot_opt_cost * 100.0) if tot_opt_cost > 0 else 0.0
    opt_realized_tot = sum(float(x.get("Gain_Loss_USD", 0.0)) for x in options_ledger if x.get("Action") in ("SELL PARTIAL", "CLOSE"))

    om1, om2, om3, om4 = st.columns(4)
    om1.metric("Total Options Cost Basis", f"${tot_opt_cost:,.2f}")
    om2.metric("Current Options Market Value", f"${tot_opt_val:,.2f}")
    om3.metric("Open Options Unrealized P&L", f"${opt_unreal_pnl:+,.2f}", f"{opt_unreal_pct:+.2f}%")
    om4.metric("Closed Options Realized P&L", f"${opt_realized_tot:+,.2f}")

    with st.expander("Log a New Option Trade Manually", expanded=not bool(options_positions)):
      oc1, oc2, oc3, oc4, oc5, oc6 = st.columns([1.1, 1.0, 1.4, 1.2, 1.0, 1.2])
      m_sym = oc1.text_input("Ticker", placeholder="e.g. NVDA", key="m_opt_sym").upper().strip()
      m_type = oc2.selectbox("Type", ["CALL", "PUT"], key="m_opt_type")
      m_strat = oc3.selectbox("Strategy", ["LEAPS Stock Replacement", "Cheap Vol Directional", "Unusual Volume Sweep", "Short-Term Tactical Bet"], key="m_opt_strat")
      m_exp = oc4.text_input("Expiration (YYYY-MM-DD)", value="2027-09-17", key="m_opt_exp").strip()
      m_strk = oc5.number_input("Strike ($)", min_value=0.5, value=150.0, step=2.5, key="m_opt_strk")
      m_qty = oc6.number_input("Contracts", min_value=1, value=1, step=1, key="m_opt_qty")

      oc7, oc8, oc9, oc10, oc11 = st.columns([1.2, 1.2, 1.2, 1.2, 2.2])
      m_bprem = oc7.number_input("Buy Premium ($/sh)", min_value=0.05, value=15.0, step=0.5, key="m_opt_bprem")
      default_opt_stp = round(m_bprem * (0.78 if m_strat.startswith("LEAPS") else 0.65), 2)
      default_opt_tgt = round(m_bprem * (1.40 if m_strat.startswith("LEAPS") else 1.80), 2)
      m_ostp = oc8.number_input("Option Stop ($/sh)", min_value=0.01, value=default_opt_stp, step=0.5, key="m_opt_ostp")
      m_otgt = oc9.number_input("Option Target ($/sh)", min_value=0.05, value=default_opt_tgt, step=0.5, key="m_opt_otgt")
      m_sstp = oc10.number_input("Stock Stop ($)", min_value=0.01, value=100.0, step=1.0, key="m_opt_sstp")
      m_rmk = oc11.text_input("Remarks / Thesis", placeholder="e.g. 0.88 Delta LEAPS on Stage 2 pullback", key="m_opt_rmk")

      if st.button("Save Option Contract to Portfolio", type="primary", key="m_opt_save_btn"):
        if m_sym:
          s_curr = float(stock_data_map.get(m_sym, {}).get("Price", m_strk))
          new_op = {
            "id": f"{m_sym}_{m_type}_{int(time.time())}",
            "Ticker": m_sym,
            "Option_Type": m_type,
            "Strategy": m_strat,
            "Expiration": m_exp,
            "Strike": float(m_strk),
            "Contracts": int(m_qty),
            "Buy_Premium": float(m_bprem),
            "Buy_Date": datetime.now().strftime("%Y-%m-%d"),
            "Stock_Entry": s_curr,
            "Stock_Stop": float(m_sstp),
            "Stock_Target": round(s_curr * (1.15 if m_type == "CALL" else 0.88), 2),
            "Option_Stop": float(m_ostp),
            "Option_Target": float(m_otgt),
            "HalfSold": False,
            "Remarks": m_rmk.strip()
          }
          options_positions.append(new_op)
          sync_file_to_github(options_positions, OPTIONS_POSITIONS_FILE)
          log_options_ledger_entry("BUY OPEN", m_sym, m_type, m_exp, m_strk, m_qty, m_bprem, m_bprem, 0.0, 0.0, m_ostp, m_sstp, m_rmk)
          if m_sym not in watchlists["Options Radar"]:
            watchlists["Options Radar"].append(m_sym)
            sync_file_to_github(watchlists, DATA_FILE)
          st.success(f"Logged {m_qty}x {m_sym} {m_exp} ${m_strk:g} {m_type} @ ${m_bprem:.2f}.")
          st.rerun()

    st.markdown("---")
    if options_positions:
      for idx_o, op in enumerate(options_positions):
        sym = op["Ticker"]
        o_type = op.get("Option_Type", "CALL")
        exp_s = op.get("Expiration", "N/A")
        strk = float(op.get("Strike", 0.0))
        qty = int(op.get("Contracts", 1))
        b_prem = float(op.get("Buy_Premium", 1.0))
        o_stp = float(op.get("Option_Stop", b_prem * 0.70))
        o_tgt = float(op.get("Option_Target", b_prem * 1.50))
        s_stp = float(op.get("Stock_Stop", 0.0))
        s_live = float(stock_data_map.get(sym, {}).get("Price", op.get("Stock_Entry", strk)))
        q_live = live_opt_quotes.get(op["id"], {"Mid": b_prem, "Delta": 0.50, "Theta": -0.05, "DTE": 30, "IV_Pct": 40.0})
        lv_prem = float(q_live.get("Mid", b_prem))
        dte_rem = int(q_live.get("DTE", 30))
        lv_delta = float(q_live.get("Delta", 0.50))
        lv_theta_d = float(q_live.get("Theta", 0.0)) * qty * 100.0
        cost_usd = qty * b_prem * 100.0
        mkt_usd = qty * lv_prem * 100.0
        pnl_usd = mkt_usd - cost_usd
        pnl_pct = ((lv_prem - b_prem) / b_prem) * 100.0 if b_prem > 0 else 0.0
        clr_p = "#15803d" if pnl_usd >= 0 else "#b91c1c"
        rmk_o = op.get("Remarks", "") or op.get("Strategy", "")

        cp1, cp2, cp3 = st.columns([1.7, 4.5, 1.8])
        with cp1:
          st.markdown(
            f"**<a href='?inspect={sym}' target='_self' class='ticker-link'>{sym}</a> "
            f"<span class='badge {'badge-tct-buy' if o_type == 'CALL' else 'badge-tct-sell'}'>{o_type}</span>**<br>"
            f"<span class='num' style='font-size:0.95rem;font-weight:800;color:#0f291e;'>{exp_s} | ${strk:,.2f}</span><br>"
            f"<span class='num' style='font-size:0.74rem;color:#475569;'>DTE {dte_rem}d | Delta {lv_delta:.2f} | Theta ${lv_theta_d:+.1f}/d</span>",
            unsafe_allow_html=True
          )
        with cp2:
          st.markdown(
            f"<div style='display:flex;justify-content:space-between;padding:6px 10px;background:#ffffff;border-radius:6px;border:1px solid #e2dcd0;font-variant-numeric:tabular-nums;'>"
            f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Buy Prem</span><br><b>${b_prem:,.2f}</b> <span style='font-size:0.72rem;'>({qty}x=${cost_usd:,.0f})</span></div>"
            f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Live Mid</span><br><b>${lv_prem:,.2f}</b> <span style='font-size:0.72rem;'>(${mkt_usd:,.0f})</span></div>"
            f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Opt Stop</span><br><b style='color:#dc2626;'>${o_stp:,.2f}</b></div>"
            f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Opt Target</span><br><b style='color:#059669;'>${o_tgt:,.2f}</b></div>"
            f"<div><span style='font-size:0.68rem;color:#64748b;text-transform:uppercase;'>Unrealized P&L</span><br><b style='color:{clr_p};'>${pnl_usd:+,.2f} ({pnl_pct:+.1f}%)</b></div>"
            f"</div>"
            f"<div style='font-size:0.75rem;color:#334155;margin-top:4px;'><b>Stock:</b> ${s_live:,.2f} (Stop ${s_stp:,.2f}) | <b>Thesis:</b> <i>{rmk_o}</i></div>",
            unsafe_allow_html=True
          )
          stock_stop_hit = (o_type == "CALL" and s_stp > 0 and s_live <= s_stp) or (o_type == "PUT" and s_stp > 0 and s_live >= s_stp)
          if lv_prem <= o_stp:
            st.error(f"OPTION STOP HIT: {sym} ${strk:g} {o_type} (${lv_prem:,.2f}) <= Stop (${o_stp:,.2f}).")
          elif stock_stop_hit:
            st.error(f"STOCK STOP HIT: {sym} (${s_live:,.2f}) crossed Stock Stop (${s_stp:,.2f}).")
          elif lv_prem >= o_tgt and not op.get("HalfSold", False):
            st.warning(f"TARGET HIT (${lv_prem:,.2f} >= ${o_tgt:,.2f}). Trim 50% or raise stop in Manage Option.")
          elif "LEAPS" in str(op.get("Strategy", "")) and dte_rem <= 120:
            st.warning(f"LEAPS ROLL ALERT: {dte_rem} DTE remaining. Roll out to 9-12 months.")
          elif dte_rem <= 4:
            st.warning(f"EXPIRATION ALERT: {dte_rem} DTE remaining.")
        with cp3:
          with st.popover("Manage Option", use_container_width=True):
            st.markdown(f"**Manage `{sym} {exp_s} ${strk:g} {o_type}` ({qty}x)**")
            ot1, ot2, ot3 = st.tabs(["Sell/Trim", "Trail Stop", "Close/Delete"])
            with ot1:
              trim_qty = st.number_input("Contracts to Sell", min_value=1, max_value=max(1, qty), value=max(1, qty // 2), key=f"otrim_q_{op['id']}")
              trim_px = st.number_input("Sell Premium ($/sh)", min_value=0.01, value=float(round(lv_prem, 2)), step=0.25, key=f"otrim_px_{op['id']}")
              new_ostp_after = st.number_input("Raise Option Stop ($/sh)", min_value=0.01, value=float(round(b_prem, 2)), step=0.25, key=f"otrim_stp_{op['id']}")
              if st.button("Execute Partial Option Sale", type="primary", use_container_width=True, key=f"otrim_btn_{op['id']}"):
                r_usd = (trim_px - b_prem) * trim_qty * 100.0
                r_pct = ((trim_px - b_prem) / b_prem) * 100.0 if b_prem > 0 else 0.0
                log_options_ledger_entry("SELL PARTIAL", sym, o_type, exp_s, strk, trim_qty, b_prem, trim_px, r_usd, r_pct, new_ostp_after, s_stp, f"Trimmed {trim_qty}x @ ${trim_px:.2f}")
                rem_q = qty - trim_qty
                if rem_q <= 0:
                  options_positions.pop(idx_o)
                else:
                  options_positions[idx_o]["Contracts"] = rem_q
                  options_positions[idx_o]["HalfSold"] = True
                  options_positions[idx_o]["Option_Stop"] = round(float(new_ostp_after), 2)
                sync_file_to_github(options_positions, OPTIONS_POSITIONS_FILE)
                st.rerun()
            with ot2:
              upd_ostp = st.number_input("New Option Stop ($/sh)", min_value=0.01, value=float(round(o_stp, 2)), step=0.25, key=f"otrail_ostp_{op['id']}")
              upd_otgt = st.number_input("New Option Target ($/sh)", min_value=0.05, value=float(round(o_tgt, 2)), step=0.5, key=f"otrail_otgt_{op['id']}")
              upd_sstp = st.number_input("New Stock Stop ($)", min_value=0.01, value=float(round(s_stp, 2)), step=0.5, key=f"otrail_sstp_{op['id']}")
              if st.button("Save Updated Stops & Target", type="primary", use_container_width=True, key=f"otrail_btn_{op['id']}"):
                options_positions[idx_o]["Option_Stop"] = round(float(upd_ostp), 2)
                options_positions[idx_o]["Option_Target"] = round(float(upd_otgt), 2)
                options_positions[idx_o]["Stock_Stop"] = round(float(upd_sstp), 2)
                sync_file_to_github(options_positions, OPTIONS_POSITIONS_FILE)
                st.rerun()
            with ot3:
              close_prem = st.number_input("Full Exit Sell Premium ($/sh)", min_value=0.01, value=float(round(lv_prem, 2)), step=0.25, key=f"oclose_px_{op['id']}")
              close_note = st.text_input("Exit Note", value="Closed option position", key=f"oclose_rmk_{op['id']}")
              if st.button("Close Option Position & Log", type="primary", use_container_width=True, key=f"oclose_btn_{op['id']}"):
                r_usd = (close_prem - b_prem) * qty * 100.0
                r_pct = ((close_prem - b_prem) / b_prem) * 100.0 if b_prem > 0 else 0.0
                log_options_ledger_entry("CLOSE", sym, o_type, exp_s, strk, qty, b_prem, close_prem, r_usd, r_pct, o_stp, s_stp, f"{rmk_o} | {close_note}".strip(" |"))
                options_positions.pop(idx_o)
                sync_file_to_github(options_positions, OPTIONS_POSITIONS_FILE)
                st.rerun()
              if st.button("Delete Without Logging", use_container_width=True, key=f"odel_btn_{op['id']}"):
                options_positions.pop(idx_o)
                sync_file_to_github(options_positions, OPTIONS_POSITIONS_FILE)
                st.rerun()
        st.markdown("<hr style='margin:6px 0;'>", unsafe_allow_html=True)
    else:
      st.info("No open option contracts tracked yet. Select any contract in Tab 1 and click Log, or add manually above.")

    st.markdown("### Complete Options Trade Ledger & Excel Export")
    if options_ledger:
      df_oledger = pd.DataFrame(list(reversed(options_ledger)))
      st.dataframe(df_oledger, use_container_width=True, hide_index=True)
      oc_dl1, oc_dl2 = st.columns(2)
      try:
        obuf = io.BytesIO()
        with pd.ExcelWriter(obuf, engine="openpyxl") as writer:
          df_oledger.to_excel(writer, sheet_name="Options_Ledger", index=False)
        oc_dl1.download_button(
          "Download Options Ledger Excel (.xlsx)",
          data=obuf.getvalue(),
          file_name=f"options_ledger_{datetime.now().strftime('%Y%m%d')}.xlsx",
          mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          type="primary",
          use_container_width=True,
          key="dl_opt_xlsx"
        )
      except Exception:
        pass
      oc_dl2.download_button(
        "Download Options Ledger CSV (.csv)",
        data=df_oledger.to_csv(index=False).encode("utf-8"),
        file_name=f"options_ledger_{datetime.now().strftime('%Y%m%d')}.csv",
        mime="text/csv",
        use_container_width=True,
        key="dl_opt_csv"
      )
    else:
      st.caption("No historical option ledger entries recorded yet.")


# --- YOUTUBE LIVE FEED & CAPTION EXTRACTOR (NO STATIC TRANSCRIPT BLOAT) ---
def _extract_yt_video_id(url_or_id):
  s = str(url_or_id or "").strip()
  m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", s)
  if m:
    return m.group(1)
  if len(s) == 11 and all(c.isalnum() or c in "_-" for c in s):
    return s
  return ""


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_youtube_video_transcript_and_context(video_url, fallback_title=""):
  vid_id = _extract_yt_video_id(video_url)
  blocks = []
  if vid_id:
    try:
      watch_url = f"https://www.youtube.com/watch?v={vid_id}&hl=en"
      req = urllib.request.Request(
        watch_url,
        headers={
          "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
          "Accept-Language": "en-US,en;q=0.9,zh-TW;q=0.8,zh;q=0.7"
        }
      )
      with urllib.request.urlopen(req, timeout=6) as resp:
        html_txt = resp.read().decode("utf-8", errors="ignore")
      m_desc = re.search(r'"shortDescription":"((?:\\.|[^"\\])*)"', html_txt)
      if m_desc:
        raw_desc = bytes(m_desc.group(1), "utf-8").decode("unicode_escape", errors="ignore")
        clean_desc = " ".join(raw_desc.split())[:2500]
        if clean_desc:
          blocks.append(f"=== VIDEO DESCRIPTION ===\n{clean_desc}")
      m_cap = re.search(r'"captionTracks":\[\{"baseUrl":"([^"]+)"', html_txt)
      if m_cap:
        cap_url = m_cap.group(1).replace("\\u0026", "&")
        with urllib.request.urlopen(urllib.request.Request(cap_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=5) as c_resp:
          cap_xml = c_resp.read().decode("utf-8", errors="ignore")
        c_root = ET.fromstring(cap_xml)
        cap_lines = [(el.text or "").strip() for el in c_root.findall(".//text") if el.text]
        if cap_lines:
          blocks.append(f"=== LIVE YOUTUBE CAPTIONS ===\n{' '.join(cap_lines)[:9000]}")
    except Exception:
      pass
  if not blocks:
    blocks.append(
      f"Video Title: {fallback_title} ({video_url})\n"
      "Use live Google Search grounding to retrieve current context and verify the macro/stock thesis implied by this video against live candlestick data."
    )
  return "\n\n".join(blocks)


def _scrape_youtube_channel_videos(handle_or_url, max_vids=6):
  out = []
  try:
    url = handle_or_url if handle_or_url.startswith("http") else f"https://www.youtube.com/{handle_or_url}/videos"
    req = urllib.request.Request(
      url,
      headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept-Language": "zh-HK,zh-TW;q=0.9,en-US;q=0.8,en;q=0.7"
      }
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
      html_s = resp.read().decode("utf-8", errors="ignore")
    m_cid = re.search(r'"externalId":"(UC[A-Za-z0-9_-]{22})"', html_s)
    if m_cid:
      cid = m_cid.group(1)
      rss_u = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
      with urllib.request.urlopen(urllib.request.Request(rss_u, headers={"User-Agent": "Mozilla/5.0"}), timeout=4.5) as r_resp:
        root = ET.fromstring(r_resp.read())
      ns = {"atom": "http://www.w3.org/2005/Atom"}
      for ent in root.findall("atom:entry", ns)[:max_vids]:
        t_el = ent.find("atom:title", ns)
        l_el = ent.find("atom:link", ns)
        p_el = ent.find("atom:published", ns)
        if t_el is not None and t_el.text:
          lnk = l_el.attrib.get("href", "") if l_el is not None else ""
          vid_id = _extract_yt_video_id(lnk)
          out.append({
            "id": vid_id,
            "title": t_el.text.strip(),
            "link": lnk,
            "date": p_el.text[:10] if p_el is not None and p_el.text else "Recent"
          })
  except Exception:
    pass
  return out


@st.cache_data(ttl=900, show_spinner=False)
def fetch_ryan_latest_videos():
  fallback = [
    {"id": "8YeWNhktU1c", "date": "2026-11-14", "title": "Stock Market Warning | My QQQ Hedge + 5 Stocks I'm Looking To Add (Options With Ryan)", "link": "https://www.youtube.com/watch?v=8YeWNhktU1c"},
    {"id": "vdhKw6ywg1Y", "date": "2026-11-12", "title": "AI Stocks Rallying | More Upside Ahead? VXN Study + TQQQ Update (Options With Ryan)", "link": "https://www.youtube.com/watch?v=vdhKw6ywg1Y"}
  ]
  live_vids = _scrape_youtube_channel_videos("@OptionsWithRyan", max_vids=6)
  merged, seen_ids = [], set()
  for v in (live_vids + fallback):
    vid = v.get("id") or _extract_yt_video_id(v.get("link", ""))
    if vid and vid not in seen_ids:
      seen_ids.add(vid)
      v["id"] = vid
      merged.append(v)
  return sorted(merged, key=lambda x: str(x.get("date", "")), reverse=True)[:6]


@st.cache_data(ttl=900, show_spinner=False)
def fetch_sds_latest_videos():
  fallback = [
    {"id": "14NkjY9NbKI", "date": "2026-11-15", "title": "@sds.getrich Latest Macro Commentary", "link": "https://www.youtube.com/watch?v=14NkjY9NbKI"},
    {"id": "u7XIeJEMuuI", "date": "2026-11-08", "title": "@sds.getrich AI Capex & Asian FX Analysis", "link": "https://www.youtube.com/watch?v=u7XIeJEMuuI"}
  ]
  live_videos = []
  try:
    req = urllib.request.Request("https://www.youtube.com/feeds/videos.xml?channel_id=UCWMxmoBhchU3swFAciqagnw", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=4.5) as resp:
      root = ET.fromstring(resp.read())
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for ent in root.findall("atom:entry", ns)[:8]:
      t_el = ent.find("atom:title", ns)
      l_el = ent.find("atom:link", ns)
      p_el = ent.find("atom:published", ns)
      if t_el is not None and t_el.text:
        lnk = l_el.attrib.get("href", "https://www.youtube.com/@sds.getrich") if l_el is not None else "https://www.youtube.com/@sds.getrich"
        live_videos.append({
          "id": _extract_yt_video_id(lnk),
          "title": t_el.text.strip(),
          "link": lnk,
          "date": p_el.text[:10] if p_el is not None and p_el.text else "Recent"
        })
  except Exception:
    pass
  if not live_videos:
    live_videos = _scrape_youtube_channel_videos("@sds.getrich", max_vids=6)
  merged, seen_ids = [], set()
  for v in (live_videos + fallback):
    vid = v.get("id") or _extract_yt_video_id(v.get("link", ""))
    if vid and vid not in seen_ids:
      seen_ids.add(vid)
      v["id"] = vid
      merged.append(v)
  return sorted(merged, key=lambda x: str(x.get("date", "")), reverse=True)[:6]


# --- LIVE 24H MACRO & REGIME ENGINE (11-CARD SINGLE ROW WITH VXN NEXT TO VIX) ---
MACRO_SYMBOLS = {
  "S&P Fut": "ES=F",
  "Dow Fut": "YM=F",
  "Nasdaq Fut": "NQ=F",
  "VIX": "^VIX",
  "VXN": "^VXN",
  "Gold": "GC=F",
  "Silver": "SI=F",
  "DXY": "DX-Y.NYB",
  "USD/JPY": "JPY=X",
  "BTC": "BTC-USD",
  "ETH": "ETH-USD"
}

ASIA_EUROPE_MARKETS = [
  {"region": "Asia", "name": "Hong Kong / China", "index": "^HSI", "index_lbl": "Hang Seng", "etf": "FXI", "alt_etf": "EWH", "fx": "CNY=X", "fx_lbl": "USD/CNY", "put_liq": "High (FXI) / Mod (EWH)"},
  {"region": "Asia", "name": "Japan", "index": "^N225", "index_lbl": "Nikkei 225", "etf": "EWJ", "alt_etf": "", "fx": "JPY=X", "fx_lbl": "USD/JPY", "put_liq": "High"},
  {"region": "Asia", "name": "South Korea", "index": "^KS11", "index_lbl": "KOSPI", "etf": "EWY", "alt_etf": "", "fx": "KRW=X", "fx_lbl": "USD/KRW", "put_liq": "High"},
  {"region": "Asia", "name": "Taiwan", "index": "^TWII", "index_lbl": "TAIEX", "etf": "EWT", "alt_etf": "", "fx": "TWD=X", "fx_lbl": "USD/TWD", "put_liq": "High"},
  {"region": "Asia", "name": "India", "index": "^NSEI", "index_lbl": "Nifty 50", "etf": "INDA", "alt_etf": "", "fx": "INR=X", "fx_lbl": "USD/INR", "put_liq": "High"},
  {"region": "Asia", "name": "Indonesia", "index": "^JKSE", "index_lbl": "IDX Composite", "etf": "EIDO", "alt_etf": "", "fx": "IDR=X", "fx_lbl": "USD/IDR", "put_liq": "Thin — Check Spreads"},
  {"region": "Asia", "name": "Thailand", "index": "^SET.BK", "index_lbl": "SET Index", "etf": "THD", "alt_etf": "", "fx": "THB=X", "fx_lbl": "USD/THB", "put_liq": "Thin — Check Spreads"},
  {"region": "Asia", "name": "Vietnam", "index": "VNM", "index_lbl": "Vietnam ETF", "etf": "VNM", "alt_etf": "", "fx": "VND=X", "fx_lbl": "USD/VND", "put_liq": "Thin — Check Spreads"},
  {"region": "Europe", "name": "Europe (Euro Stoxx / DAX)", "index": "^STOXX50E", "index_lbl": "Euro Stoxx 50", "etf": "FEZ", "alt_etf": "VGK", "fx": "EURUSD=X", "fx_lbl": "EUR/USD", "put_liq": "High (FEZ / VGK)"}
]
LIQUID_INTL_PUT_ETFS = ["EWY", "EWJ", "EWT", "INDA", "FXI", "EWH", "FEZ", "VGK"]


def _fetch_yf_v8_chart_quote(sym):
  """Reads Yahoo Finance's lightweight v8/finance/chart meta directly (exact 24H live price & official prev close, zero tk.info throttling)."""
  hdrs = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json"
  }
  enc_sym = urllib.parse.quote(str(sym).strip())
  for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
    url = f"https://{host}/v8/finance/chart/{enc_sym}?range=1d&interval=1m&includePrePost=true"
    try:
      req = urllib.request.Request(url, headers=hdrs)
      with urllib.request.urlopen(req, timeout=4.5) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
      results = (payload.get("chart") or {}).get("result") or []
      if not results:
        continue
      meta = results[0].get("meta") or {}
      px = meta.get("regularMarketPrice")
      prev_c = meta.get("chartPreviousClose")
      if prev_c is None or float(prev_c) <= 0:
        prev_c = meta.get("previousClose")
      if px is not None and float(px) > 0:
        px_f = float(px)
        pc_f = float(prev_c) if (prev_c is not None and float(prev_c) > 0) else px_f
        chg = px_f - pc_f
        pct = (chg / pc_f * 100.0) if pc_f > 0 else 0.0
        dh = float(meta.get("regularMarketDayHigh") or px_f)
        dl = float(meta.get("regularMarketDayLow") or px_f)
        return {
          "Price": px_f, "Prev_Close": pc_f, "Change": chg, "Change_Pct": pct,
          "Day_High": max(dh, px_f), "Day_Low": min(dl, px_f)
        }
    except Exception:
      continue

  # Lightweight fallback via yfinance fast_info (no quoteSummary/.info call)
  try:
    fi = getattr(yf.Ticker(sym), "fast_info", None)
    if fi is not None:
      px = getattr(fi, "last_price", None)
      pc = getattr(fi, "previous_close", None)
      if px is not None and float(px) > 0:
        px_f = float(px)
        pc_f = float(pc) if (pc is not None and float(pc) > 0) else px_f
        chg = px_f - pc_f
        pct = (chg / pc_f * 100.0) if pc_f > 0 else 0.0
        dh = float(getattr(fi, "day_high", px_f) or px_f)
        dl = float(getattr(fi, "day_low", px_f) or px_f)
        return {
          "Price": px_f, "Prev_Close": pc_f, "Change": chg, "Change_Pct": pct,
          "Day_High": max(dh, px_f), "Day_Low": min(dl, px_f)
        }
  except Exception:
    pass
  return None


@st.cache_data(ttl=45, show_spinner=False)
def fetch_v8_quotes_batch(tickers_tuple, refresh_bucket=0):
  syms = [str(s).strip().upper() for s in tickers_tuple if str(s).strip()]
  if not syms:
    return {}
  res_list = _safe_parallel_map(lambda s: (s, _fetch_yf_v8_chart_quote(s)), syms, max_workers=8)
  return {s: q for s, q in res_list if q is not None}


@st.cache_data(ttl=600, show_spinner=False)
def _fetch_sp500_regime_ema_cached():
  """Fetches 1Y daily stats for S&P 500 (^GSPC) and QQQ to determine Weinstein 4-Stage Cycle."""
  try:
    df_idx = yf.download(["^GSPC", "QQQ"], period="1y", interval="1d", group_by="ticker", progress=False)
    sp = _extract_ticker_df(df_idx, "^GSPC", 2).dropna(subset=["Close"])
    qqq = _extract_ticker_df(df_idx, "QQQ", 2).dropna(subset=["Close"])
    if len(sp) >= 50:
      sp_c = float(sp["Close"].iloc[-1])
      sp_ema20 = float(sp["Close"].ewm(span=20, adjust=False).mean().iloc[-1])
      sp_ema50 = float(sp["Close"].ewm(span=50, adjust=False).mean().iloc[-1])
      sp_sma150_s = sp["Close"].rolling(150, min_periods=20).mean()
      sp_sma150 = float(sp_sma150_s.iloc[-1])
      sp_sma150_20d = float(sp_sma150_s.iloc[-20]) if len(sp_sma150_s) >= 20 else sp_sma150
      sp_ema200 = float(sp["Close"].ewm(span=200, adjust=False).mean().iloc[-1])
      q_c = float(qqq["Close"].iloc[-1]) if not qqq.empty else 0.0
      q_ema50 = float(qqq["Close"].ewm(span=50, adjust=False).mean().iloc[-1]) if len(qqq) >= 20 else 0.0
      q_sma150 = float(qqq["Close"].rolling(150, min_periods=20).mean().iloc[-1]) if len(qqq) >= 20 else 0.0
      q_ema200 = float(qqq["Close"].ewm(span=200, adjust=False).mean().iloc[-1]) if len(qqq) >= 20 else 0.0
      return {
        "sp_c": sp_c, "sp_ema20": sp_ema20, "sp_ema50": sp_ema50,
        "sp_sma150": sp_sma150, "sp_sma150_rising": (sp_sma150 >= sp_sma150_20d * 0.999),
        "sp_ema200": sp_ema200,
        "q_c": q_c, "q_ema50": q_ema50, "q_sma150": q_sma150, "q_ema200": q_ema200
      }
  except Exception:
    pass
  return None


def classify_weinstein_and_contrarian_regime(sp_stats, vix_c, vxn_c):
  """Separates Weinstein Market Cycle Stage (Stage 1-4) from Buffett/Ryan Contrarian Fear/Greed Sentiment."""
  stage_label = "STAGE 2 BULL UPTREND"
  stage_detail = "S&P 500 > 50/150-MA"
  stage_num = 2
  if sp_stats:
    sp_c = sp_stats["sp_c"]
    sp_ema20 = sp_stats["sp_ema20"]
    sp_ema50 = sp_stats["sp_ema50"]
    sp_sma150 = sp_stats["sp_sma150"]
    sp_rising = sp_stats["sp_sma150_rising"]
    q_c = sp_stats.get("q_c", 0.0)
    q_ema50 = sp_stats.get("q_ema50", 0.0)
    q_ema200 = sp_stats.get("q_ema200", 0.0)
    qqq_weak = (q_c > 0 and q_ema50 > 0 and q_c < q_ema50 and (q_ema200 <= 0 or q_c < q_ema200))

    if sp_c > sp_sma150 and sp_c > sp_ema50 and sp_rising and not qqq_weak:
      stage_num = 2
      if sp_c > sp_ema20:
        stage_label = "STAGE 2 BULL (MID/STRONG)"
        stage_detail = "S&P & QQQ > 50/150-MA"
      else:
        stage_label = "STAGE 2 BULL (PULLBACK)"
        stage_detail = "S&P > 50/150-MA, Digesting"
    elif (sp_c < sp_sma150 and sp_c < sp_ema50) or (sp_c < sp_ema50 and qqq_weak):
      stage_num = 4
      stage_label = "STAGE 4 CORRECTION / DOWNTREND"
      stage_detail = "Below 50-MA & 150/200-MA"
    elif sp_c < sp_ema50 or qqq_weak:
      stage_num = 3
      stage_label = "STAGE 3–4 TOPPING / CORRECTION"
      stage_detail = "QQQ/S&P Below 50-MA"
    elif not sp_rising and abs(sp_c - sp_sma150) / max(sp_sma150, 1.0) <= 0.03:
      stage_num = 1
      stage_label = "STAGE 1 BASING"
      stage_detail = "Coiling Near Flat 150-MA"
    else:
      stage_num = 3
      stage_label = "STAGE 3 DISTRIBUTION / CHOP"
      stage_detail = "Wide Swings Near 50-MA"

  # Contrarian Sentiment Overlay (Buffett / Ryan VIX & VXN)
  if vix_c >= 32.0 or vxn_c >= 35.0:
    sent_label = f"EXTREME PANIC (VIX {vix_c:.1f} · VXN {vxn_c:.1f})"
    action_hint = "Contrarian Peak Opportunity — Harvest remaining puts & scale selectively into leaders/LEAPS; do NOT buy overpriced puts."
    bg, border, color = "#ecfdf5", "#10b981", "#065f46"
  elif vix_c >= 25.0 or vxn_c >= 25.0:
    sent_label = f"HIGH FEAR — CONTRARIAN BUY WATCH (VIX {vix_c:.1f} · VXN {vxn_c:.1f})"
    action_hint = "Scale selectively into quality leaders holding support & harvest hedges (2x–5x); do NOT buy expensive puts here (wait for VXN < 22)."
    bg, border, color = "#fef3c7", "#f59e0b", "#78350f"
  elif vix_c < 16.0 or vxn_c < 22.0:
    sent_label = f"GREED / COMPLACENCY (VIX {vix_c:.1f} · VXN {vxn_c:.1f})"
    action_hint = "Insurance is CHEAP — Trim extended winners & BUY 60–90 DTE QQQ Put Insurance (Options Preset 6)."
    bg, border, color = "#eff6ff", "#60a5fa", "#1e3a8a"
  else:
    sent_label = f"NEUTRAL / UNEASY (VIX {vix_c:.1f} · VXN {vxn_c:.1f})"
    action_hint = "Standard 8-Playbook execution; use QQQ Bear Put Spreads or PSQ if adding downside insurance."
    bg, border, color = "#dcfce7", "#86efac", "#14532d"

  return {
    "label": f"CYCLE: {stage_label} ({stage_detail})  |  SENTIMENT: {sent_label} — {action_hint}",
    "stage_label": stage_label,
    "stage_num": stage_num,
    "sent_label": sent_label,
    "action_hint": action_hint,
    "vix": vix_c,
    "vxn": vxn_c,
    "bg": bg, "border": border, "color": color
  }


@st.cache_data(ttl=45, show_spinner=False)
def fetch_macro_and_regime(refresh_bucket=0):
  ticks = list(MACRO_SYMBOLS.values())
  q_map = fetch_v8_quotes_batch(tuple(ticks), refresh_bucket=refresh_bucket)
  out = {}
  for name, sym in MACRO_SYMBOLS.items():
    q = q_map.get(sym.upper())
    if q is not None:
      out[name] = (q["Price"], q["Change"], q["Change_Pct"])

  vix_c = out.get("VIX", (18.0, 0.0, 0.0))[0]
  vxn_c = out.get("VXN", (24.0, 0.0, 0.0))[0]
  sp_stats = _fetch_sp500_regime_ema_cached()
  regime = classify_weinstein_and_contrarian_regime(sp_stats, vix_c, vxn_c)
  return out, regime


def classify_intl_put_signal(etf_rec):
  """Evaluates a country ETF's chart for Put Entry timing (prevents chasing oversold bounces)."""
  if not etf_rec:
    return "DATA PENDING", "badge-rs-lag", "Check chart manually"
  px = float(etf_rec["Price"])
  ema20 = float(etf_rec["EMA20_Val"])
  ema50 = float(etf_rec["EMA50_Val"])
  sma150 = float(etf_rec["SMA150_Val"])
  rsi2 = float(etf_rec.get("RSI2", 50.0))
  rsi14 = float(etf_rec.get("RSI", 50.0))
  if px < ema50 and px < sma150:
    if rsi2 <= 15.0 or rsi14 <= 28.0:
      return "OVERSOLD — WAIT FOR BOUNCE", "badge-tct-watch", f"Stage 4 but stretched (RSI2={rsi2:.0f}). Wait for relief bounce toward 20-EMA (${ema20:.2f}) before buying puts."
    if abs(px - ema20) / max(ema20, 0.01) <= 0.03:
      return "PUT TRIGGER: 20-EMA REJECT", "badge-tct-sell", f"Stage 4 downtrend rejecting 20-EMA (${ema20:.2f}). Clean 1–3M put entry; invalidate above ${ema20*1.02:.2f}."
    return "STAGE 4 DOWNTREND (PUT WATCH)", "badge-tct-sell", f"Below 50-EMA (${ema50:.2f}) & 150-SMA (${sma150:.2f}). Prefer puts on weak rallies toward ${ema20:.2f}."
  if px < ema50:
    if rsi2 <= 15.0:
      return "OVERSOLD — DO NOT CHASE PUTS", "badge-tct-watch", f"Below 50-EMA (${ema50:.2f}) but short-term oversold (RSI2={rsi2:.0f}). Wait for bounce."
    return "PUT WATCH: BELOW 50-EMA", "badge-caution", f"Lost 50-EMA (${ema50:.2f}). Watch for break under 150-SMA (${sma150:.2f}) to confirm Stage 4 puts."
  return "RESILIENT / ABOVE 50-MA", "badge-trend", f"Holding above 50-EMA (${ema50:.2f}) — avoid buying puts here."


def evaluate_live_alerts(macro_data, regime_info, stock_records=None, earnings_map=None, intl_etf_records=None):
  """Evaluates live Macro, Volatility, Commodities, Earnings, Portfolio & Asia/Europe Put alerts + Trade Ideas."""
  alerts = []
  trade_ideas = []
  stock_records = stock_records or {}
  earnings_map = earnings_map or {}
  intl_etf_records = intl_etf_records or {}

  vix = float(macro_data.get("VIX", (0.0, 0.0, 0.0))[0])
  vxn = float(macro_data.get("VXN", (0.0, 0.0, 0.0))[0])
  gold = float(macro_data.get("Gold", (0.0, 0.0, 0.0))[0])
  silver = float(macro_data.get("Silver", (0.0, 0.0, 0.0))[0])
  dxy = float(macro_data.get("DXY", (0.0, 0.0, 0.0))[0])

  # 1. Volatility & VXN Put Insurance Alerts
  if vxn > 0:
    if vxn < 22.0:
      alerts.append({
        "level": "OPP", "tag": "VXN PUT BUY ZONE",
        "title": f"VXN at {vxn:.2f} (< 22 Calm) — Buy Cheap QQQ Put Insurance",
        "detail": "Volatility is cheap. Open Options -> Preset 6 (Portfolio Hedge) to deploy 2%–3% into 60–90 DTE OTM QQQ Long Puts."
      })
      trade_ideas.append({
        "Asset": "QQQ", "Setup": "Hedge Long Put (VXN < 22)", "Price": "Check Preset 6",
        "Trigger": "60–90 DTE ~8% OTM Put", "Stop / Max Risk": "2%–3% Account Debit",
        "Target": "2x–5x on VXN Spike", "Rationale": f"VXN {vxn:.1f} in Calm Buy Zone"
      })
    elif vxn < 25.0:
      alerts.append({
        "level": "WATCH", "tag": "VXN UNEASY (22–25)",
        "title": f"VXN at {vxn:.2f} (Uneasy Zone) — Use Bear Put Spreads or PSQ",
        "detail": "Outright puts are pricier. If adding protection, use 60–90 DTE QQQ Bear Put Spreads or PSQ (-1x ETF) in Options Preset 6."
      })
    elif vxn >= 35.0:
      alerts.append({
        "level": "CRIT", "tag": "VXN EXTREME PANIC",
        "title": f"VXN at {vxn:.2f} (> 35 Crisis) — Harvest Hedges & Hunt Contrarian Buys",
        "detail": "Peak panic pricing. Do NOT buy overpriced puts. Monetize remaining hedges and scale into top Stage 2 / support leaders."
      })
    elif vxn >= 30.0:
      alerts.append({
        "level": "OPP", "tag": "VXN FEAR > 30",
        "title": f"VXN at {vxn:.2f} (Stressed Fear) — Contrarian Buy Watch & Partial Hedge Harvest",
        "detail": "High fear favors scaling selectively into leaders holding support and taking 2x–5x profits on existing puts. Avoid buying new puts."
      })

  if vix >= 25.0:
    alerts.append({
      "level": "OPP", "tag": "VIX >= 25 FEAR",
      "title": f"VIX at {vix:.2f} (>= 25) — Buffett / Ryan Contrarian Accumulation Window",
      "detail": "Elevated market fear. Look for quality leaders holding rising support or Stage 2 Higher Lows rather than panic selling."
    })

  # 2. Gold, Silver & Dot-Com -> Gold Breakout Watch Alerts
  if gold > 0:
    if 3420.0 <= gold <= 3560.0:
      alerts.append({
        "level": "OPP", "tag": "GOLD FLOOR SUPPORT",
        "title": f"Gold at ${gold:,.1f} — Testing Major $3,450–$3,500 Support Floor",
        "detail": "Potential contrarian buy zone if daily closes hold above $3,450. Watch GLD / GC=F for bounce toward $3,690–$3,850."
      })
      trade_ideas.append({
        "Asset": "GLD / GC=F", "Setup": "Support Bounce Buy", "Price": f"${gold:,.1f}",
        "Trigger": "Hold > $3,500", "Stop / Max Risk": "Close < $3,440",
        "Target": "$3,690 / $3,850", "Rationale": "Major $3,450–$3,500 support shelf"
      })
    elif gold >= 3690.0:
      alerts.append({
        "level": "OPP", "tag": "GOLD BREAKOUT",
        "title": f"Gold at ${gold:,.1f} — Breaking Overhead Resistance ($3,690+)",
        "detail": "Dot-Com -> Gold Breakout pillar firing. Check DXY (<103.5) and FedWatch for multi-quarter breakout confirmation toward $3,850–$4,000."
      })
      trade_ideas.append({
        "Asset": "GLD / GC=F", "Setup": "Gold Breakout Long", "Price": f"${gold:,.1f}",
        "Trigger": "Above $3,690", "Stop / Max Risk": "$3,560",
        "Target": "$3,850 / $4,000", "Rationale": "Overhead resistance breakout"
      })

  if silver > 0:
    if 38.5 <= silver <= 41.8:
      alerts.append({
        "level": "WATCH", "tag": "SILVER $40 WATCH",
        "title": f"Silver at ${silver:,.2f} — Testing Major $40.00 Support Shelf",
        "detail": "Wait for a sharp reversal wick off $40 or reclaim of $43–$45 before entering SLV; a clean break below $40 warns of further downside."
      })
    elif silver >= 45.0:
      alerts.append({
        "level": "OPP", "tag": "SILVER RECLAIM $45",
        "title": f"Silver at ${silver:,.2f} — Reclaimed Former $45 Support",
        "detail": "Bullish structural reclaim in SLV / SI=F."
      })

  if 0 < dxy <= 103.50:
    alerts.append({
      "level": "OPP", "tag": "DXY BREAKDOWN",
      "title": f"US Dollar Index (DXY) at {dxy:.2f} (<= 103.50) — Tailwind for Gold & Commodities",
      "detail": "Weakening USD relieves pressure on Gold, Silver, Copper, and emerging markets (Dot-Com -> Gold Pillar #2)."
    })

  # 3. Open Position Rule Alerts
  for p in positions:
    sym = p["Ticker"]
    if sym not in stock_records:
      continue
    d = stock_records[sym]
    px = float(d["Price"])
    if px <= float(p["StopLoss"]):
      alerts.append({
        "level": "CRIT", "tag": "STOP-LOSS HIT",
        "title": f"STOP HIT on {sym}: ${px:,.2f} <= Stop ${p['StopLoss']:,.2f}",
        "detail": "Open Active Positions immediately to execute stop rule and protect capital."
      })
    elif px >= float(p["Target15"]) and not p.get("HalfSold", False):
      alerts.append({
        "level": "OPP", "tag": "+15% TRIM TARGET",
        "title": f"+15% Target Hit on {sym} (${px:,.2f}) — Trim 50% & Raise Stop",
        "detail": f"Lock in gains on {max(1, int(p['Shares']) // 2)} shares and move stop to breakeven (${p['BuyPrice']:,.2f})."
      })

  # 4. Imminent Earnings (< 7 days) Alerts
  imminent_e = sorted([(d_l, s, dt_s, sess) for s, (d_l, dt_s, sess) in earnings_map.items() if 0 <= d_l <= 7], key=lambda x: (x[0], x[1]))
  if imminent_e:
    e_str = ", ".join([f"{s} ({dt_s} {sess})" for _, s, dt_s, sess in imminent_e[:8]])
    alerts.append({
      "level": "CRIT", "tag": f"EARNINGS <7D ({len(imminent_e)})",
      "title": f"Imminent Earnings Risk: {e_str}",
      "detail": "Avoid oversized directional entries or unhedged short-term options ahead of binary earnings prints."
    })

  # 5. Asia & Europe Put Triggers
  for etf_s in LIQUID_INTL_PUT_ETFS:
    if etf_s not in intl_etf_records:
      continue
    rec_i = intl_etf_records[etf_s]
    sig_lbl, _, sig_note = classify_intl_put_signal(rec_i)
    if sig_lbl == "PUT TRIGGER: 20-EMA REJECT":
      alerts.append({
        "level": "OPP", "tag": f"INTL PUT: {etf_s}",
        "title": f"{etf_s} (${rec_i['Price']:,.2f}) — Stage 4 20-EMA Rejection (Put Trigger)",
        "detail": sig_note
      })
      trade_ideas.append({
        "Asset": etf_s, "Setup": "Asia/Europe Tactical Put", "Price": f"${rec_i['Price']:,.2f}",
        "Trigger": f"Below 20-EMA (${rec_i['EMA20_Val']:,.2f})",
        "Stop / Max Risk": f"Close > ${rec_i['EMA20_Val']*1.02:,.2f}",
        "Target": f"${rec_i['Price']*0.91:,.2f} (-9%)",
        "Rationale": "Stage 4 downtrend rejecting 20-EMA"
      })

  # 6. Top Watchlist Immediate BUY Triggers
  buy_cands = sorted([r for r in stock_records.values() if r.get("TCT_Priority") == 0], key=lambda x: -x.get("Score", 0))
  for r in buy_cands[:5]:
    sym_b = r["Ticker"]
    e_warn = ""
    if sym_b in earnings_map and earnings_map[sym_b][0] <= 7:
      e_warn = f" [EARN {earnings_map[sym_b][0]}d]"
    trade_ideas.append({
      "Asset": f"{sym_b}{e_warn}",
      "Setup": r["TCT_Short_Sig"],
      "Price": f"${r['Price']:,.2f}",
      "Trigger": f"${r['BOS_Level']:,.2f}",
      "Stop / Max Risk": f"${r['Stop_Price']:,.2f} ({r['Stop_Pct']:.1f}%)",
      "Target": f"${r['Target_Price']:,.2f} (+{r['Target_Pct']:.1f}%)",
      "Rationale": f"{r['TCT_Model']} ({r.get('Potential_RR', r['R_Multiple']):.1f}R | Fund {r.get('Fund_Score', 70)})"
    })
  if buy_cands:
    top_names = ", ".join([f"{r['Ticker']} ({r['TCT_Short_Sig']})" for r in buy_cands[:5]])
    alerts.append({
      "level": "OPP", "tag": f"BUY SIGNALS ({len(buy_cands)})",
      "title": f"Immediate Buy Triggers Active: {top_names}",
      "detail": "Check the Trade Suggestions table below and verify earnings dates before sizing."
    })

  return alerts, trade_ideas


def render_macro_bar_html(macro_data, regime_info, compact=False):
  if macro_data:
    cards = []
    for name, (price, chg, pct) in macro_data.items():
      if name == "BTC":
        p_str = f"{price:,.0f}"
        c_str = f"{chg:+,.0f}"
      elif abs(price) >= 1000:
        p_str = f"{price:,.1f}"
        c_str = f"{chg:+,.1f}"
      else:
        p_str = f"{price:,.2f}"
        c_str = f"{chg:+,.2f}"
      cls = "tick-pos" if chg >= 0 else "tick-neg"
      cards.append(
        f'<div class="macro-card"><div class="macro-title">{name}</div>'
        f'<div class="macro-price">{p_str}</div>'
        f'<div class="{cls}">{c_str} ({pct:+.2f}%)</div></div>'
      )
    st.markdown(f'<div class="macro-container">{"".join(cards)}</div>', unsafe_allow_html=True)
  if regime_info and not compact:
    st.markdown(
      f'<div style="background:{regime_info["bg"]}; border:1px solid {regime_info["border"]}; '
      f'color:{regime_info["color"]}; padding:6px 12px; border-radius:6px; '
      f'font-size:0.78rem; font-weight:700; margin-bottom:10px;">{regime_info["label"]}</div>',
      unsafe_allow_html=True
    )


def _compute_ext_quote_from_5m(df_5m, fallback_ref=None):
  """Computes live Pre-Market, After-Hours, 23H Overnight, or active RTH quote from 5m prepost=True bars."""
  if df_5m is None or df_5m.empty:
    return None
  sub = df_5m.dropna(subset=["Close"]).copy()
  if sub.empty:
    return None
  idx_ts = pd.to_datetime(sub.index)
  if idx_ts.tz is None:
    idx_et = idx_ts.tz_localize("UTC").tz_convert("America/New_York")
  else:
    idx_et = idx_ts.tz_convert("America/New_York")
  sub["_date"] = idx_et.date
  sub["_mins"] = idx_et.hour * 60 + idx_et.minute
  is_rth = (sub["_mins"] >= 570) & (sub["_mins"] < 960)
  last_row = sub.iloc[-1]
  last_px = float(last_row["Close"])
  last_date = last_row["_date"]
  last_mins = int(last_row["_mins"])

  if last_mins >= 960:
    sess_tag = "POST" if last_mins < 1200 else "23H"
    rth_ref = sub[is_rth & (sub["_date"] <= last_date)]
    ref_close = float(rth_ref["Close"].iloc[-1]) if not rth_ref.empty else (fallback_ref or float(sub["Close"].iloc[0]))
    sess_slice = sub[(sub["_date"] == last_date) & (sub["_mins"] >= 960)]
  elif last_mins < 570:
    sess_tag = "PRE" if last_mins >= 240 else "23H"
    rth_prev = sub[is_rth & (sub["_date"] < last_date)]
    ref_close = float(rth_prev["Close"].iloc[-1]) if not rth_prev.empty else (fallback_ref or float(sub["Close"].iloc[0]))
    sess_slice = sub[(sub["_date"] == last_date) & (sub["_mins"] < 570)]
  else:
    sess_tag = "RTH"
    rth_prev = sub[is_rth & (sub["_date"] < last_date)]
    ref_close = float(rth_prev["Close"].iloc[-1]) if not rth_prev.empty else (fallback_ref or float(sub["Close"].iloc[0]))
    sess_slice = sub[(sub["_date"] == last_date) & is_rth]

  if sess_slice.empty:
    sess_slice = sub.tail(1)
  ext_high = float(sess_slice["High"].max()) if "High" in sess_slice.columns else last_px
  ext_low = float(sess_slice["Low"].min()) if "Low" in sess_slice.columns else last_px
  ext_chg = last_px - ref_close
  ext_pct = (ext_chg / ref_close * 100.0) if ref_close > 0 else 0.0
  return {
    "Price": last_px,
    "Ref_Close": ref_close,
    "Change": ext_chg,
    "Change_Pct": ext_pct,
    "Day_High": max(ext_high, last_px),
    "Day_Low": min(ext_low, last_px),
    "Session": sess_tag
  }


@st.cache_data(ttl=45, show_spinner=False)
def fetch_extended_hours_quotes_batch(tickers_tuple, refresh_bucket=0):
  """Single batched yf.download(prepost=True) for Pre/Post/23H quotes — zero tk.info rate-limit risk."""
  syms = [str(s).strip().upper() for s in tickers_tuple if str(s).strip()]
  if not syms:
    return {}
  out = {}
  try:
    df_5m = yf.download(syms[:60], period="5d", interval="5m", prepost=True, group_by="ticker", progress=False)
    for sym in syms[:60]:
      try:
        sub_5 = _extract_ticker_df(df_5m, sym, len(syms[:60]))
        if sub_5 is None or sub_5.empty:
          try:
            sub_5 = yf.Ticker(sym).history(period="5d", interval="5m", prepost=True)
          except Exception:
            sub_5 = pd.DataFrame()
        ext_q = _compute_ext_quote_from_5m(sub_5)
        if ext_q is not None:
          out[sym] = ext_q
      except Exception:
        continue
  except Exception:
    pass
  return out


# --- GEMINI AI CO-PILOT WITH NATIVE GOOGLE SEARCH GROUNDING (google-genai SDK + REST FALLBACK) ---
def get_gemini_api_key():
  try:
    if "GEMINI_API_KEY" in st.secrets:
      return str(st.secrets["GEMINI_API_KEY"]).strip()
  except Exception:
    pass
  return os.environ.get("GEMINI_API_KEY", "").strip() or str(settings.get("gemini_api_key", "")).strip()


def fetch_gmail_newsletters_imap(max_chars=4500):
  gmail_user = ""
  gmail_pass = ""
  try:
    if "GMAIL_USER" in st.secrets:
      gmail_user = str(st.secrets["GMAIL_USER"]).strip()
    if "GMAIL_APP_PASSWORD" in st.secrets:
      gmail_pass = str(st.secrets["GMAIL_APP_PASSWORD"]).strip()
  except Exception:
    pass
  if not gmail_user:
    gmail_user = str(settings.get("gmail_user", "ling.angels@gmail.com")).strip()
  if not gmail_pass:
    gmail_pass = str(settings.get("gmail_app_password", "")).strip()
  if not gmail_user or not gmail_pass:
    return None, "Gmail App Password not set (using live Google Search & RSS fallback)."

  out_blocks = []
  try:
    mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
    mail.login(gmail_user, gmail_pass)
    mail.select("inbox")
    for label, sender_q in [
      ("STOCKTWITS DAILY RIP", 'FROM "thedailyrip.stocktwits.com"'),
      ("ARK TRADING DESK", 'FROM "arkfunds.com"')
    ]:
      typ, data = mail.search(None, f'({sender_q})')
      if typ != "OK" or not data or not data[0]:
        typ, data = mail.search(None, f'(TEXT "{label.split()[0]}")')
      if typ == "OK" and data and data[0]:
        msg_ids = data[0].split()
        latest_id = msg_ids[-1]
        typ_f, msg_data = mail.fetch(latest_id, "(RFC822)")
        if typ_f == "OK" and msg_data and msg_data[0]:
          raw_email = msg_data[0][1]
          msg_obj = email.message_from_bytes(raw_email)
          subj_raw = msg_obj.get("Subject", "")
          subj_parts = decode_header(subj_raw)
          subj_str = "".join([
            (p.decode(enc or "utf-8", errors="ignore") if isinstance(p, bytes) else str(p))
            for p, enc in subj_parts
          ])
          body_txt = ""
          if msg_obj.is_multipart():
            for part in msg_obj.walk():
              if part.get_content_type() == "text/plain":
                payload_b = part.get_payload(decode=True)
                if payload_b:
                  body_txt += payload_b.decode("utf-8", errors="ignore")
          else:
            payload_b = msg_obj.get_payload(decode=True)
            if payload_b:
              body_txt = payload_b.decode("utf-8", errors="ignore")
          clean_body = " ".join(body_txt.split())[:max_chars]
          out_blocks.append(f"[{label} — Subject: {subj_str}]\n{clean_body}")
    mail.logout()
    if out_blocks:
      return "\n\n".join(out_blocks), f"Loaded {len(out_blocks)} newsletter(s) from {gmail_user}"
    return None, f"Connected to {gmail_user}, no recent Stocktwits/ARK emails found."
  except Exception as e:
    return None, f"IMAP note: {str(e)[:80]}"


def send_strategist_email_report(subject_str, markdown_body):
  gmail_user = ""
  gmail_pass = ""
  try:
    if "GMAIL_USER" in st.secrets:
      gmail_user = str(st.secrets["GMAIL_USER"]).strip()
    if "GMAIL_APP_PASSWORD" in st.secrets:
      gmail_pass = str(st.secrets["GMAIL_APP_PASSWORD"]).strip()
  except Exception:
    pass
  if not gmail_user:
    gmail_user = str(settings.get("gmail_user", "ling.angels@gmail.com")).strip()
  if not gmail_pass:
    gmail_pass = str(settings.get("gmail_app_password", "")).strip()
  recipient = str(settings.get("report_email_to", gmail_user or "ling.angels@gmail.com")).strip()
  if not gmail_user or not gmail_pass:
    return False, "Add GMAIL_APP_PASSWORD in Settings or Streamlit Secrets to enable direct Gmail SMTP delivery."
  try:
    msg = EmailMessage()
    msg["Subject"] = subject_str
    msg["From"] = gmail_user
    msg["To"] = recipient
    msg.set_content(markdown_body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=12) as server:
      server.login(gmail_user, gmail_pass)
      server.send_message(msg)
    return True, f"Emailed report to {recipient}"
  except Exception as e:
    return False, f"SMTP error: {str(e)[:80]}"


@st.cache_data(ttl=600, show_spinner=False)
def fetch_global_cross_sector_news(max_items=24, max_age_hours=72):
  queries = [
    ("oil prices inflation currency depreciation Asia Europe emerging markets economy when:3d", "GLOBAL MACRO"),
    ("Federal Reserve Treasury yields sovereign debt geopolitics war supply chain when:3d", "GEOPOLITICS/RATES"),
    ("defense energy industrials financials healthcare biotech stocks earnings catalyst when:3d", "CROSS-SECTOR"),
    ("ARK Invest Cathie Wood Stocktwits market rotation institutional flows when:3d", "FLOWS/SENTIMENT")
  ]
  pool, seen_links, seen_titles = [], set(), set()
  results = _safe_parallel_map(lambda qt: _fetch_rss_raw(qt[0], 10, qt[1], max_age_hours), queries, max_workers=2)
  for batch in results:
    for item in batch:
      norm_t = item["title"][:45].lower()
      if item["link"] not in seen_links and norm_t not in seen_titles:
        seen_links.add(item["link"]); seen_titles.add(norm_t); pool.append(item)
  return sorted(pool, key=lambda x: x["timestamp"], reverse=True)[:max_items]


SCHEDULE_PROMPT_0615 = (
  "Every day (Monday to Sunday) at 06:15 AM HKT, generate my Daily Chief Strategist Report in English using "
  "Independent Second-Order Anticipation and Chart Confirmation. Do not merely repeat headlines—anticipate lagged "
  "chain reactions before they are priced in. Treat any external commentary (including @sds.getrich) as just one "
  "optional perspective to critically evaluate or challenge, never as gospel. Structure the report into 4 sections:\n"
  "1. LAGGED MACRO, GEOPOLITICAL & CURRENCY CHAIN REACTIONS (GLOBAL SCOPE): Analyze the second- and third-order impact "
  "of current geopolitical conflicts, energy/oil price trajectories, sticky inflation, sovereign debt strain, and "
  "currency depreciation across Asia, Europe, the Middle East, and the US.\n"
  "2. CROSS-SECTOR ANTICIPATION (ALL 11 SECTORS, BEYOND JUST TECH/AI): Trace where capital, pricing power, and orders "
  "are rotating across Energy, Defense, Industrials, Utilities/Power, Financials, Healthcare/Biotech, Materials/Metals, "
  "Consumer, and Tech/AI.\n"
  "3. STRICT CHART & TECHNICAL CONFIRMATION (SEPARATING ANTICIPATION FROM VALUE TRAPS): Cross-check every thesis "
  "against daily candlestick structure (Price vs. 20-EMA, 50-EMA, 150-SMA, RSI, and Volume).\n"
  "4. ACTIONABLE PORTFOLIO & WATCHLIST GAME PLAN: Provide exact Buy Trigger, Stop-Loss, Profit Target, and Potential R/R."
)

SCHEDULE_PROMPT_0915 = (
  "Every day (Monday to Sunday) at 09:15 AM HKT, search my Gmail inbox for the latest emails from "
  "newsletter@thedailyrip.stocktwits.com (including weekend editions) and tradingdesk@arkfunds.com, and generate my "
  "Morning Newsletter & Institutional Flows Audit in English:\n"
  "1. STOCKTWITS 'THE DAILY RIP' CRITIQUE & SECOND-ORDER ANTICIPATION.\n"
  "2. ARK TRADING DESK AUDIT VS. CHART STRUCTURE (Price vs. 20-EMA, 50-EMA, 150-SMA, RVOL, valuation).\n"
  "3. TOP 3 HIGH-CONVICTION ACTION ITEMS with exact Buy Trigger, Stop-Loss, Profit Target, and Potential R/R."
)


@st.cache_data(ttl=1800, show_spinner=False)
def _discover_available_gemini_models(api_key):
  """Queries Gemini API /v1beta/models to find active generateContent text models for this key."""
  if not api_key:
    return []
  excluded_tokens = (
    "vision", "tts", "live", "image", "transcribe", "embedding",
    "robotics", "omni", "decision", "nano-banana", "lyria", "veo", "aqa", "learnlm"
  )
  found = []
  try:
    list_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={urllib.parse.quote(api_key)}"
    req = urllib.request.Request(list_url, headers={"User-Agent": "Quality-Momentum-Cockpit"})
    with urllib.request.urlopen(req, timeout=8) as resp:
      models_data = json.loads(resp.read().decode("utf-8")).get("models", [])
    for m_info in models_data:
      m_name = str(m_info.get("name", "")).replace("models/", "").strip()
      methods = m_info.get("supportedGenerationMethods", [])
      ml = m_name.lower()
      if "generateContent" in methods and "gemini" in ml and not any(tok in ml for tok in excluded_tokens):
        found.append(m_name)
  except Exception:
    pass

  def _rank_model(m_str):
    ml = m_str.lower()
    if ml == "gemini-3.8-flash": return 1
    if ml == "gemini-4-hydrogen": return 2
    if ml == "gemini-4-neon": return 3
    if ml == "gemini-4-carbon": return 4
    if ml == "gemini-3.6-flash": return 5
    if ml == "gemini-3.1-pro-preview": return 6
    if ml == "gemini-3.5-flash-lite": return 7
    if ml == "gemini-3-flash-preview": return 8
    if ml == "gemini-3.1-flash-lite": return 9
    if ml.startswith("gemini-4"): return 10
    if ml.startswith("gemini-3."): return 15
    if ml == "gemini-2.5-pro": return 25
    if ml == "gemini-2.5-flash": return 26
    if "lite" in ml: return 40
    return 50

  return sorted(list(dict.fromkeys(found)), key=_rank_model)


def _format_http_err(exc):
  if isinstance(exc, urllib.error.HTTPError):
    body = ""
    try:
      raw_b = exc.read().decode("utf-8", errors="ignore")
      parsed = json.loads(raw_b)
      body = parsed.get("error", {}).get("message", raw_b[:140])
    except Exception:
      body = str(exc.reason)
    return f"HTTP {exc.code}: {str(body)[:140]}"
  return str(exc)[:140]


def query_gemini_copilot(user_prompt, chat_history, portfolio_context, model_pref="auto", thinking_level="MEDIUM", enable_search=True, system_override=None):
  api_key = get_gemini_api_key()
  if not api_key:
    return "Please enter your **Gemini API Key** in Settings or the AI Co-Pilot tab (or set `GEMINI_API_KEY` in Streamlit Secrets) to enable live chat."

  today_str = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M HKT")
  sys_text = system_override or (
    f"You are an institutional-grade Chief Investment Strategist & Quantitative Trading Co-Pilot (Current date/time: {today_str}). "
    "Use Google Search grounding whenever real-time news, earnings prints, Fed commentary, analyst revisions, or current macro events are relevant—never rely on stale pre-cutoff memory. "
    "Prioritize second-order anticipation and strict daily candlestick confirmation (20-EMA, 50-EMA, 150-SMA, RVOL, 8 Playbooks). "
    "For options suggestions, only recommend directional long Calls/Puts (0.85-0.90 Delta LEAPS Calls or tactical 14-45 DTE single-leg Calls/Puts)—never suggest put-selling or wheel strategies. "
    "Keep formatting crisp, data-dense, and free of decorative emojis. Always include exact price levels, stop-loss, target, and R/R.\n\n"
    f"LIVE DASHBOARD & TECHNICAL CONTEXT:\n{portfolio_context}"
  )

  discovered = _discover_available_gemini_models(api_key)
  verified_active_defaults = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-3-flash-preview",
    "gemini-3.1-pro-preview",
    "gemini-2.5-flash",
    "gemini-2.5-pro"
  ]

  if model_pref and model_pref != "auto":
    # Try user's exact selection first, then discovered models available to their key, then active defaults
    candidate_models = list(dict.fromkeys([model_pref] + discovered + verified_active_defaults))
  else:
    candidate_models = list(dict.fromkeys(discovered + verified_active_defaults))

  # Cap attempts to top 6 distinct candidates so UI stays snappy
  candidate_models = candidate_models[:6]
  lvl_upper = str(thinking_level or "MEDIUM").upper()
  if lvl_upper not in ("LOW", "MEDIUM", "HIGH"):
    lvl_upper = "MEDIUM"
  budget_map = {"HIGH": 4096, "MEDIUM": 1536, "LOW": 256}
  t_budget = budget_map.get(lvl_upper, 1536)

  errors_log = []

  # --- PRIMARY PATH: OFFICIAL google-genai SDK WITH NATIVE GOOGLE SEARCH GROUNDING ---
  if HAS_GOOGLE_GENAI:
    try:
      client = genai.Client(api_key=api_key)
      sdk_contents = []
      for msg in chat_history[-10:]:
        role = "user" if msg["role"] == "user" else "model"
        sdk_contents.append(genai_types.Content(role=role, parts=[genai_types.Part.from_text(text=msg["content"])]))
      sdk_contents.append(genai_types.Content(role="user", parts=[genai_types.Part.from_text(text=user_prompt)]))

      search_tools = [genai_types.Tool(google_search=genai_types.GoogleSearch())] if enable_search else None

      for model_name in candidate_models:
        ml = model_name.lower()
        cfg_variants = []
        if any(k in ml for k in ("gemini-4", "gemini-3")):
          try:
            cfg_variants.append((True, genai_types.GenerateContentConfig(
              system_instruction=sys_text,
              temperature=0.35,
              max_output_tokens=8192,
              tools=search_tools,
              thinking_config=genai_types.ThinkingConfig(thinking_level=lvl_upper)
            )))
          except Exception:
            pass
        elif "2.5" in ml:
          try:
            cfg_variants.append((True, genai_types.GenerateContentConfig(
              system_instruction=sys_text,
              temperature=0.35,
              max_output_tokens=8192,
              tools=search_tools,
              thinking_config=genai_types.ThinkingConfig(thinking_budget=t_budget)
            )))
          except Exception:
            pass
        cfg_variants.append((True, genai_types.GenerateContentConfig(
          system_instruction=sys_text,
          temperature=0.35,
          max_output_tokens=8192,
          tools=search_tools
        )))

        for used_search, cfg in cfg_variants:
          try:
            resp = client.models.generate_content(
              model=model_name,
              contents=sdk_contents,
              config=cfg
            )
            final_text = (resp.text or "").strip()
            if not final_text and resp.candidates:
              parts = resp.candidates[0].content.parts or []
              final_text = "\n".join([getattr(p, "text", "") for p in parts if getattr(p, "text", "") and not getattr(p, "thought", False)]).strip()
            if not final_text:
              continue
            sources_md = ""
            try:
              gm = resp.candidates[0].grounding_metadata
              if gm and getattr(gm, "grounding_chunks", None):
                links, seen_u = [], set()
                for ch in gm.grounding_chunks:
                  web = getattr(ch, "web", None)
                  if web and getattr(web, "uri", None) and web.uri not in seen_u:
                    seen_u.add(web.uri)
                    title = getattr(web, "title", None) or web.uri
                    links.append(f"[{title}]({web.uri})")
                if links:
                  sources_md = "\n\n**Web Sources:** " + " | ".join(links[:6])
            except Exception:
              pass
            g_tag = "Google Search: ON" if (enable_search and used_search) else "Google Search: OFF"
            return f"{final_text}{sources_md}\n\n---\n*Engine: `{model_name}` (google-genai SDK) | {g_tag} | Thinking: {lvl_upper}*"
          except Exception as e:
            errors_log.append(f"SDK/{model_name}: {str(e)[:110]}")
            if "404" in str(e) or "NOT_FOUND" in str(e).upper():
              break
            continue
    except Exception as e:
      errors_log.append(f"SDK init: {str(e)[:110]}")

  # --- FALLBACK PATH: DIRECT REST API WITH NATIVE GOOGLE SEARCH GROUNDING ---
  rest_contents = []
  for msg in chat_history[-10:]:
    role = "user" if msg["role"] == "user" else "model"
    rest_contents.append({"role": role, "parts": [{"text": msg["content"]}]})
  rest_contents.append({"role": "user", "parts": [{"text": user_prompt}]})

  for model_name in candidate_models:
    ml = model_name.lower()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model_name)}:generateContent?key={urllib.parse.quote(api_key)}"
    gen_variants = []
    if any(k in ml for k in ("gemini-4", "gemini-3")):
      gen_variants.append((True, {"temperature": 0.35, "maxOutputTokens": 8192, "thinkingConfig": {"thinkingLevel": lvl_upper}}))
    elif "2.5" in ml:
      gen_variants.append((True, {"temperature": 0.35, "maxOutputTokens": 8192, "thinkingConfig": {"thinkingBudget": t_budget}}))
    gen_variants.append((True, {"temperature": 0.35, "maxOutputTokens": 8192}))
    if enable_search:
      gen_variants.append((False, {"temperature": 0.35, "maxOutputTokens": 8192}))

    for use_search_flag, g_cfg in gen_variants:
      payload = {
        "systemInstruction": {"parts": [{"text": sys_text}]},
        "contents": rest_contents,
        "generationConfig": g_cfg
      }
      if enable_search and use_search_flag:
        payload["tools"] = [{"google_search": {}}]
      try:
        req = urllib.request.Request(
          url,
          data=json.dumps(payload).encode("utf-8"),
          headers={"Content-Type": "application/json"},
          method="POST"
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
          res_json = json.loads(resp.read().decode("utf-8"))
          cand = res_json["candidates"][0]
          parts = cand.get("content", {}).get("parts", [])
          ans_chunks = [p.get("text", "") for p in parts if not p.get("thought", False) and p.get("text")]
          final_text = "\n".join(ans_chunks).strip() if ans_chunks else (parts[-1].get("text", "") if parts else "")
          if not final_text:
            continue
          sources_md = ""
          gm = cand.get("groundingMetadata", {})
          chunks = gm.get("groundingChunks", [])
          if chunks:
            links, seen_u = [], set()
            for ch in chunks:
              w = ch.get("web", {})
              u = w.get("uri")
              if u and u not in seen_u:
                seen_u.add(u)
                links.append(f"[{w.get('title', u)}]({u})")
            if links:
              sources_md = "\n\n**Web Sources:** " + " | ".join(links[:6])
          g_tag = "Google Search: ON" if (enable_search and use_search_flag) else "Google Search: OFF (fallback)"
          return f"{final_text}{sources_md}\n\n---\n*Engine: `{model_name}` (REST Grounded) | {g_tag} | Thinking: {lvl_upper}*"
      except Exception as e:
        err_msg = _format_http_err(e)
        errors_log.append(f"REST/{model_name}: {err_msg}")
        if "HTTP 404" in err_msg or "NOT_FOUND" in err_msg.upper():
          break
        continue

  disc_note = f"Discovered models for your key: `{', '.join(discovered[:8])}`" if discovered else "Model discovery returned 0 models (verify your GEMINI_API_KEY in Google AI Studio)."
  err_summary = " | ".join(errors_log[:4]) if errors_log else "Unknown error"
  return f"Gemini API Error — {err_summary}\n\n{disc_note}"


def build_second_order_strategist_prompt(report_mode="0615_MAIN", custom_newsletters_text=""):
  all_tks = get_all_monitored_tickers()
  global_cross_sector_bench = [
    "EWJ", "EWY", "FXI", "VGK", "EEM", "USO", "GLD", "SLV", "TLT", "UUP",
    "XLE", "XLI", "ITA", "XLF", "XLV", "XLU", "URA", "CCJ", "GE", "RTX",
    "LLY", "JPM", "COST", "NVDA", "AMD", "MU", "INTC", "AVGO", "TSM", "VRT", "COHR", "LITE", "PLTR"
  ]
  combined_tks = list(dict.fromkeys(all_tks + global_cross_sector_bench))[:50]
  snap = fetch_batch_market_data(combined_tks, account_size=settings["account_size"])
  t_lines = []
  for sym_k in combined_tks:
    if sym_k not in snap:
      continue
    r = snap[sym_k]
    t_lines.append(
      f"{sym_k}: Close=${r['Price']:.2f} ({r['Change_Pct']:+.2f}%), Playbook={r['TCT_Model']}, Action={r['TCT_Action']}, "
      f"Trigger=${r['BOS_Level']:.2f}, Target=${r['Target_Price']:.2f}, Stop=${r['Stop_Price']:.2f}, "
      f"Pot_RR={r.get('Potential_RR', r['R_Multiple']):.2f}R, EMA20=${r['EMA20_Val']:.2f}, EMA50=${r['EMA50_Val']:.2f}, "
      f"SMA150=${r['SMA150_Val']:.2f}, RSI14={r['RSI']:.1f}, RVOL={r['Paced_RVOL']:.2f}x, FundScore={r.get('Fund_Score', 70)}"
    )
  pos_lines = [
    f"{p['Ticker']}: {p['Shares']} shs @ ${p['BuyPrice']:.2f}, Stop ${p['StopLoss']:.2f}, +15% Target ${p['Target15']:.2f}, Thesis: {p.get('Remarks', '')}"
    for p in positions
  ]
  vids = fetch_sds_latest_videos()
  vid_lines = [f"- [{v['date']}] {v['title']} ({v['link']})" for v in vids[:5]]
  wl_news = fetch_watchlist_news_pool(all_tks[:18], max_items=14, max_age_hours=72)
  macro_sec_news = fetch_global_cross_sector_news(max_items=16, max_age_hours=72)
  mcf_news = fetch_metals_crypto_fx_news(max_items=8, max_age_hours=72)
  news_lines = [f"- [{a.get('ticker', 'MACRO')} | {a['age']}] {a['title']} ({a['publisher']})" for a in (macro_sec_news[:12] + wl_news[:10] + mcf_news[:6])]

  imap_text, imap_status = fetch_gmail_newsletters_imap()
  nl_block = custom_newsletters_text.strip() or imap_text or "No direct IMAP newsletter body loaded; use Google Search grounding to retrieve the latest Stocktwits Daily Rip and ARK Trading Desk activity."

  if report_mode == "0915_SUPPLEMENT":
    task_instructions = (
      "Write the 09:15 AM HKT Morning Newsletter & Institutional Flows Audit (Stocktwits + ARK Cross-Check) in crisp, zero-emoji English.\n"
      "1. Stocktwits 'The Daily Rip' Critique & Second-Order Anticipation.\n"
      "2. ARK Trading Desk Audit vs. Daily Candlestick Structure (20-EMA, 50-EMA, 150-SMA, RVOL, Fundamental Score).\n"
      "3. Top 3 High-Conviction Action Items with exact Trigger, Stop-Loss, Target, and Potential R/R."
    )
  else:
    task_instructions = (
      "Write the 06:15 AM HKT Chief Strategist Global Anticipation & Cross-Sector Report in crisp, zero-emoji English.\n"
      "Use Google Search grounding for real-time macro/geopolitical verification.\n"
      "1. Lagged Macro, Geopolitical & Currency Chain Reactions (US, Europe, Asia, Middle East).\n"
      "2. Cross-Sector Second-Order Winners & Losers (All 11 Sectors).\n"
      "3. Strict Chart & Technical Confirmation (20-EMA, 50-EMA, 150-SMA, RSI, RVOL, Fundamental Score).\n"
      "4. Actionable Portfolio & Watchlist Game Plan (Top 5 Setups with Trigger, Stop-Loss, Target, Share Size, R/R)."
    )

  return (
    f"{task_instructions}\n\n"
    f"=== OPEN POSITIONS ===\n" + ("\n".join(pos_lines) if pos_lines else "None open.") + "\n\n"
    f"=== RECENT HEADLINES ===\n" + "\n".join(news_lines) + "\n\n"
    f"=== @sds.getrich RECENT VIDEOS ===\n" + "\n".join(vid_lines) + "\n\n"
    f"=== NEWSLETTERS ({imap_status}) ===\n{nl_block}\n\n"
    f"=== LIVE TECHNICAL & FUNDAMENTAL DATA ===\n" + "\n".join(t_lines)
  )


def build_video_anticipation_prompt(channel_tag, video_obj):
  v_url = video_obj.get("link", "")
  v_title = video_obj.get("title", "")
  v_date = video_obj.get("date", "")
  vid_transcript_ctx = fetch_youtube_video_transcript_and_context(v_url, fallback_title=v_title)

  all_tks = get_all_monitored_tickers()
  extra_tks = ["NVDA", "TSLA", "GOOGL", "MSFT", "AAPL", "AMD", "MU", "AVGO", "VRT", "COHR", "LITE", "CRDO", "PLTR", "APP", "ABBV", "AXP", "COST", "WMT", "GLD", "SLV", "TLT"]
  combined_tks = list(dict.fromkeys(all_tks + extra_tks))[:45]
  snap = fetch_batch_market_data(combined_tks, account_size=settings["account_size"])
  t_lines = [
    f"{k}: Close=${r['Price']:.2f} ({r['Change_Pct']:+.2f}%), {r['TCT_Action']}, Trigger=${r['BOS_Level']:.2f}, Target=${r['Target_Price']:.2f}, Stop=${r['Stop_Price']:.2f}, EMA20=${r['EMA20_Val']:.2f}, EMA50=${r['EMA50_Val']:.2f}, SMA150=${r['SMA150_Val']:.2f}, Fund={r.get('Fund_Score', 70)}"
    for k, r in snap.items()
  ]

  if "ryan" in channel_tag.lower():
    instructions = (
      f"Audit @OptionsWithRyan video ({v_date} — {v_title}) in crisp, zero-emoji English.\n"
      "Reject all put-selling/wheel trades; convert valid Stage 2 stock ideas into 0.85-0.90 Delta LEAPS Calls (>9M DTE) or tactical 14-45 DTE directional Calls/Puts.\n"
      "1. Summary of Macro Stance & Tickers Mentioned.\n"
      "2. Stock-by-Stock Candlestick & Fundamental Audit.\n"
      "3. Directional Options Execution Plan (LEAPS vs Tactical Calls/Puts).\n"
      "4. Exact Trade Tickets (Trigger, Stop-Loss, Target, R/R)."
    )
  else:
    instructions = (
      f"Synthesize and critically audit @sds.getrich video ({v_date} — {v_title}) in crisp, zero-emoji English.\n"
      "Use live Google Search grounding to fact-check claims and trace second-order sector winners/losers.\n"
      "1. Core Thesis Summary.\n"
      "2. Independent Critique (Where We Agree vs Disagree).\n"
      "3. Second-Order Sector Rotation & Beneficiaries.\n"
      "4. Chart-Confirmed Stock & Directional Options Game Plan."
    )

  return f"{instructions}\n\n{vid_transcript_ctx}\n\n=== LIVE TECHNICAL DATA ===\n" + "\n".join(t_lines)


def render_ai_copilot_tab():
  st.markdown("<h1>AI Macro & Chief Strategist Cockpit</h1>", unsafe_allow_html=True)
  if not st.session_state.get("strategist_report"):
    saved_rep = load_json(REPORT_CACHE_FILE, {})
    if isinstance(saved_rep, dict) and saved_rep.get("body"):
      st.session_state["strategist_report"] = saved_rep.get("body", "")
      st.session_state["strategist_report_title"] = saved_rep.get("title", "Daily Chief Strategist Report")

  ai_m_lbl, model_choice, ai_t_lbl, thinking_choice, enable_web_search = get_active_ai_config()
  st.caption(
    f"Active AI Engine: **{ai_m_lbl} (`{model_choice}`) | {ai_t_lbl} | Google Search: {'ON' if enable_web_search else 'OFF'}** "
    f"— Configure Model & Thinking Mode globally in Settings."
  )

  btn_r1, btn_r2, btn_r3, btn_r4 = st.columns(4)
  run_main_btn = btn_r1.button("1. Run 06:15 AM Global Anticipation", type="primary", use_container_width=True)
  run_supp_btn = btn_r2.button("2. Run 09:15 AM Stocktwits & ARK Audit", type="primary", use_container_width=True)
  run_sds_latest_btn = btn_r3.button("3. Anticipate Latest @sds.getrich Video", type="primary", use_container_width=True)
  run_ryan_latest_btn = btn_r4.button("4. Audit @OptionsWithRyan Latest Picks", type="primary", use_container_width=True)

  monitored_tks = get_all_monitored_tickers()[:35]
  live_snap = fetch_batch_market_data(monitored_tks, account_size=settings["account_size"])
  macro_now, regime_now = fetch_macro_and_regime(refresh_bucket=int(time.time() // 60))
  risk_now = compute_unified_portfolio_risk(live_snap)

  macro_lines = [f"{k}: {v[0]:,.2f} ({v[2]:+.2f}%)" for k, v in macro_now.items()]
  pos_summary = [
    f"{p['Ticker']}: {p['Shares']} shs @ ${p['BuyPrice']:.2f}, Stop ${p['StopLoss']:.2f}, +15% Target ${p['Target15']:.2f}, Remarks: {p.get('Remarks', '')}"
    for p in positions
  ]
  opt_pos_summary = [
    f"{op['Ticker']} {op['Expiration']} ${op['Strike']:g} {op['Option_Type']} ({op.get('Contracts', 1)}x @ ${op.get('Buy_Premium', 0):.2f}, OptStop ${op.get('Option_Stop', 0):.2f}, StockStop ${op.get('Stock_Stop', 0):.2f})"
    for op in options_positions
  ]
  tech_lines = [
    f"{k}: ${r['Price']:.2f} ({r['Change_Pct']:+.2f}%), {r['TCT_Action']}, Trigger=${r['BOS_Level']:.2f}, Target=${r['Target_Price']:.2f}, Stop=${r['Stop_Price']:.2f}, SMA150=${r['SMA150_Val']:.2f}, EMA20=${r['EMA20_Val']:.2f}, RSI={r['RSI']:.1f}, RV30={r.get('RV30_Pct', 38):.1f}%, Fund={r.get('Fund_Score', 70)}"
    for k, r in list(live_snap.items())[:30]
  ]
  port_ctx = (
    f"LIVE MACRO STRIP: {' | '.join(macro_lines)}\nREGIME: {regime_now['label']}\n\n"
    f"UNIFIED PORTFOLIO RISK: Combined Net Delta=${risk_now['net_delta_usd']:+,.0f} (Stocks=${risk_now['stock_delta_usd']:,.0f}, Options=${risk_now['opt_delta_usd']:+,.0f}) | Daily Options Theta=${risk_now['opt_theta_daily_usd']:+,.2f}/day | Net Vega=${risk_now['opt_vega_usd']:+,.1f}\n\n"
    "OPEN STOCK POSITIONS:\n" + ("\n".join(pos_summary) if pos_summary else "None open.") +
    "\n\nOPEN OPTIONS POSITIONS:\n" + ("\n".join(opt_pos_summary) if opt_pos_summary else "None open.") +
    "\n\nWATCHLIST LIVE TECHNICALS:\n" + ("\n".join(tech_lines) if tech_lines else "No watchlist data loaded.")
  )

  def _execute_and_open_full_width(prompt_text, report_heading):
    with st.spinner(f"Running Google-Grounded Analysis: {report_heading}..."):
      generated_rep = query_gemini_copilot(
        prompt_text, [], port_ctx,
        model_pref=model_choice, thinking_level=thinking_choice, enable_search=enable_web_search
      )
      st.session_state["strategist_report"] = generated_rep
      st.session_state["strategist_report_title"] = report_heading
      save_json(REPORT_CACHE_FILE, {"title": report_heading, "body": generated_rep})
      st.session_state.chat_messages.append({"role": "assistant", "content": f"**{report_heading}**\n\n{generated_rep}"})
      if settings.get("auto_email_report", False):
        ok_auto, msg_auto = send_strategist_email_report(report_heading, generated_rep)
        if ok_auto:
          st.toast(f"Auto-emailed report: {msg_auto}")
      st.rerun()

  if run_main_btn:
    _execute_and_open_full_width(
      build_second_order_strategist_prompt(report_mode="0615_MAIN"),
      f"06:15 AM Global Anticipation & Cross-Sector Report ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
    )
  if run_supp_btn:
    _execute_and_open_full_width(
      build_second_order_strategist_prompt(report_mode="0915_SUPPLEMENT"),
      f"09:15 AM Stocktwits & ARK Institutional Audit ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
    )
  if run_sds_latest_btn:
    latest_sds = fetch_sds_latest_videos()[0]
    _execute_and_open_full_width(
      build_video_anticipation_prompt("sds", latest_sds),
      f"@sds.getrich Forward Anticipation ({latest_sds['date']}): {latest_sds['title'][:55]}"
    )
  if run_ryan_latest_btn:
    latest_ryan = fetch_ryan_latest_videos()[0]
    _execute_and_open_full_width(
      build_video_anticipation_prompt("ryan", latest_ryan),
      f"@OptionsWithRyan Stock & Options Audit ({latest_ryan['date']}): {latest_ryan['title'][:55]}"
    )

  if st.session_state.get("strategist_report"):
    rep_title = st.session_state.get("strategist_report_title", "Daily Chief Strategist Report")
    rep_body = st.session_state["strategist_report"]
    st.markdown(
      f'<div style="background:#ffffff;border:2px solid #0f291e;border-radius:10px;padding:18px 24px;margin:10px 0 16px 0;">'
      f'<div style="display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #e2dcd0;padding-bottom:8px;margin-bottom:12px;">'
      f'<span style="font-family:Newsreader,serif;font-size:1.3rem;font-weight:700;color:#0f291e;">{rep_title}</span>'
      f'<span class="badge badge-tct-buy">FULL-WIDTH READER</span></div>',
      unsafe_allow_html=True
    )
    st.markdown(rep_body)
    st.markdown('</div>', unsafe_allow_html=True)

    rb1, rb2, rb3, rb4 = st.columns(4)
    if rb1.button("Email Report to Gmail", type="primary", use_container_width=True, key="fw_email_btn"):
      ok_e, msg_e = send_strategist_email_report(rep_title, rep_body)
      st.success(msg_e) if ok_e else st.warning(msg_e)
    if rb2.button("Push Report to ntfy / Telegram", use_container_width=True, key="fw_push_btn"):
      ok_p, msg_p = send_ntfy_alert(rep_body[:3800], rep_title)
      st.success(f"Pushed: {msg_p}") if ok_p else st.error(msg_p)
    rb3.download_button(
      "Download Report (.md)",
      data=f"# {rep_title}\n\n{rep_body}".encode("utf-8"),
      file_name=f"chief_strategist_report_{datetime.now().strftime('%Y%m%d_%H%M')}.md",
      mime="text/markdown",
      use_container_width=True,
      key="fw_dl_md"
    )
    if rb4.button("Close Full-Width Report", use_container_width=True, key="fw_close_btn"):
      st.session_state["strategist_report"] = ""
      save_json(REPORT_CACHE_FILE, {})
      st.rerun()

  with st.expander("Copy-Ready Gemini Scheduled Action Prompts (06:15 AM & 09:15 AM HKT) + Gmail Auto-Delivery Setup", expanded=False):
    st.markdown("**Schedule 1 — 06:15 AM HKT Daily Global Anticipation Prompt:**")
    st.code(SCHEDULE_PROMPT_0615, language="text")
    st.markdown("**Schedule 2 — 09:15 AM HKT Daily Stocktwits & ARK Newsletter Audit Prompt:**")
    st.code(SCHEDULE_PROMPT_0915, language="text")
    st.markdown("---")
    em_c1, em_c2, em_c3 = st.columns([1.4, 1.4, 1.2])
    g_usr = em_c1.text_input("Gmail Address", value=str(settings.get("gmail_user", "ling.angels@gmail.com")), key="cfg_g_usr")
    g_app_pw = em_c2.text_input("Gmail 16-Char App Password", value=str(settings.get("gmail_app_password", "")), type="password", placeholder="xxxx xxxx xxxx xxxx", key="cfg_g_pw")
    auto_em_chk = em_c3.checkbox("Auto-Email When Generated", value=bool(settings.get("auto_email_report", False)), key="cfg_auto_em")
    if st.button("Save Gmail Delivery Settings", key="save_gmail_cfg"):
      settings["gmail_user"] = g_usr.strip()
      settings["gmail_app_password"] = g_app_pw.strip()
      settings["report_email_to"] = g_usr.strip()
      settings["auto_email_report"] = bool(auto_em_chk)
      sync_file_to_github(settings, SETTINGS_FILE)
      st.success("Saved Gmail delivery settings.")

  st.markdown("---")
  col_macro, col_chat = st.columns([1.1, 1.4])
  with col_macro:
    st.subheader("Video Feed & Quick Audits")
    feed_tab_sds, feed_tab_ryan = st.tabs(["@sds.getrich (Macro)", "@OptionsWithRyan (Picks)"])
    with feed_tab_sds:
      if st.button("Refresh @sds.getrich Feed", use_container_width=True, key="ref_sds_btn"):
        fetch_sds_latest_videos.clear(); fetch_youtube_video_transcript_and_context.clear(); st.rerun()
      vids = fetch_sds_latest_videos()
      sel_sds_v = st.selectbox("Select @sds.getrich Video", vids, index=0, format_func=lambda v: f"[{v['date']}] {v['title']}", key="sel_sds_video_box")
      if sel_sds_v:
        if st.button(f"Analyze Video ({sel_sds_v['date']})", type="primary", use_container_width=True, key="btn_an_sds_sel"):
          _execute_and_open_full_width(
            build_video_anticipation_prompt("sds", sel_sds_v),
            f"@sds.getrich Forward Anticipation ({sel_sds_v['date']}): {sel_sds_v['title'][:55]}"
          )
        st.markdown(f"[Open video on YouTube]({sel_sds_v['link']})")

    with feed_tab_ryan:
      if st.button("Refresh @OptionsWithRyan Feed", use_container_width=True, key="ref_ryan_btn"):
        fetch_ryan_latest_videos.clear(); fetch_youtube_video_transcript_and_context.clear(); st.rerun()
      ryan_vids = fetch_ryan_latest_videos()
      sel_ryan_v = st.selectbox("Select @OptionsWithRyan Video", ryan_vids, index=0, format_func=lambda v: f"[{v['date']}] {v['title']}", key="sel_ryan_video_box")
      if sel_ryan_v:
        if st.button(f"Audit Ryan Video ({sel_ryan_v['date']})", type="primary", use_container_width=True, key="btn_an_ryan_sel"):
          _execute_and_open_full_width(
            build_video_anticipation_prompt("ryan", sel_ryan_v),
            f"@OptionsWithRyan Stock & Options Audit ({sel_ryan_v['date']}): {sel_ryan_v['title'][:55]}"
          )
        st.markdown(f"[Open video on YouTube]({sel_ryan_v['link']})")

    st.markdown("**Quick Portfolio Audits:**")
    qp1, qp2 = st.columns(2)
    if qp1.button("Audit Open Stock & Options Risk", use_container_width=True):
      _execute_and_open_full_width(
        "Audit my current open stock and option positions, combined Net Delta exposure, daily Theta bleed, and stop-losses. Identify urgent risk adjustments.",
        f"Portfolio Risk & Delta/Theta Audit ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
      )
    if qp2.button("Macro & Sector Rotation Scan", use_container_width=True):
      _execute_and_open_full_width(
        "Using live Google Search and my current macro strip, identify where institutional capital is rotating across the 11 sectors and which watchlist tickers have Stage 2 confirmation for LEAPS or tactical options.",
        f"Global Macro & 11-Sector Rotation ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
      )

  with col_chat:
    st.subheader("Portfolio AI Co-Pilot (Google Search Grounded)")
    curr_key = get_gemini_api_key()
    with st.expander("Gemini API Key Settings" if curr_key else "Enter Gemini API Key to Enable Chat", expanded=not bool(curr_key)):
      in_key = st.text_input("Gemini API Key (Google AI Studio)", value=curr_key, type="password", key="gem_key_in")
      kc1, kc2 = st.columns(2)
      if kc1.button("Save API Key", type="primary", use_container_width=True, key="save_gem_key"):
        settings["gemini_api_key"] = in_key.strip()
        save_json(SETTINGS_FILE, settings)
        _discover_available_gemini_models.clear()
        st.success("API Key saved.")
        st.rerun()
      if kc2.button("Check Available Models", use_container_width=True, key="chk_gem_models"):
        _discover_available_gemini_models.clear()
        avail = _discover_available_gemini_models(in_key.strip() or curr_key)
        if avail:
          st.success(f"Connected. Active models for your key: {', '.join(avail[:10])}")
        else:
          st.error("No models returned. Confirm your GEMINI_API_KEY is active in Google AI Studio.")
    chat_box = st.container(height=440)
    with chat_box:
      if not st.session_state.chat_messages:
        sdk_status = "google-genai SDK active" if HAS_GOOGLE_GENAI else "REST Google Search fallback active"
        st.info(f"Connected ({sdk_status}). Ask about live macro headlines, sector rotations, portfolio Delta/Theta exposure, or compare multiple tickers.")
      for m in st.session_state.chat_messages:
        with st.chat_message(m["role"]):
          st.markdown(m["content"])
    user_q = st.chat_input("Ask about macro regime, cross-sector rotations, or portfolio trades...")
    if user_q:
      st.session_state.chat_messages.append({"role": "user", "content": user_q})
      with st.spinner("Searching live web & analyzing..."):
        reply = query_gemini_copilot(
          user_q, st.session_state.chat_messages[:-1], port_ctx,
          model_pref=model_choice, thinking_level=thinking_choice, enable_search=enable_web_search
        )
      st.session_state.chat_messages.append({"role": "assistant", "content": reply})
      st.rerun()
    if st.session_state.chat_messages:
      act_c1, act_c2, act_c3 = st.columns(3)
      if act_c1.button("Open Last Reply Full-Width", use_container_width=True, key="expand_last_rep"):
        last_assist = [m["content"] for m in st.session_state.chat_messages if m["role"] == "assistant"]
        if last_assist:
          st.session_state["strategist_report"] = last_assist[-1]
          st.session_state["strategist_report_title"] = f"Co-Pilot Analysis ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
          save_json(REPORT_CACHE_FILE, {"title": st.session_state["strategist_report_title"], "body": last_assist[-1]})
          st.rerun()
      if act_c2.button("Email Last Reply", use_container_width=True, key="email_last_rep"):
        last_assist = [m["content"] for m in st.session_state.chat_messages if m["role"] == "assistant"]
        if last_assist:
          ok_e, msg_e = send_strategist_email_report(f"AI Co-Pilot Analysis ({datetime.now().strftime('%Y-%m-%d %H:%M')})", last_assist[-1])
          st.success(msg_e) if ok_e else st.warning(msg_e)
      if act_c3.button("Clear Chat", use_container_width=True, key="clr_chat_btn"):
        st.session_state.chat_messages = []
        st.rerun()


def render_inline_dossier_chat(sym, d, funds):
  """Stock-aware Google-Search-grounded chatbot embedded directly beneath the Dossier candlestick chart."""
  if sym not in st.session_state.dossier_chats:
    st.session_state.dossier_chats[sym] = []
  history = st.session_state.dossier_chats[sym]

  # Build rich live ticker snapshot silently
  held_stocks = [p for p in positions if p.get("Ticker") == sym]
  held_opts = [op for op in options_positions if op.get("Ticker") == sym]
  pos_str = "None"
  if held_stocks or held_opts:
    parts = []
    for p in held_stocks:
      parts.append(f"STOCK {p['Shares']} shs @ ${p['BuyPrice']:.2f} (Stop ${p['StopLoss']:.2f})")
    for op in held_opts:
      parts.append(f"OPT {op.get('Contracts', 1)}x {op['Expiration']} ${op['Strike']:g} {op['Option_Type']} @ ${op['Buy_Premium']:.2f} (OptStop ${op.get('Option_Stop', 0):.2f})")
    pos_str = " | ".join(parts)

  ticker_ctx = (
    f"ACTIVE TICKER: {sym} ({funds.get('Company Name', sym)})\n"
    f"LIVE PRICE: ${d['Price']:,.2f} ({d['Change_Pct']:+.2f}%) | Day Range: ${d['Day_Low']:,.2f} - ${d['Day_High']:,.2f}\n"
    f"MOVING AVERAGES: 20-EMA=${d['EMA20_Val']:,.2f} | 50-EMA=${d['EMA50_Val']:,.2f} | 150-SMA=${d['SMA150_Val']:,.2f}\n"
    f"MOMENTUM & VOLATILITY: RSI(14)={d['RSI']:.1f} | RSI(2)={d['RSI2']:.0f} | Paced RVOL={d['Paced_RVOL']:.2f}x | 63D RS vs SPY={d['RS_Diff']:+.1f}% | 30D RV={d.get('RV30_Pct', 38):.1f}% | ATR14=${d.get('ATR14', 0):.2f}\n"
    f"PLAYBOOK ENGINE: {d['TCT_Model']} | Action={d['TCT_Action']} | Trigger=${d['BOS_Level']:,.2f} | Target=${d['Target_Price']:,.2f} (+{d['Target_Pct']:.1f}%) | Stop=${d['Stop_Price']:,.2f} ({d['Stop_Pct']:.1f}%) | Potential R/R={d.get('Potential_RR', d['R_Multiple']):.2f}R\n"
    f"FUNDAMENTALS: Score={d.get('Fund_Score', 70)}/100 ({d.get('Fund_Note', '')}) | Market Cap={funds.get('Market Cap')} | Trail/Fwd P/E={funds.get('Trailing P/E')}/{funds.get('Forward P/E')} | D/E={funds.get('Debt/Equity')} | Analyst Target={funds.get('Target Price')} | Earnings={funds.get('Earnings Date')}\n"
    f"USER OPEN POSITION IN {sym}: {pos_str}"
  )

  # Compact controls + 3 one-tap iPad prompt buttons
  qc1, qc2, qc3, qc4 = st.columns([1.4, 1.4, 1.4, 0.9])
  prompt_clicked = None
  if qc1.button("Audit Catalysts & News", use_container_width=True, key=f"dos_q1_{sym}"):
    prompt_clicked = f"Search the latest real-time news, earnings prints, guidance, and analyst revisions for {sym}. Separate material catalysts from noise and assess whether the current price action (${d['Price']:,.2f}) confirms institutional accumulation."
  if qc2.button("Check Bear Case / Traps", use_container_width=True, key=f"dos_q2_{sym}"):
    prompt_clicked = f"Give me the sharpest bear case and hidden traps for {sym} right now (balance sheet, valuation, margin pressure, earnings IV risk, or technical failure levels relative to its 50-EMA ${d['EMA50_Val']:,.2f} and 150-SMA ${d['SMA150_Val']:,.2f})."
  if qc3.button("Suggest Options Play", use_container_width=True, key=f"dos_q3_{sym}"):
    prompt_clicked = f"Based on {sym}'s live chart (${d['Price']:,.2f}, {d['TCT_Action']}, 30D RV {d.get('RV30_Pct', 38):.1f}%, earnings {funds.get('Earnings Date')}), recommend whether a 0.85-0.90 Delta LEAPS Call (>9M DTE), a tactical 14-45 DTE directional Call/Put, or staying in cash makes the most sense. Specify strike zone, expiry window, stock stop-loss, and earnings IV risk. No put-selling."
  if qc4.button("Clear Chat", use_container_width=True, key=f"dos_clr_{sym}"):
    st.session_state.dossier_chats[sym] = []
    st.rerun()

  dos_m_lbl, dos_model, dos_t_lbl, dos_t_level, dos_web_search = get_active_ai_config()
  st.caption(f"Engine: **{dos_m_lbl} (`{dos_model}`) | {dos_t_lbl}** — Managed in Settings.")

  # Inline compact form input right below the 3 buttons (iPad friendly — stays close to chart)
  with st.form(key=f"dos_chat_form_{sym}", clear_on_submit=True):
    ic1, ic3 = st.columns([5.8, 1.0])
    user_text = ic1.text_input(
      f"Ask about {sym}",
      placeholder=f"Ask about {sym} (e.g. Is this pullback safe before earnings? Which LEAPS strike fits?)",
      label_visibility="collapsed"
    )
    send_clicked = ic3.form_submit_button("Send", type="primary", use_container_width=True)

  active_q = prompt_clicked or (user_text.strip() if send_clicked and user_text.strip() else None)
  if active_q:
    history.append({"role": "user", "content": active_q})
    with st.spinner(f"Analyzing {sym} with {dos_m_lbl} ({dos_t_lbl})..."):
      ans = query_gemini_copilot(
        active_q, history[:-1], ticker_ctx,
        model_pref=dos_model, thinking_level=dos_t_level, enable_search=dos_web_search
      )
    history.append({"role": "assistant", "content": ans})
    st.session_state.dossier_chats[sym] = history
    st.rerun()

  if history:
    chat_view = st.container(height=360)
    with chat_view:
      for m in history:
        if m["role"] == "user":
          st.markdown(f'<div class="chat-bubble-user"><b>You:</b> {m["content"]}</div>', unsafe_allow_html=True)
        else:
          st.markdown(m["content"])
          st.markdown("<hr style='margin:6px 0;border-color:#e2dcd0;'>", unsafe_allow_html=True)
  else:
    st.caption(f"Auto-loaded live snapshot for {sym} (Price ${d['Price']:,.2f} | {d['TCT_Action']} | Fund {d.get('Fund_Score', 70)}/100 | Position: {pos_str}). Google Search grounding is active.")


# --- FETCH LIVE MACRO & EVALUATE SIDEBAR PULSING ALERTS ---
macro_data, regime_info = fetch_macro_and_regime(refresh_bucket=int(time.time() // 60))
_cached_e_map = {}
try:
  _e_store = st.session_state.get("earnings_cache_store", {})
  if isinstance(_e_store, dict):
    _now_et_d = datetime.now(ZoneInfo("America/New_York")).date()
    for _val_e in _e_store.values():
      if isinstance(_val_e, dict) and _val_e.get("data"):
        _all_t_sb = set(get_all_monitored_tickers())
        for _sy, (_dts, _ses) in _val_e["data"].items():
          if _sy in _all_t_sb:
            _dl = (datetime.strptime(_dts, "%Y-%m-%d").date() - _now_et_d).days
            if 0 <= _dl <= 30:
              _cached_e_map[_sy] = (_dl, _dts, _ses)
except Exception:
  pass
_sb_alerts, _ = evaluate_live_alerts(macro_data, regime_info, st.session_state.get("last_good_data", {}), _cached_e_map)
st.session_state["latest_alerts_cache"] = _sb_alerts

# --- SIDEBAR NAVIGATION ---
st.sidebar.markdown(
  '<div style="padding:8px 0 10px 0;">'
  '<span style="display:inline-block;width:8px;height:8px;background:#22c55e;'
  'border-radius:50%;margin-right:6px;"></span>'
  '<span style="font-size:0.78rem;font-weight:700;letter-spacing:0.06em;color:#a1a1aa;">'
  'EDITORIAL TERMINAL ENGINE</span>'
  '<h2 style="color:#f4efe6 !important;margin:5px 0 0 0;font-size:1.35rem;">Ledger</h2>'
  '<span style="font-size:0.70rem;color:#c5a059;text-transform:uppercase;'
  'letter-spacing:0.1em;font-weight:700;">Momentum | Stage 2 | Options v12.5</span></div>',
  unsafe_allow_html=True
)

if _sb_alerts:
  _has_crit = any(a["level"] == "CRIT" for a in _sb_alerts)
  _box_cls = "sb-alert-crit" if _has_crit else "sb-alert-opp"
  _tags_preview = " · ".join([a["tag"] for a in _sb_alerts[:3]])
  st.sidebar.markdown(
    f'<div class="sb-alert-box {_box_cls}">'
    f'ACTIVE ALERTS ({len(_sb_alerts)})<br>'
    f'<span style="font-weight:500;font-size:0.68rem;">{_tags_preview}</span></div>',
    unsafe_allow_html=True
  )

if st.session_state.get("nav_radio") == "Precious Metals, Crypto & Currency":
  st.session_state["nav_radio"] = "Commodities, Metals, Crypto & FX"
if st.session_state.get("nav_radio") not in VALID_NAV_TABS:
  st.session_state["nav_radio"] = "Dashboard"

navigation = st.sidebar.radio(
  "Navigation",
  VALID_NAV_TABS,
  key="nav_radio", label_visibility="collapsed", on_change=clear_inspection
)
st.sidebar.markdown("---")
sync_badge = "GitHub Auto-Sync Active" if get_github_token() else "Local Mode (Add GITHUB_TOKEN)"
sb_m_lbl, _, sb_t_lbl, _, _ = get_active_ai_config()
ai_badge = f"AI: {sb_m_lbl} | {sb_t_lbl}"
st.sidebar.markdown(
  f'<div style="position:fixed;bottom:14px;font-size:0.70rem;color:#a1a1aa;line-height:1.45;">'
  f'{sync_badge}<br>{ai_badge}<br>Tap any <b>Ticker</b> for Dossier + AI Chat</div>',
  unsafe_allow_html=True
)

# Global 11-Card Macro Strip + Upgraded Weinstein/Contrarian Regime Bar
if navigation != "Live Real-Time Quotes" or st.session_state.inspect_symbol is not None:
  render_macro_bar_html(macro_data, regime_info, compact=False)

# --- STOCK DOSSIER VIEW (WITH INLINE GOOGLE-GROUNDED AI CHAT DIRECTLY UNDER CHART) ---
if st.session_state.inspect_symbol is not None:
  sym = st.session_state.inspect_symbol
  funds = fetch_ticker_fundamentals(sym)
  comp_name = funds.get("Company Name", sym)
  header_label = f"{sym} — {comp_name}" if comp_name and comp_name.upper() != sym.upper() else sym
  col_back, col_title = st.columns([1.0, 9.0])
  with col_back:
    if st.button("Back", type="primary", use_container_width=True):
      clear_inspection()
      st.rerun()
  with col_title:
    st.markdown(f"<h1>{header_label}</h1>", unsafe_allow_html=True)

  c_ctrl, c_plot = st.columns([1.15, 3.85])
  with c_ctrl:
    st.markdown("### Chart Timeframe")
    chart_period = st.selectbox(
      "Visible Window",
      ["3mo", "6mo", "9mo", "1y", "2y", "3y", "5y", "max"],
      index=2,
      format_func=lambda x: {
        "3mo": "3 Months", "6mo": "6 Months", "9mo": "9 Months (Default)",
        "1y": "1 Year", "2y": "2 Years", "3y": "3 Years", "5y": "5 Years", "max": "All-Time (Max)"
      }[x]
    )
    chart_bar_interval = st.radio(
      "Candle Bar Size", ["1d", "1wk"], index=0,
      format_func=lambda x: "Daily (1D)" if x == "1d" else "Weekly (1W)",
      horizontal=True
    )
    st.markdown("### Overlays")
    show_rr_box = st.checkbox("Risk/Reward Zone Box", value=True)
    show_trendline = st.checkbox("Auto Swing Trendline", value=True)
    show_tct_lines = st.checkbox("Full-Width Target/Stop Lines", value=False)
    show_ema20 = st.checkbox("EMA 20 (Gold)", value=True)
    show_ema50 = st.checkbox("EMA 50 (Green)", value=True)
    show_ma150 = st.checkbox("150 MA (Teal)", value=True)
    ma150_type = st.radio("150 MA Mode", ["SMA 150", "EMA 150"], index=0, horizontal=True, label_visibility="collapsed")
    show_ema200 = st.checkbox("EMA 200 (Purple)", value=False)
    show_bb = st.checkbox("Bollinger Bands (20, 2)", value=False)

  fetch_period = "5y" if chart_period in ("3mo", "6mo", "9mo", "1y", "2y", "3y", "5y") else "max"
  d = fetch_single_ticker_data(sym, account_size=settings["account_size"], period=fetch_period, interval=chart_bar_interval)

  if d is not None:
    df_hist = d["History"].copy()
    if "EMA150" not in df_hist.columns:
      df_hist["EMA150"] = df_hist["Close"].ewm(span=150, adjust=False).mean()
    if "SMA150" not in df_hist.columns:
      df_hist["SMA150"] = df_hist["Close"].rolling(150, min_periods=1).mean()
    last_dt_full = pd.to_datetime(df_hist.index[-1])
    window_days_map = {"3mo": 92, "6mo": 183, "9mo": 275, "1y": 366, "2y": 731, "3y": 1096, "5y": 1826}
    if chart_period in window_days_map:
      cutoff_dt = last_dt_full - pd.Timedelta(days=window_days_map[chart_period])
      df_view = df_hist[pd.to_datetime(df_hist.index) >= cutoff_dt].copy()
      if len(df_view) < 15:
        df_view = df_hist.tail(min(len(df_hist), 60)).copy()
    else:
      df_view = df_hist.copy()

    raw_mcap = funds.get("Market Cap")
    mcap_text = f"${raw_mcap / 1e9:.1f}B" if isinstance(raw_mcap, (int, float)) and raw_mcap > 0 else "N/A"
    ma150_val = float(df_hist["SMA150"].iloc[-1]) if ma150_type == "SMA 150" else float(df_hist["EMA150"].iloc[-1])
    t_pe = funds.get("Trailing P/E", "N/A")
    f_pe = funds.get("Forward P/E", "N/A")
    pe_text = f"{t_pe:.1f}" if isinstance(t_pe, (int, float)) else str(t_pe)
    fpe_text = f"{f_pe:.1f}" if isinstance(f_pe, (int, float)) else str(f_pe)
    raw_tgt = funds.get("Target Price", "N/A")
    if isinstance(raw_tgt, (int, float)) and raw_tgt > 0:
      tgt_upside = ((raw_tgt - d["Price"]) / d["Price"]) * 100.0
      analyst_tgt_text = f"${raw_tgt:,.2f} ({tgt_upside:+.1f}%)"
    else:
      analyst_tgt_text = "N/A"
    w52_h, w52_l = funds.get("52W High", "N/A"), funds.get("52W Low", "N/A")
    w52_text = f"${w52_h:,.2f} / ${w52_l:,.2f}" if isinstance(w52_h, (int, float)) and isinstance(w52_l, (int, float)) else f"{w52_h} / {w52_l}"
    ath_raw, atl_raw = funds.get("All-Time High"), funds.get("All-Time Low")
    ath_val = max(float(df_hist["High"].max()), float(ath_raw) if isinstance(ath_raw, (int, float)) else 0.0)
    atl_val = min(float(df_hist["Low"].min()), float(atl_raw) if isinstance(atl_raw, (int, float)) and atl_raw > 0 else float(df_hist["Low"].min()))
    hist_hl_text = f"${ath_val:,.2f} / ${atl_val:,.2f}"
    earn_text = funds.get("Earnings Date", "No upcoming (30d)")

    with c_ctrl:
      st.markdown("---")
      st.markdown("### Trade Ticket")
      st.markdown(f"**Playbook:** `{d['TCT_Model']}`")
      st.markdown(f"**Signal:** `{d['TCT_Action']}`")
      st.markdown(f"**Buy Trigger:** `${d['BOS_Level']:,.2f}`")
      st.markdown(f"**Target:** `${d['Target_Price']:,.2f}` (+{d['Target_Pct']:.1f}%)")
      st.markdown(f"**Stop-Loss:** `${d['Stop_Price']:,.2f}` ({d['Stop_Pct']:.1f}%)")
      st.markdown(f"**Potential R/R:** `{d.get('Potential_RR', d['R_Multiple']):.2f}R`")
      st.markdown(f"**0.5% Size:** `{d['Shares_05Pct']} shs` (${d['Pos_Value']:,.0f})")
      st.markdown(f"**{ma150_type}:** `${ma150_val:,.2f}`")
      st.markdown(f"**RSI(14/2):** `{d['RSI']:.1f}` / `{d['RSI2']:.0f}` | **30D RV:** `{d.get('RV30_Pct', 38):.1f}%`")
      st.markdown(f"*{d['TCT_Explain']}*")
      st.markdown("---")
      st.markdown(f"**Fund Score:** `{d.get('Fund_Score', 70)}/100` ({d.get('Fund_Note', '')})")
      st.markdown(f"**Market Cap:** `{mcap_text}`")
      st.markdown(f"**P/E (Trl/Fwd):** `{pe_text}` / `{fpe_text}`")
      st.markdown(f"**Analyst Target:** `{analyst_tgt_text}`")
      st.markdown(f"**52W H/L:** `{w52_text}`")
      st.markdown(f"**All-Time H/L:** `{hist_hl_text}`")
      st.markdown(f"**Earnings:** `{earn_text}`")
      if st.button(f"+ Send {sym} to Options Radar", use_container_width=True, key=f"dos_opt_{sym}"):
        if "Options Radar" not in watchlists:
          watchlists["Options Radar"] = []
        if sym not in watchlists["Options Radar"]:
          watchlists["Options Radar"].insert(0, sym)
          sync_file_to_github(watchlists, DATA_FILE)
        st.success(f"Added {sym} to Options Radar.")

    with c_plot:
      f1, f2, f3, f4, f5, f6 = st.columns(6)
      f1.metric("Price", f"${d['Price']:,.2f}", f"{'+' if d['Change'] >= 0 else ''}{d['Change_Pct']:.2f}%")
      f2.metric("Signal", d["TCT_Short_Sig"])
      f3.metric("Buy Trigger", f"${d['BOS_Level']:,.2f}")
      f4.metric("Target", f"${d['Target_Price']:,.2f}", f"+{d['Target_Pct']:.1f}%")
      f5.metric("Stop-Loss", f"${d['Stop_Price']:,.2f}", f"{d['Stop_Pct']:.1f}%", delta_color="inverse")
      f6.metric("Fund / Comp", f"{d.get('Fund_Score', 70)} / {d['Score']}", f"{d.get('Potential_RR', d['R_Multiple']):.2f}R")

      fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=[0.66, 0.17, 0.17])
      fig.add_trace(
        go.Candlestick(
          x=df_view.index, open=df_view['Open'], high=df_view['High'],
          low=df_view['Low'], close=df_view['Close'],
          increasing_line_color="#089981", increasing_fillcolor="#089981",
          decreasing_line_color="#f23645", decreasing_fillcolor="#f23645",
          name="Candles"
        ),
        row=1, col=1
      )
      if show_ema20:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view['EMA20'], line=dict(color="#d4af37", width=1.5), name="EMA 20"), row=1, col=1)
      if show_ema50:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view['EMA50'], line=dict(color="#15803d", width=1.6), name="EMA 50"), row=1, col=1)
      if show_ma150:
        col_150 = "SMA150" if ma150_type == "SMA 150" else "EMA150"
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view[col_150], line=dict(color="#0284c7", width=2.0), name=ma150_type), row=1, col=1)
      if show_ema200:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_hist.loc[df_view.index, 'EMA200'], line=dict(color="#7c3aed", width=1.5), name="EMA 200"), row=1, col=1)
      if show_bb:
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view['BB_Upper'], line=dict(color="#94a3b8", width=1, dash="dot"), name="BB Upper"), row=1, col=1)
        fig.add_trace(go.Scatter(x=df_view.index, y=df_view['BB_Lower'], line=dict(color="#94a3b8", width=1, dash="dot"), name="BB Lower"), row=1, col=1)

      first_dt = pd.to_datetime(df_view.index[0])
      last_dt = pd.to_datetime(df_view.index[-1])
      vis_span_days = max(30, int((last_dt - first_dt).total_seconds() / 86400.0))
      step_days = 7 if chart_bar_interval == "1wk" else 1
      box_span_days = max(step_days * 12, int(vis_span_days * 0.24))
      box_start_dt = last_dt + pd.Timedelta(days=step_days * 2)
      box_end_dt = box_start_dt + pd.Timedelta(days=box_span_days)

      entry_px = float(d["BOS_Level"])
      tgt_px = float(d["Target_Price"])
      stp_px = float(d["Stop_Price"])
      pot_rr_val = float(d.get("Potential_RR", d["R_Multiple"]))
      pot_tgt_pct = ((tgt_px - entry_px) / entry_px * 100.0) if entry_px > 0 else d["Target_Pct"]
      pot_stp_pct = ((stp_px - entry_px) / entry_px * 100.0) if entry_px > 0 else d["Stop_Pct"]

      if show_rr_box:
        fig.add_shape(type="rect", x0=box_start_dt, x1=box_end_dt, y0=entry_px, y1=tgt_px, fillcolor="rgba(8, 153, 129, 0.18)", line=dict(color="rgba(8, 153, 129, 0.65)", width=1.2), layer="below", row=1, col=1)
        fig.add_shape(type="rect", x0=box_start_dt, x1=box_end_dt, y0=stp_px, y1=entry_px, fillcolor="rgba(242, 54, 69, 0.20)", line=dict(color="rgba(242, 54, 69, 0.65)", width=1.2), layer="below", row=1, col=1)
        fig.add_shape(type="line", x0=last_dt, x1=box_end_dt, y0=entry_px, y1=entry_px, line=dict(color="#475569", width=1.4, dash="dot"), row=1, col=1)
        fig.add_annotation(x=box_end_dt, y=tgt_px, xanchor="left", xshift=4, text=f"<b>{tgt_px:,.2f} (+{pot_tgt_pct:.1f}%)</b>", showarrow=False, font=dict(size=10, color="#ffffff"), bgcolor="#089981", borderpad=3, row=1, col=1)
        fig.add_annotation(x=box_end_dt, y=entry_px, xanchor="left", xshift=4, text=f"<b>{entry_px:,.2f} ({pot_rr_val:.2f}R)</b>", showarrow=False, font=dict(size=10, color="#ffffff"), bgcolor="#334155", borderpad=3, row=1, col=1)
        fig.add_annotation(x=box_end_dt, y=stp_px, xanchor="left", xshift=4, text=f"<b>{stp_px:,.2f} ({pot_stp_pct:.1f}%)</b>", showarrow=False, font=dict(size=10, color="#ffffff"), bgcolor="#f23645", borderpad=3, row=1, col=1)

      if show_trendline and len(df_view) >= 30:
        try:
          sub_w = df_view.iloc[-min(len(df_view), 140):]
          h_vals = sub_w["High"].values.astype(float)
          h_idx = sub_w.index
          half_w = max(8, len(h_vals) // 2)
          p1_pos = int(np.argmax(h_vals[:half_w]))
          p2_pos = half_w + int(np.argmax(h_vals[half_w:]))
          if p2_pos > p1_pos + 4:
            x_p1, y_p1 = pd.to_datetime(h_idx[p1_pos]), float(h_vals[p1_pos])
            x_p2, y_p2 = pd.to_datetime(h_idx[p2_pos]), float(h_vals[p2_pos])
            days_12 = max(1.0, (x_p2 - x_p1).total_seconds() / 86400.0)
            slope_per_day = (y_p2 - y_p1) / days_12
            x_ext = box_start_dt + pd.Timedelta(days=int(box_span_days * 0.25))
            y_ext = y_p2 + slope_per_day * ((x_ext - x_p2).total_seconds() / 86400.0)
            fig.add_trace(go.Scatter(x=[x_p1, x_p2, x_ext], y=[y_p1, y_p2, y_ext], mode="lines", line=dict(color="#2563eb", width=2.0), name="Swing Trendline"), row=1, col=1)
        except Exception:
          pass

      if show_tct_lines:
        fig.add_hline(y=d["Target_Price"], line_dash="dash", line_color="#089981", line_width=1.5, annotation_text=f"TARGET ${d['Target_Price']:,.2f}", annotation_position="top left", row=1, col=1)
        fig.add_hline(y=d["BOS_Level"], line_dash="dot", line_color="#2563eb", line_width=1.4, annotation_text=f"TRIGGER ${d['BOS_Level']:,.2f}", annotation_position="bottom left", row=1, col=1)
        fig.add_hline(y=d["Stop_Price"], line_dash="dash", line_color="#f23645", line_width=1.5, annotation_text=f"STOP ${d['Stop_Price']:,.2f}", annotation_position="bottom right", row=1, col=1)

      vol_colors = ['#089981' if c >= o else '#f23645' for c, o in zip(df_view['Close'], df_view['Open'])]
      fig.add_trace(go.Bar(x=df_view.index, y=df_view['Volume'], marker_color=vol_colors, name="Volume"), row=2, col=1)
      fig.add_trace(go.Scatter(x=df_view.index, y=df_view['MACD'], line=dict(color="#2563eb", width=1.2), name="MACD"), row=3, col=1)
      fig.add_trace(go.Scatter(x=df_view.index, y=df_view['MACD_Signal'], line=dict(color="#ea580c", width=1.2), name="Signal"), row=3, col=1)
      fig.add_trace(go.Bar(x=df_view.index, y=df_view['MACD_Hist'], marker_color="#cbd5e1", name="Histogram"), row=3, col=1)

      vis_low = float(df_view["Low"].min())
      vis_high = float(df_view["High"].max())
      if show_rr_box:
        vis_low = min(vis_low, stp_px)
        vis_high = max(vis_high, tgt_px)
      y_span = max(vis_high - vis_low, vis_high * 0.05)
      x_right_limit = box_end_dt + pd.Timedelta(days=int(box_span_days * 0.55)) if show_rr_box else last_dt + pd.Timedelta(days=step_days * 6)
      for r_i in (1, 2, 3):
        fig.update_xaxes(range=[first_dt, x_right_limit], row=r_i, col=1)
        fig.update_yaxes(side="right", row=r_i, col=1)
      fig.update_yaxes(range=[max(0.0, vis_low - y_span * 0.06), vis_high + y_span * 0.08], row=1, col=1)
      fig.update_layout(
        height=610,
        margin=dict(l=8, r=36, t=34, b=8),
        paper_bgcolor="white", plot_bgcolor="white",
        xaxis_rangeslider_visible=False,
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0, font=dict(size=10))
      )
      st.plotly_chart(fig, use_container_width=True)

      # Compact Tab Pair directly beneath the Candlestick Chart: Inline AI Stock Chat | News & Profile
      dos_tab_ai, dos_tab_news = st.tabs([
        f"AI Stock Chat — {sym} (Live Web Grounded)",
        f"News & Company Profile — {sym}"
      ])
      with dos_tab_ai:
        render_inline_dossier_chat(sym, d, funds)
      with dos_tab_news:
        st.markdown("#### Verified Recent Headlines (Last 72 Hours)")
        sym_news = _fetch_rss_raw(f'"{sym}" stock when:3d', max_per_query=8, ticker_tag=sym, max_age_hours=settings["max_news_age_hours"])
        if sym_news:
          for a in sym_news:
            st.markdown(f'- **[{a["age"]}]** <a href="{a["link"]}" target="_blank" style="color:#0f291e;font-weight:600;">{a["title"]}</a> *({a["publisher"]} | {a["date"]})*', unsafe_allow_html=True)
        else:
          st.caption("No verified headlines in the past 72 hours.")
        st.markdown("#### Corporate Profile")
        st.write(funds.get("Business Summary", "No business overview provided."))
  else:
    st.error(f"Unable to retrieve historical chart data for {sym}.")

# --- MAIN NAVIGATION VIEWS ---
else:
  if navigation == "Dashboard":
    st.markdown("<h1>Market Cockpit</h1>", unsafe_allow_html=True)
    all_monitored = get_all_monitored_tickers()
    stock_records = fetch_batch_market_data(all_monitored, account_size=settings["account_size"])
    if stock_records:
      best_pick = max(stock_records.values(), key=lambda x: (100 if x["TCT_Priority"] == 0 else 0) + (15 if x["RS_Leader"] else 0) + x["Score"])
      sign_b = "+" if best_pick["Change"] >= 0 else "-"
      st.markdown(
        f'<div style="background-color:#0f291e;border-radius:8px;padding:14px 18px;color:#fbf9f4;margin-bottom:14px;">'
        f'<div style="font-size:0.70rem;text-transform:uppercase;letter-spacing:0.10em;color:#c5a059;font-weight:700;">'
        f'STANDOUT SETUP | {best_pick["TCT_Action"]} | {best_pick["TCT_Model"]}</div>'
        f'<div style="display:flex;justify-content:space-between;align-items:center;margin-top:4px;">'
        f'<div><a href="?inspect={best_pick["Ticker"]}" target="_self" class="hero-ticker-link">{best_pick["Ticker"]}</a>'
        f'<span class="num" style="font-size:1.18rem;color:#e2e8f0;margin-left:10px;font-weight:700;">${best_pick["Price"]:,.2f}</span>'
        f'<span class="num" style="color:{"#4ade80" if best_pick["Change"] >= 0 else "#f87171"};font-weight:700;margin-left:8px;">'
        f'{sign_b}${abs(best_pick["Change"]):.2f} ({best_pick["Change_Pct"]:+.2f}%)</span>'
        f'<div class="num" style="color:#cbd5e1;font-size:0.84rem;margin-top:5px;">'
        f'<b>Trigger:</b> ${best_pick["BOS_Level"]:,.2f} | '
        f'<b>Target:</b> ${best_pick["Target_Price"]:,.2f} (+{best_pick["Target_Pct"]:.1f}%) | '
        f'<b>Stop:</b> ${best_pick["Stop_Price"]:,.2f} ({best_pick["Stop_Pct"]:.1f}%) | '
        f'<b>Size:</b> {best_pick["Shares_05Pct"]} shs ({best_pick["R_Multiple"]:.1f}R) | '
        f'<b>Fund:</b> {best_pick.get("Fund_Score", 70)}/100</div></div>'
        f'<div style="text-align:right;">'
        f'<div style="font-size:1.9rem;font-weight:700;color:#c5a059;font-family:Newsreader,serif;line-height:1;">{best_pick["Score"]}</div>'
        f'<div style="font-size:0.65rem;color:#94a3b8;text-transform:uppercase;">Composite</div></div></div></div>',
        unsafe_allow_html=True
      )
    dash_earnings_map = fetch_upcoming_earnings_map(all_monitored, days_ahead=30)
    dash_intl_records = fetch_batch_market_data(LIQUID_INTL_PUT_ETFS, account_size=settings["account_size"])
    dash_alerts, dash_ideas = evaluate_live_alerts(
      macro_data, regime_info, stock_records, dash_earnings_map, dash_intl_records
    )

    col_left, col_right = st.columns([1.9, 1.1])
    with col_left:
      st.subheader(f"Live Macro, Volatility & Opportunity Alerts ({len(dash_alerts)})")
      if dash_alerts:
        for al in dash_alerts:
          cls_al = "alert-crit" if al["level"] == "CRIT" else ("alert-opp" if al["level"] == "OPP" else "alert-watch")
          bdg_al = "badge-tct-sell" if al["level"] == "CRIT" else ("badge-tct-buy" if al["level"] == "OPP" else "badge-tct-watch")
          st.markdown(
            f'<div class="alert-card {cls_al}">'
            f'<div><span class="badge {bdg_al}" style="margin-right:6px;">{al["tag"]}</span>'
            f'<b style="color:#0f291e;">{al["title"]}</b></div>'
            f'<div style="font-size:0.77rem;color:#334155;margin-top:3px;">{al["detail"]}</div></div>',
            unsafe_allow_html=True
          )
      else:
        st.info("No extreme macro, volatility, or risk triggers firing right now. Standard 8-Playbook rules apply.")

      st.markdown("---")
      st.subheader("Actionable Trade & Hedge Suggestions")
      if dash_ideas:
        st.dataframe(pd.DataFrame(dash_ideas), use_container_width=True, hide_index=True)
      else:
        st.caption("No immediate trigger setups right now. Check Screener or Watchlist for pending triggers.")
      st.caption("News feeds have been consolidated under News & Earnings (3 tabs + 30-day Nasdaq Earnings Calendar).")
    with col_right:
      st.subheader("Action Signals Snapshot")
      for r in sorted(stock_records.values(), key=lambda x: (x["TCT_Priority"], -x["Score"]))[:12]:
        sign_s = "+" if r["Change"] >= 0 else "-"
        clr_s = "#15803d" if r["Change"] >= 0 else "#b91c1c"
        st.markdown(
          f'<div style="background:white;border:1px solid #e2dcd0;border-radius:6px;padding:7px 11px;margin-bottom:6px;font-variant-numeric:tabular-nums;">'
          f'<div style="display:flex;justify-content:space-between;align-items:center;">'
          f'<div><a href="?inspect={r["Ticker"]}" target="_self" class="ticker-link" style="font-size:0.96rem;">{r["Ticker"]}</a>'
          f'<span class="badge {r["TCT_Badge"]}" style="margin-left:5px;font-size:0.60rem;">{r["TCT_Short_Sig"]}</span></div>'
          f'<div style="text-align:right;"><span style="font-weight:700;font-size:0.86rem;">${r["Price"]:,.2f}</span>'
          f'<span style="color:{clr_s};font-size:0.74rem;font-weight:700;margin-left:4px;">{sign_s}${abs(r["Change"]):.2f} ({r["Change_Pct"]:+.2f}%)</span></div></div>'
          f'<div style="font-size:0.71rem;color:#52525b;margin-top:3px;">'
          f'Trig <b>${r["BOS_Level"]:,.2f}</b> | Tgt <b style="color:#15803d;">${r["Target_Price"]:,.2f}</b> | Stp <b style="color:#b91c1c;">${r["Stop_Price"]:,.2f}</b> | Sc <b>{r["Score"]}</b></div></div>',
          unsafe_allow_html=True
        )

  elif navigation == "Active Positions":
    render_active_positions_manager(key_prefix="nav_ap")

  elif navigation == "Options":
    render_options_cockpit_tab()

  elif navigation == "AI Macro & Trade Co-Pilot":
    render_ai_copilot_tab()

  elif navigation == "Live Real-Time Quotes":
    st.markdown(
      """<style>
      .block-container { padding-top: 3.65rem !important; padding-bottom: 0.4rem !important; padding-left: 0.75rem !important; padding-right: 0.75rem !important; max-width: 100% !important; }
      [data-testid="stVerticalBlock"] { gap: 0.28rem !important; }
      .live-board-grid { gap: 10px !important; }
      .live-quote-table { font-size: 1.12rem !important; }
      .live-quote-table thead th { padding: 5px 6px !important; font-size: 0.80rem !important; }
      .live-quote-table tbody tr { line-height: 1.24 !important; }
      .live-quote-table td { padding: 4px 6px !important; }
      .rt-sym-link { font-size: 1.16rem !important; }
      </style>""",
      unsafe_allow_html=True
    )
    PREPOST_OPTION = "Pre & Post Market (Active Portfolio)"
    folder_names = list(watchlists.keys())
    other_folders = [f for f in folder_names if f != "Active Portfolio"]
    folder_options = ["Active Portfolio", PREPOST_OPTION] + other_folders + ["All Watchlists Combined"]

    selected_live_folder = st.session_state.get("live_folder_sel", folder_options[0])
    if selected_live_folder not in folder_options:
      selected_live_folder = folder_options[0]
      st.session_state.live_folder_sel = selected_live_folder

    is_prepost_mode = (selected_live_folder == PREPOST_OPTION)
    target_edit_folder = "Active Portfolio" if is_prepost_mode else selected_live_folder
    live_sort = st.session_state.get("live_sort_sel", "Rank: Action Signal (Buy First)")
    auto_refresh_choice = st.session_state.get("live_auto_ref_sel", "Auto: 60s")
    edit_mode_live = bool(st.session_state.get("live_edit_mode", False))

    # De-cluttered Single Top Bar: Status Line Left + Single Top-Right Controls Popover
    top_l, top_r = st.columns([6.2, 1.3])
    with top_r:
      with st.popover("Controls", use_container_width=True):
        sel_f_new = st.selectbox(
          "Watchlist", folder_options,
          index=folder_options.index(selected_live_folder),
          key="pop_live_folder"
        )
        if sel_f_new != selected_live_folder:
          st.session_state.live_folder_sel = sel_f_new
          selected_live_folder = sel_f_new
          persist_ui_state()
          st.rerun()

        sort_opts = [
          "Rank: My Saved Order",
          "Rank: Action Signal (Buy First)",
          "Rank: Day % Change (Gainers)",
          "Rank: Day % Change (Losers)",
          "Rank: Relative Strength vs S&P",
          "Rank: Composite Score"
        ]
        sel_sort_new = st.selectbox(
          "Sort Order", sort_opts,
          index=sort_opts.index(live_sort) if live_sort in sort_opts else 1,
          key="pop_live_sort"
        )
        if sel_sort_new != live_sort:
          st.session_state.live_sort_sel = sel_sort_new
          live_sort = sel_sort_new
          st.rerun()

        ref_opts = ["Auto: Off", "Auto: 15s", "Auto: 30s", "Auto: 60s"]
        sel_ref_new = st.selectbox(
          "Auto-Refresh Timer", ref_opts,
          index=ref_opts.index(auto_refresh_choice) if auto_refresh_choice in ref_opts else 3,
          key="pop_live_ref"
        )
        if sel_ref_new != auto_refresh_choice:
          st.session_state.live_auto_ref_sel = sel_ref_new
          auto_refresh_choice = sel_ref_new
          st.rerun()

        if selected_live_folder not in ("All Watchlists Combined", "Active Positions"):
          lv_add_key = f"lv_qadd_{target_edit_folder}"
          def _commit_lv_add():
            raw_v = st.session_state.get(lv_add_key, "").upper().strip()
            if raw_v:
              added_any = False
              for tk in [x.strip() for x in raw_v.replace(",", " ").split() if x.strip()]:
                if tk not in watchlists[target_edit_folder]:
                  watchlists[target_edit_folder].append(tk)
                  added_any = True
              if added_any:
                sync_file_to_github(watchlists, DATA_FILE)
                st.toast(f"Added {raw_v} to {target_edit_folder}")
              try:
                st.session_state[lv_add_key] = ""
              except Exception:
                pass
          st.text_input(
            f"Quick Add to {target_edit_folder}",
            placeholder="e.g. ANT, AVGO, MU",
            key=lv_add_key,
            on_change=_commit_lv_add
          )

        b_pop1, b_pop2 = st.columns(2)
        if b_pop1.button("Refresh Now", type="primary", use_container_width=True, key="pop_ref_now"):
          st.session_state.live_refresh_nonce = int(st.session_state.get("live_refresh_nonce", 0)) + 1
          st.rerun()
        if selected_live_folder not in ("Active Positions", "All Watchlists Combined"):
          ed_chk = b_pop2.checkbox("Edit List", value=edit_mode_live, key="pop_edit_chk")
          if ed_chk != edit_mode_live:
            st.session_state.live_edit_mode = ed_chk
            edit_mode_live = ed_chk
            st.rerun()

    if selected_live_folder == "All Watchlists Combined":
      active_live_syms = get_all_monitored_tickers()
    elif selected_live_folder == "Active Positions":
      active_live_syms = [p["Ticker"] for p in positions]
    elif is_prepost_mode:
      active_live_syms = list(watchlists.get("Active Portfolio", []))
    else:
      active_live_syms = list(watchlists.get(selected_live_folder, []))

    run_every_sec = {"Auto: Off": None, "Auto: 15s": 15, "Auto: 30s": 30, "Auto: 60s": 60}.get(auto_refresh_choice)
    ref_tag = f"{run_every_sec}s Live" if run_every_sec else "Manual"
    mode_lbl = "Pre/Post Extended" if is_prepost_mode else "Live RTH"
    with top_l:
      st.markdown(
        f'<div class="live-status-bar">'
        f'<span class="live-dot"></span>'
        f'<span>{selected_live_folder}</span>'
        f'<span style="color:#94a3b8;">|</span>'
        f'<span style="color:#0f5132;font-weight:700;">{mode_lbl}</span>'
        f'<span style="color:#94a3b8;">|</span>'
        f'<span>{ref_tag}</span>'
        f'<span style="color:#94a3b8;">|</span>'
        f'<span>{len(active_live_syms)} Tickers</span>'
        f'<span style="color:#94a3b8;">|</span>'
        f'<span style="color:#64748b;font-weight:500;">{live_sort.replace("Rank: ", "")}</span>'
        f'</div>',
        unsafe_allow_html=True
      )

    if edit_mode_live and selected_live_folder not in ("Active Positions", "All Watchlists Combined"):
      render_watchlist_reorder_panel(target_edit_folder, key_prefix="lv")

    def render_live_watchboard_content():
      nonce = int(st.session_state.get("live_refresh_nonce", 0))
      bucket = (int(time.time() // run_every_sec) if run_every_sec else int(time.time() // 45)) + nonce * 100000
      # Live 10-Card 24H Macro Strip inside the auto-refresh container
      live_macro, live_regime = fetch_macro_and_regime(refresh_bucket=bucket)
      render_macro_bar_html(live_macro, live_regime, compact=True)

      live_records = fetch_batch_market_data(active_live_syms, account_size=settings["account_size"], refresh_bucket=bucket)
      if is_prepost_mode:
        ext_map = fetch_extended_hours_quotes_batch(tuple(active_live_syms), refresh_bucket=bucket)
        merged_records = {}
        for s_ep in active_live_syms:
          base_r = dict(live_records[s_ep]) if s_ep in live_records else None
          ext_r = ext_map.get(s_ep)
          if base_r is not None and ext_r is not None:
            if ext_r["Session"] == "RTH":
              base_r["Ext_Session"] = "RTH"
            else:
              # Anchor extended-hours change to official split-adjusted regular close from v8
              ref_rth = float(base_r.get("Price", 0.0) or ext_r.get("Ref_Close", 0.0))
              ext_px = float(ext_r["Price"])
              ext_chg = (ext_px - ref_rth) if ref_rth > 0 else float(ext_r["Change"])
              ext_pct = (ext_chg / ref_rth * 100.0) if ref_rth > 0 else float(ext_r["Change_Pct"])
              base_r["Price"] = ext_px
              base_r["Change"] = ext_chg
              base_r["Change_Pct"] = ext_pct
              base_r["Day_High"] = ext_r["Day_High"]
              base_r["Day_Low"] = ext_r["Day_Low"]
              base_r["Ext_Session"] = ext_r["Session"]
            merged_records[s_ep] = base_r
          elif base_r is not None:
            base_r["Ext_Session"] = "RTH"
            merged_records[s_ep] = base_r
          elif ext_r is not None:
            merged_records[s_ep] = {
              "Ticker": s_ep, "Price": ext_r["Price"], "Change": ext_r["Change"], "Change_Pct": ext_r["Change_Pct"],
              "Day_High": ext_r["Day_High"], "Day_Low": ext_r["Day_Low"],
              "TCT_Short_Sig": "NEW/EXT", "TCT_Sig_Bg": "#fef9c3", "TCT_Sig_Color": "#854d0e",
              "TCT_Priority": 3, "Score": 50, "RS_Diff": 0.0, "Ext_Session": ext_r["Session"]
            }
        live_records = merged_records
      ordered_syms = [s for s in active_live_syms if s in live_records]
      if live_sort == "Rank: Action Signal (Buy First)":
        ordered_syms = sorted(ordered_syms, key=lambda s: (live_records[s]["TCT_Priority"], -live_records[s]["Score"]))
      elif live_sort == "Rank: Day % Change (Gainers)":
        ordered_syms = sorted(ordered_syms, key=lambda s: live_records[s]["Change_Pct"], reverse=True)
      elif live_sort == "Rank: Day % Change (Losers)":
        ordered_syms = sorted(ordered_syms, key=lambda s: live_records[s]["Change_Pct"])
      elif live_sort == "Rank: Relative Strength vs S&P":
        ordered_syms = sorted(ordered_syms, key=lambda s: live_records[s]["RS_Diff"], reverse=True)
      elif live_sort == "Rank: Composite Score":
        ordered_syms = sorted(ordered_syms, key=lambda s: live_records[s]["Score"], reverse=True)

      if selected_live_folder == "Active Positions":
        tot_invested = sum(p["Shares"] * p["BuyPrice"] for p in positions)
        tot_value = sum(p["Shares"] * live_records.get(p["Ticker"], {}).get("Price", p["BuyPrice"]) for p in positions)
        daily_pnl = sum(p["Shares"] * live_records.get(p["Ticker"], {}).get("Change", 0.0) for p in positions)
        prev_val = tot_value - daily_pnl
        daily_pct = (daily_pnl / prev_val * 100.0) if prev_val > 0 else 0.0
        unreal_pnl = tot_value - tot_invested
        unreal_pct = (unreal_pnl / tot_invested * 100) if tot_invested else 0.0
        c_m1, c_m2, c_m3, c_m4 = st.columns(4)
        c_m1.metric("Invested Cost", f"${tot_invested:,.2f}")
        c_m2.metric("Market Value", f"${tot_value:,.2f}")
        c_m3.metric("Today P&L", f"${daily_pnl:+,.2f}", f"{daily_pct:+.2f}%")
        c_m4.metric("Unrealized P&L", f"${unreal_pnl:+,.2f}", f"{unreal_pct:+.2f}%")
        if positions:
          rows_html = ""
          for p in positions:
            sym = p["Ticker"]
            if sym not in live_records:
              continue
            d = live_records[sym]
            price, bp, shares = d["Price"], p["BuyPrice"], p["Shares"]
            pnl = (price - bp) * shares
            pnl_pct = ((price - bp) / bp) * 100
            clr = "#15803d" if pnl >= 0 else "#b91c1c"
            px_clr = "#15803d" if d["Change"] >= 0 else "#b91c1c"
            rule_status = f'<span class="badge {d["TCT_Badge"]}">{d["TCT_Short_Sig"]}</span>'
            if price <= p["StopLoss"]:
              rule_status = '<span class="badge badge-tct-sell">STOP HIT</span>'
            elif price >= p["Target15"] and not p.get("HalfSold", False):
              rule_status = '<span class="badge badge-tct-buy">+15% TRIM 50%</span>'
            elif price < d["EMA20_Val"]:
              rule_status = '<span class="badge badge-caution">< 20-EMA</span>'
            rows_html += (
              f'<tr><td>{rule_status}</td>'
              f'<td><a href="?inspect={sym}" target="_self" class="rt-sym-link">{sym}</a></td>'
              f'<td style="font-weight:800;"><a href="?rt_chart={sym}" target="_self" class="rt-price-link" style="color:{px_clr};">${price:,.2f}</a> <span style="font-size:0.74rem;color:{px_clr};">({d["Change_Pct"]:+.2f}%)</span></td>'
              f'<td>${bp:,.2f} <span style="font-size:0.72rem;color:#71717a;">({shares})</span></td>'
              f'<td style="color:{clr};font-weight:800;">${pnl:+,.2f} ({pnl_pct:+.2f}%)</td>'
              f'<td style="color:#b91c1c;font-weight:700;">${p["StopLoss"]:,.2f}</td>'
              f'<td style="color:#15803d;font-weight:700;">${p["Target15"]:,.2f}</td>'
              f'<td style="font-size:0.84rem;color:#52525b;">${d["EMA20_Val"]:,.2f}</td></tr>'
            )
          st.markdown(
            f'<table class="live-quote-table"><thead><tr><th>Status</th><th>Ticker</th><th>Price & Day %</th><th>Cost (Shs)</th><th>Unrealized P&L</th><th>Stop</th><th>+15% Tgt</th><th>20-EMA</th></tr></thead><tbody>{rows_html}</tbody></table>',
            unsafe_allow_html=True
          )
        else:
          st.info("No active positions tracked.")
      else:
        def build_half_table_html(sym_slice):
          rows_html = ""
          for sym in sym_slice:
            d = live_records[sym]
            chg, pct = d["Change"], d["Change_Pct"]
            color = "#15803d" if chg >= 0 else "#b91c1c"
            sign = "+" if chg >= 0 else "-"
            short_sig = d.get("TCT_Short_Sig", "UPTREND")
            sig_bg = d.get("TCT_Sig_Bg", "#dbeafe")
            sig_fg = d.get("TCT_Sig_Color", "#1e3a8a")
            rows_html += (
              f'<tr>'
              f'<td><span class="badge-pill-sig" style="background:{sig_bg};color:{sig_fg};">{short_sig}</span></td>'
              f'<td><a href="?inspect={sym}" target="_self" class="rt-sym-link" title="Open Dossier & AI Chat">{sym}</a></td>'
              f'<td style="font-weight:800;color:{color};"><a href="?rt_chart={sym}" target="_self" class="rt-price-link" style="color:{color};" title="Open Live Chart">{d["Price"]:,.2f}</a></td>'
              f'<td style="color:{color};font-weight:700;">{sign}{abs(chg):.2f} ({pct:+.2f}%)</td>'
              f'<td style="color:#15803d;font-weight:600;">{d["Day_High"]:,.2f}</td>'
              f'<td style="color:#b91c1c;font-weight:600;">{d["Day_Low"]:,.2f}</td>'
              f'</tr>'
            )
          px_hdr = "Pre/Post Price" if is_prepost_mode else "Price"
          chg_hdr = "Ext Chg ($ / %)" if is_prepost_mode else "Day Chg ($ / %)"
          return f'<table class="live-quote-table"><thead><tr><th>Signal</th><th>Symbol</th><th>{px_hdr}</th><th>{chg_hdr}</th><th>High</th><th>Low</th></tr></thead><tbody>{rows_html}</tbody></table>'

        if ordered_syms:
          mid = (len(ordered_syms) + 1) // 2
          left_table_html = build_half_table_html(ordered_syms[:mid])
          right_table_html = build_half_table_html(ordered_syms[mid:]) if ordered_syms[mid:] else ""
          st.markdown(f'<div class="live-board-grid"><div>{left_table_html}</div><div>{right_table_html}</div></div>', unsafe_allow_html=True)
          now_hkt = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%H:%M:%S HKT")
          st.caption(f"Tap Symbol for Full Dossier + AI Chat | Tap Price for Live Chart | Updated {now_hkt} | {live_regime['label']}")
        else:
          st.info("No symbols found in this watchlist.")

    if run_every_sec and hasattr(st, "fragment"):
      @st.fragment(run_every=run_every_sec)
      def _auto_refresh_fragment():
        render_live_watchboard_content()
      _auto_refresh_fragment()
    else:
      render_live_watchboard_content()

    if st.session_state.rt_chart_symbol:
      chart_sym = st.session_state.rt_chart_symbol
      st.markdown("---")
      ch_c1, ch_c2, ch_c3, ch_c4 = st.columns([4.0, 1.5, 1.6, 1.1])
      with ch_c1:
        st.markdown(f"### Live Chart: `{chart_sym}`")
      with ch_c2:
        with st.popover("Timeframe", use_container_width=True):
          rt_interval = st.radio(
            "Bar Interval", ["5", "15", "60", "240", "D"],
            format_func=lambda x: {"5": "5-Min", "15": "15-Min", "60": "1-Hour (BOS)", "240": "4-Hour", "D": "Daily"}[x],
            index=2, key="rt_tv_interval"
          )
      with ch_c3:
        if st.button(f"Open {chart_sym} Dossier", use_container_width=True):
          st.session_state.inspect_symbol = chart_sym
          st.rerun()
      with ch_c4:
        if st.button("Close", type="primary", use_container_width=True):
          st.session_state.rt_chart_symbol = None
          st.rerun()
      components.html(f"""
<div class="tradingview-widget-container" style="height:460px;width:100%;">
<div id="tradingview_rt_chart" style="height:448px;width:100%;"></div>
<script type="text/javascript" src="https://s3.tradingview.com/tv.js"></script>
<script type="text/javascript">
new TradingView.widget({{
"autosize": true, "symbol": "{chart_sym}", "interval": "{rt_interval}",
"timezone": "America/New_York", "theme": "light", "style": "1", "locale": "en",
"enable_publishing": false, "hide_top_toolbar": false, "save_image": false,
"studies": ["EMA@tv-basicstudies", "RSI@tv-basicstudies"],
"container_id": "tradingview_rt_chart"
}});
</script>
</div>
""", height=465)

  elif navigation == "Screener":
    st.markdown("<h1>Multi-Playbook & Stage 2 Market Screener</h1>", unsafe_allow_html=True)
    all_watchlist_syms = get_all_monitored_tickers()
    mcf_extra = GICS_SECTORS.get("Indexes, Commodities, Metals & Crypto", [])
    full_market_syms = list(dict.fromkeys([s for s_list in GICS_SECTORS.values() for s in s_list] + all_watchlist_syms))
    universe_mode = st.radio(
      "1. Scan Universe",
      [
        f"Expanded Market + Macro ({len(full_market_syms)} Assets)",
        f"My Watchlists + Macro ({len(list(dict.fromkeys(all_watchlist_syms + mcf_extra)))} Assets)",
        "Custom Sector Selection"
      ],
      horizontal=True
    )

    def get_target_universe(selected_secs):
      if universe_mode.startswith("My Watchlists"):
        return list(dict.fromkeys(all_watchlist_syms + mcf_extra))
      elif universe_mode.startswith("Expanded Market"):
        return full_market_syms
      return list(dict.fromkeys([s for sc in selected_secs for s in GICS_SECTORS[sc]]))

    def _save_screener_results(match_list, title_str):
      st.session_state.screener_matches = match_list
      st.session_state.screener_tickers = [m["Ticker"] for m in match_list]
      st.session_state.screener_title = title_str
      persist_ui_state()

    st.markdown("### 2. One-Tap Strategy Preset Scans")
    r1_c1, r1_c2, r1_c3, r1_c4 = st.columns(4)
    r2_c1, r2_c2, r2_c3, r2_c4 = st.columns(4)
    if r1_c1.button("Stage 2 Higher Low", use_container_width=True, type="primary"):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d.get("Is_Stage2_Higher_Low")], key=lambda x: -x["Score"]), "Stage 2 Higher Low")
    if r1_c2.button("150-MA Reversal Radar", use_container_width=True, type="primary"):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d.get("Is_150MA_Reversal_Radar")], key=lambda x: -x["Score"]), "150-MA Reversal Radar")
    if r1_c3.button("Pure Momentum Leaders", use_container_width=True):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d["Is_Pure_Momentum"]], key=lambda x: -x["RS_Diff"]), "Pure Momentum Leaders")
    if r1_c4.button("All BUY Triggers", use_container_width=True):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d["TCT_Priority"] == 0], key=lambda x: -x["Score"]), "All Immediate BUY Triggers")
    if r2_c1.button("TCT Bottom Boxes", use_container_width=True):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d["TCT_Valid_Range"]], key=lambda x: (x["TCT_Priority"], -x["R_Multiple"])), "TCT Bottom Boxes")
    if r2_c2.button("20-EMA Pullback & Coil", use_container_width=True):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d["Playbook_Cat"] == "SWING_PULLBACK"], key=lambda x: -x["Score"]), "20-EMA Pullback & Squeeze Coils")
    if r2_c3.button("20D & Gap Breakouts", use_container_width=True):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d["Playbook_Cat"] == "BREAKOUT"], key=lambda x: -x["Score"]), "20D & Gap Breakouts")
    if r2_c4.button("RSI-2 Oversold Bounce", use_container_width=True):
      s_data = fetch_batch_market_data(get_target_universe(list(GICS_SECTORS.keys())), account_size=settings["account_size"])
      _save_screener_results(sorted([d for d in s_data.values() if d["Is_Oversold_Swing"]], key=lambda x: x["RSI2"]), "RSI-2 Oversold Bounce")

    with st.expander("Custom Sector & Technical Filter Builder", expanded=False):
      f_col1, f_col2, f_col3 = st.columns([1.2, 1.4, 1.4])
      with f_col1:
        selected_sectors = [sec for sec in GICS_SECTORS.keys() if st.checkbox(sec, value=True, key=f"sec_{sec}")]
      with f_col2:
        s_rs = st.checkbox("Outperforming S&P 500 (RS Leader)", value=False)
        s1 = st.checkbox("RSI >= 55", value=False)
        s4 = st.checkbox("20-Day High Breakout (Volume Confirmed)", value=False)
        s7 = st.checkbox("Pullback Near 20D/50D EMA", value=False)
        s_st2 = st.checkbox("Stage 2 Higher Low Only", value=False)
      with f_col3:
        tct1 = st.checkbox("Action = BUY / SWING BUY", value=False)
        tct2 = st.checkbox("TCT Bottom Box Only", value=False)
        tct4 = st.checkbox("Reward-to-Risk >= 2.0R", value=False)
        tct5 = st.checkbox("Liquidity >= $50M/day", value=False)
        s_rev150 = st.checkbox("150-MA Reversal Radar", value=False)
      if st.button("Run Custom Filter Scan", type="primary"):
        s_data = fetch_batch_market_data(get_target_universe(selected_sectors), account_size=settings["account_size"])
        matches = []
        for t, d in s_data.items():
          if s_rs and not d["RS_Leader"]: continue
          if s1 and d["RSI"] < 55: continue
          if s4 and not d["Is_Breakout"]: continue
          if s7 and not d["Pullback_EMA50"]: continue
          if s_st2 and not d.get("Is_Stage2_Higher_Low"): continue
          if s_rev150 and not d.get("Is_150MA_Reversal_Radar"): continue
          if tct1 and d["TCT_Priority"] != 0: continue
          if tct2 and not d["TCT_Valid_Range"]: continue
          if tct4 and not d["TCT_2R_Pass"]: continue
          if tct5 and not d["TCT_Liq_50M"]: continue
          matches.append(d)
        res_l = sorted(matches, key=lambda x: (x["TCT_Priority"], -x["Score"]))
        _save_screener_results(res_l, f"Custom Filter Scan ({len(res_l)} Matches)")

    if st.session_state.screener_matches is None and st.session_state.get("screener_tickers") is not None:
      saved_tks = st.session_state.get("screener_tickers", [])
      if saved_tks:
        restored_data = fetch_batch_market_data(saved_tks, account_size=settings["account_size"])
        st.session_state.screener_matches = [restored_data[tk] for tk in saved_tks if tk in restored_data]
      else:
        st.session_state.screener_matches = []
    if st.session_state.screener_matches is not None:
      st.markdown("---")
      matches = st.session_state.screener_matches
      st.markdown(f"### {st.session_state.screener_title or 'Scan Results'} ({len(matches)} Found)")
      target_add_folder = st.selectbox("Add selected stocks to folder:", list(watchlists.keys()), index=1, key="sc_target_folder")
      for m in matches:
        c1, c2, c3, c4 = st.columns([3.4, 2.7, 1.7, 1.1])
        sign_m = "+" if m["Change"] >= 0 else "-"
        with c1:
          st.markdown(
            f'<div><a href="?inspect={m["Ticker"]}" target="_self" class="ticker-link">{m["Ticker"]}</a> '
            f'<span class="badge {m["TCT_Badge"]}">{m["TCT_Short_Sig"]}</span> '
            f'<span class="badge badge-rs-lag">Fund {m.get("Fund_Score", 70)} | Comp {m["Score"]}</span></div>'
            f'<div class="num" style="font-size:0.82rem;color:#52525b;margin-top:2px;">'
            f'${m["Price"]:,.2f} (<span style="color:{"#15803d" if m["Change"] >= 0 else "#b91c1c"};font-weight:700;">'
            f'{sign_m}${abs(m["Change"]):.2f} / {m["Change_Pct"]:+.2f}%</span>) | {m["TCT_Model"]}</div>'
            f'<div style="font-size:0.75rem;color:#475569;margin-top:2px;">{m["TCT_Explain"]}</div>',
            unsafe_allow_html=True
          )
        with c2:
          st.markdown(
            f'<div class="num" style="font-size:0.78rem;line-height:1.45;">'
            f'<b>Trigger:</b> ${m["BOS_Level"]:,.2f}<br>'
            f'<b>Target:</b> <span style="color:#15803d;font-weight:700;">${m["Target_Price"]:,.2f} (+{m["Target_Pct"]:.1f}%)</span><br>'
            f'<b>Stop:</b> <span style="color:#b91c1c;font-weight:700;">${m["Stop_Price"]:,.2f} ({m["Stop_Pct"]:.1f}%)</span> | <b>{m["R_Multiple"]:.1f}R</b> | {m["Shares_05Pct"]} shs</div>',
            unsafe_allow_html=True
          )
        with c3:
          st.plotly_chart(render_sparkline(m["Sparkline"], m["Change"] >= 0), use_container_width=False)
        with c4:
          if st.button("Add", use_container_width=True, key=f"add_sc_{m['Ticker']}"):
            if m["Ticker"] not in watchlists[target_add_folder]:
              watchlists[target_add_folder].append(m["Ticker"])
              sync_file_to_github(watchlists, DATA_FILE)
              st.success("Synced.")
          if st.button("+ Options", use_container_width=True, key=f"opt_sc_{m['Ticker']}"):
            if "Options Radar" not in watchlists:
              watchlists["Options Radar"] = []
            if m["Ticker"] not in watchlists["Options Radar"]:
              watchlists["Options Radar"].insert(0, m["Ticker"])
              sync_file_to_github(watchlists, DATA_FILE)
            st.toast(f"Added {m['Ticker']} to Options Radar")

  elif navigation == "Watchlist":
    st.markdown("<h1>Watchlists & Multi-Playbook Action Tickets</h1>", unsafe_allow_html=True)
    wl_keys = list(watchlists.keys())
    default_wl_idx = wl_keys.index(st.session_state.get("wl_folder_radio")) if st.session_state.get("wl_folder_radio") in wl_keys else 0
    folder = st.radio("Select Watchlist Folder", wl_keys, index=default_wl_idx, horizontal=True)
    if folder != st.session_state.get("wl_folder_radio"):
      st.session_state.wl_folder_radio = folder
      persist_ui_state()
    if folder == "Active Positions":
      render_active_positions_manager(key_prefix="wl_ap")
    else:
      symbols = watchlists.get(folder, [])
      col_add, col_sort, col_ed = st.columns([2.6, 2.2, 1.2])
      with col_add:
        c_in, c_btn = st.columns([3, 1])
        wl_in_key = f"wl_add_in_{folder}"
        def _commit_wl_add():
          raw_s = st.session_state.get(wl_in_key, "").upper().strip()
          if raw_s:
            added_any = False
            for tk in [x.strip() for x in raw_s.replace(",", " ").split() if x.strip()]:
              if tk not in watchlists[folder]:
                watchlists[folder].append(tk)
                added_any = True
            if added_any:
              sync_file_to_github(watchlists, DATA_FILE)
              st.toast(f"Added {raw_s} to {folder}")
            try:
              st.session_state[wl_in_key] = ""
            except Exception:
              pass
        c_in.text_input("Add symbol", placeholder=f"Add to {folder} (e.g. AVGO)", label_visibility="collapsed", key=wl_in_key, on_change=_commit_wl_add)
        c_btn.button("+ Add", use_container_width=True, key=f"wl_add_btn_{folder}", on_click=_commit_wl_add)
      with col_sort:
        sort_by = st.selectbox(
          "Sort By",
          [
            "Saved Order (My Custom Sequence)",
            "Action Signal (Buy Now First)",
            "Relative Strength vs S&P 500",
            "Composite Score (High -> Low)",
            "Fundamental Score (High -> Low)",
            "Reward-to-Risk Ratio (High -> Low)",
            "Day % Change (High -> Low)",
            "Alphabetical (A -> Z)"
          ],
          index=0, label_visibility="collapsed"
        )
      with col_ed:
        show_reorder = st.checkbox("Edit / Reorder", value=False)
      if show_reorder:
        render_watchlist_reorder_panel(folder, key_prefix="wl_ed")

      wf1, wf2, wf3, wf4, wf5, wf6, wf7, wf8 = st.columns(8)
      for btn_c, lbl, code in [
        (wf1, "Stage 2 HL", "STAGE2_HL"), (wf2, "150MA Radar", "REV150"),
        (wf3, "Momentum", "MOMENTUM"), (wf4, "Buy Triggers", "BUY"),
        (wf5, "TCT Bottoms", "TCT"), (wf6, "Swings", "SWING"),
        (wf7, "<150MA Cut", "CUT150"), (wf8, "Show All", "ALL")
      ]:
        if btn_c.button(lbl, use_container_width=True, type="primary" if st.session_state.wl_preset_filter == code else "secondary"):
          st.session_state.wl_preset_filter = code; persist_ui_state(); st.rerun()

      pills_html = "".join([f'<a href="?inspect={s}" target="_self" class="pill">{i + 1}. {s}</a>' for i, s in enumerate(symbols)])
      st.markdown(f"<div style='margin:6px 0;'>{pills_html}</div>", unsafe_allow_html=True)

      data_dict = fetch_batch_market_data(symbols, account_size=settings["account_size"])
      earnings_map = fetch_upcoming_earnings_map(symbols)
      display_symbols = [s for s in symbols if s in data_dict]
      flt = st.session_state.wl_preset_filter
      if flt == "STAGE2_HL": display_symbols = [s for s in display_symbols if data_dict[s].get("Is_Stage2_Higher_Low")]
      elif flt == "REV150": display_symbols = [s for s in display_symbols if data_dict[s].get("Is_150MA_Reversal_Radar")]
      elif flt == "MOMENTUM": display_symbols = [s for s in display_symbols if data_dict[s]["Is_Pure_Momentum"]]
      elif flt == "BUY": display_symbols = [s for s in display_symbols if data_dict[s]["TCT_Priority"] == 0]
      elif flt == "TCT": display_symbols = [s for s in display_symbols if data_dict[s]["TCT_Valid_Range"]]
      elif flt == "SWING": display_symbols = [s for s in display_symbols if data_dict[s]["Playbook_Cat"] == "SWING_PULLBACK"]
      elif flt == "CUT150": display_symbols = [s for s in display_symbols if data_dict[s].get("Below_SMA150")]

      if sort_by == "Action Signal (Buy Now First)":
        display_symbols = sorted(display_symbols, key=lambda s: (data_dict[s]["TCT_Priority"], -data_dict[s]["Score"]))
      elif sort_by == "Relative Strength vs S&P 500":
        display_symbols = sorted(display_symbols, key=lambda s: data_dict[s]["RS_Diff"], reverse=True)
      elif sort_by == "Composite Score (High -> Low)":
        display_symbols = sorted(display_symbols, key=lambda s: data_dict[s]["Score"], reverse=True)
      elif sort_by == "Fundamental Score (High -> Low)":
        display_symbols = sorted(display_symbols, key=lambda s: data_dict[s].get("Fund_Score", 70), reverse=True)
      elif sort_by == "Reward-to-Risk Ratio (High -> Low)":
        display_symbols = sorted(display_symbols, key=lambda s: data_dict[s]["R_Multiple"], reverse=True)
      elif sort_by == "Day % Change (High -> Low)":
        display_symbols = sorted(display_symbols, key=lambda s: data_dict[s]["Change_Pct"], reverse=True)
      elif sort_by == "Alphabetical (A -> Z)":
        display_symbols = sorted(display_symbols)

      if not display_symbols:
        st.info("No stocks matched that filter in this folder. Tap Show All above to reset.")

      # Tight Style A 2-Column Editorial Cards (~35% tighter vertical height)
      left_c, right_c = st.columns(2)
      for idx, sym in enumerate(display_symbols):
        d = data_dict[sym]
        sign_w = "+" if d["Change"] >= 0 else "-"
        rs_html = (
          f'<span class="badge badge-rs-lead" style="margin-left:4px;">RS {d["RS_Diff"]:+.1f}%</span>'
          if d["RS_Leader"]
          else f'<span class="badge badge-rs-lag" style="margin-left:4px;">RS {d["RS_Diff"]:+.1f}%</span>'
        )
        earn_html = ""
        if sym in earnings_map:
          days_left, dt_s, dt_sess = earnings_map[sym]
          if days_left <= 14:
            s_lbl = f" {dt_sess}" if dt_sess and dt_sess != "TBD" else ""
            earn_html = f'<span class="badge badge-earn-warn" style="margin-left:4px;">EARN {days_left}d ({dt_s}{s_lbl})</span>'
        chg_clr = "#15803d" if d["Change"] >= 0 else "#b91c1c"
        with (left_c if idx % 2 == 0 else right_c):
          st.markdown(
            f'<div class="stock-card">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;">'
            f'<div><a href="?inspect={d["Ticker"]}" target="_self" class="ticker-link">{d["Ticker"]}</a> '
            f'<span class="badge {d["TCT_Badge"]}" style="margin-left:4px;">{d["TCT_Short_Sig"]}</span>'
            f'{rs_html}{earn_html}</div>'
            f'<div class="num" style="text-align:right;">'
            f'<span style="font-size:1.10rem;font-weight:800;">${d["Price"]:,.2f}</span> '
            f'<span style="font-size:0.78rem;color:{chg_clr};font-weight:700;">{sign_w}${abs(d["Change"]):.2f} ({d["Change_Pct"]:+.2f}%)</span> '
            f'<span style="font-size:0.86rem;font-weight:800;color:#c5a059;margin-left:6px;">SC {d["Score"]}</span>'
            f'</div></div>'
            f'<div class="trade-ticket">'
            f'<div style="display:flex;justify-content:space-between;color:#0f291e;font-weight:700;margin-bottom:2px;">'
            f'<span>{d["TCT_Model"]}</span><span>R/R {d["R_Multiple"]:.1f}R | Fund {d.get("Fund_Score", 70)}/100</span></div>'
            f'<div style="display:flex;justify-content:space-between;">'
            f'<span><b>Trig:</b> ${d["BOS_Level"]:,.2f}</span>'
            f'<span><b>Tgt:</b> <span style="color:#15803d;font-weight:700;">${d["Target_Price"]:,.2f}</span> (+{d["Target_Pct"]:.1f}%)</span>'
            f'<span><b>Stp:</b> <span style="color:#b91c1c;font-weight:700;">${d["Stop_Price"]:,.2f}</span> ({d["Stop_Pct"]:.1f}%)</span>'
            f'<span><b>Size:</b> {d["Shares_05Pct"]} shs</span></div></div>'
            f'<div class="num" style="display:flex;justify-content:space-between;margin-top:5px;font-size:0.71rem;color:#52525b;">'
            f'<span>H/L ${d["Day_High"]:,.2f}/${d["Day_Low"]:,.2f}</span>'
            f'<span>RSI {d["RSI"]:.0f}/{d["RSI2"]:.0f}</span>'
            f'<span>RV30 {d.get("RV30_Pct", 38):.0f}%</span>'
            f'<span>EMA50 ${d["EMA50_Val"]:,.2f}</span></div></div>',
            unsafe_allow_html=True
          )

  elif navigation == "Commodities, Metals, Crypto & FX":
    st.markdown("<h1>Commodities, Precious Metals, Crypto & FX</h1>", unsafe_allow_html=True)
    st.caption("Click any symbol to open its full candlestick chart, 20/50/150-MA overlays, and AI chat.")
    METALS_GROUP = {
      "Gold Futures (USD/oz)": "GC=F", "Silver Futures (USD/oz)": "SI=F",
      "Copper Futures (USD/lb)": "HG=F", "Platinum Futures (USD/oz)": "PL=F",
      "SPDR Gold Trust (GLD)": "GLD", "iShares Silver Trust (SLV)": "SLV"
    }
    COMMODITIES_GROUP = {
      "WTI Crude Oil (USD/bbl)": "CL=F", "Brent Crude Oil (USD/bbl)": "BZ=F",
      "Natural Gas (USD/MMBtu)": "NG=F", "Global X Uranium ETF (URA)": "URA",
      "Wheat Futures (USc/bu)": "ZW=F", "Corn Futures (USc/bu)": "ZC=F",
      "Soybeans Futures (USc/bu)": "ZS=F", "US Oil Fund ETF (USO)": "USO"
    }
    CRYPTO_GROUP = {
      "Bitcoin (BTC/USD)": "BTC-USD", "Ethereum (ETH/USD)": "ETH-USD",
      "XRP (XRP/USD)": "XRP-USD", "Solana (SOL/USD)": "SOL-USD"
    }
    FX_GROUP = {
      "US Dollar Index (DXY)": "DX-Y.NYB", "USD / JPY": "JPY=X", "EUR / USD": "EURUSD=X"
    }
    all_mcf_syms = (
      list(METALS_GROUP.values()) + list(COMMODITIES_GROUP.values())
      + list(CRYPTO_GROUP.values()) + list(FX_GROUP.values())
    )
    mcf_data = fetch_batch_market_data(all_mcf_syms, account_size=settings["account_size"])
    live_mcf_v8 = fetch_v8_quotes_batch(tuple(all_mcf_syms), refresh_bucket=int(time.time() // 45))
    for sym_m, q_m in live_mcf_v8.items():
      if sym_m in mcf_data:
        m_copy = dict(mcf_data[sym_m])
        m_copy["Price"] = q_m["Price"]
        m_copy["Change"] = q_m["Change"]
        m_copy["Change_Pct"] = q_m["Change_Pct"]
        m_copy["Day_High"] = q_m["Day_High"]
        m_copy["Day_Low"] = q_m["Day_Low"]
        mcf_data[sym_m] = m_copy

    def render_asset_group(group_dict):
      c1, c2 = st.columns(2)
      for idx, (title, sym) in enumerate(group_dict.items()):
        if sym in mcf_data:
          m = mcf_data[sym]
          decimals = 4 if sym in ("EURUSD=X", "XRP-USD", "HG=F") else (3 if sym == "NG=F" else 2)
          prefix_u = "" if sym in ("ZW=F", "ZC=F", "ZS=F", "DX-Y.NYB", "JPY=X", "EURUSD=X") else "$"
          sign_m = "+" if m["Change"] >= 0 else "-"
          with (c1 if idx % 2 == 0 else c2):
            st.markdown(
              f'<div class="stock-card"><div style="display:flex;justify-content:space-between;align-items:center;">'
              f'<div style="font-size:0.72rem;color:#64748b;text-transform:uppercase;font-weight:700;">{title}</div>'
              f'<span class="badge {m["TCT_Badge"]}">{m["TCT_Short_Sig"]}</span></div>'
              f'<div class="num" style="display:flex;justify-content:space-between;align-items:baseline;margin-top:4px;">'
              f'<div><a href="?inspect={sym}" target="_self" class="ticker-link">{sym}</a>'
              f'<span style="font-size:1.22rem;font-weight:800;color:#0f291e;margin-left:8px;">{prefix_u}{m["Price"]:,.{decimals}f}</span>'
              f'<span style="font-size:0.84rem;color:{"#15803d" if m["Change"] >= 0 else "#b91c1c"};font-weight:700;margin-left:5px;">'
              f'{sign_m}{prefix_u}{abs(m["Change"]):.{decimals}f} ({m["Change_Pct"]:+.2f}%)</span></div>'
              f'<span class="badge {m["Badge"]}">{m["State"]}</span></div>'
              f'<div class="trade-ticket"><div style="display:flex;justify-content:space-between;">'
              f'<span><b>Trig:</b> {prefix_u}{m["BOS_Level"]:,.{decimals}f}</span>'
              f'<span><b>Tgt:</b> <b style="color:#15803d;">{prefix_u}{m["Target_Price"]:,.{decimals}f}</b> (+{m["Target_Pct"]:.1f}%)</span>'
              f'<span><b>Stp:</b> <b style="color:#b91c1c;">{prefix_u}{m["Stop_Price"]:,.{decimals}f}</b> ({m["Stop_Pct"]:.1f}%)</span>'
              f'<span><b>{m["R_Multiple"]:.1f}R</b></span></div></div></div>',
              unsafe_allow_html=True
            )

    st.subheader("1. Precious & Industrial Metals")
    render_asset_group(METALS_GROUP)
    st.markdown("---")
    st.subheader("2. Energy & Major Commodities (Oil, Gas, Uranium & Grains)")
    render_asset_group(COMMODITIES_GROUP)
    st.markdown("---")
    st.subheader("3. Cryptocurrencies")
    render_asset_group(CRYPTO_GROUP)
    st.markdown("---")
    st.subheader("4. Currencies & US Dollar Index")
    render_asset_group(FX_GROUP)

  elif navigation == "Asia & Europe Macro & Puts Radar":
    st.markdown("<h1>Asia & Europe Macro & Puts Radar</h1>", unsafe_allow_html=True)
    st.caption(
      "Dual-layer monitor pairing each local benchmark index + USD currency stress gauge with its tradable US-listed ETF "
      "and Put Timing Guard. Click any ETF or Index symbol to inspect its daily candlestick chart."
    )
    ae_etfs = list(dict.fromkeys([m["etf"] for m in ASIA_EUROPE_MARKETS] + [m["alt_etf"] for m in ASIA_EUROPE_MARKETS if m["alt_etf"]]))
    ae_indices = list(dict.fromkeys([m["index"] for m in ASIA_EUROPE_MARKETS]))
    ae_fxs = list(dict.fromkeys([m["fx"] for m in ASIA_EUROPE_MARKETS]))
    oil_syms = ["CL=F", "BZ=F"]

    ae_etf_data = fetch_batch_market_data(ae_etfs, account_size=settings["account_size"])
    ae_v8_map = fetch_v8_quotes_batch(tuple(list(dict.fromkeys(ae_indices + ae_fxs + oil_syms))), refresh_bucket=int(time.time() // 60))

    # Top Oil + High-Thinking AI Analyst Bar
    wti_q = ae_v8_map.get("CL=F") or {"Price": 0.0, "Change_Pct": 0.0}
    brent_q = ae_v8_map.get("BZ=F") or {"Price": 0.0, "Change_Pct": 0.0}
    top_ae1, top_ae2, top_ae3 = st.columns([1.4, 1.4, 2.2])
    top_ae1.metric("WTI Crude (CL=F)", f"${wti_q['Price']:,.2f}", f"{wti_q['Change_Pct']:+.2f}%")
    top_ae2.metric("Brent Crude (BZ=F)", f"${brent_q['Price']:,.2f}", f"{brent_q['Change_Pct']:+.2f}%")
    with top_ae3:
      run_ae_ai_btn = st.button(
        "Run High-Thinking Asia & Europe Puts Analysis (Flash · High Thinking)",
        type="primary", use_container_width=True, key="btn_run_ae_ai"
      )

    if run_ae_ai_btn:
      ae_lines = [f"WTI Crude: ${wti_q['Price']:.2f} ({wti_q['Change_Pct']:+.2f}%) | Brent Crude: ${brent_q['Price']:.2f} ({brent_q['Change_Pct']:+.2f}%) | DXY: {macro_data.get('DXY', (0,0,0))[0]:.2f}"]
      for mkt in ASIA_EUROPE_MARKETS:
        idx_q = ae_v8_map.get(mkt["index"].upper()) or {}
        fx_q = ae_v8_map.get(mkt["fx"].upper()) or {}
        etf_r = ae_etf_data.get(mkt["etf"]) or {}
        sig_l, _, sig_n = classify_intl_put_signal(etf_r)
        ae_lines.append(
          f"{mkt['name']}: Local {mkt['index_lbl']} ({mkt['index']})={idx_q.get('Price', 0):,.2f} ({idx_q.get('Change_Pct', 0):+.2f}%), "
          f"{mkt['fx_lbl']}={fx_q.get('Price', 0):,.4f} ({fx_q.get('Change_Pct', 0):+.2f}%), "
          f"US ETF {mkt['etf']}=${etf_r.get('Price', 0):,.2f} ({etf_r.get('Change_Pct', 0):+.2f}%), "
          f"EMA20=${etf_r.get('EMA20_Val', 0):,.2f}, EMA50=${etf_r.get('EMA50_Val', 0):,.2f}, SMA150=${etf_r.get('SMA150_Val', 0):,.2f}, "
          f"RSI14={etf_r.get('RSI', 50):.1f}, RSI2={etf_r.get('RSI2', 50):.0f}, PutLiq={mkt['put_liq']}, Guard={sig_l}"
        )
      ae_prompt = (
        "Perform a deep macro + technical audit of Hong Kong/China, Japan, South Korea, Taiwan, India, Indonesia, Thailand, Vietnam, and Europe "
        "using live Google Search grounding and the live index, FX, oil, and US ETF data below.\n"
        "1. Macro Stress Ranking: Rank which countries face the sharpest combination of oil-driven inflation, currency depreciation, capital flight, and central bank policy traps right now.\n"
        "2. Chart & Put Timing Guard: Separate markets in clean Stage 4 breakdown / 20-EMA rejection (high-probability put setups) from markets that are short-term oversold and vulnerable to vicious short-covering squeezes.\n"
        "3. Top 2–3 Directional Put Candidates (1–3 Month Single-Leg Puts on Liquid US ETFs Only — EWY, EWJ, EWT, INDA, FXI, FEZ, VGK): Specify exact ETF, entry trigger (or bounce zone to wait for), invalidation stop level, target zone, and liquidity warning for thin ETFs (EIDO/THD/VNM)."
      )
      with st.spinner("Running Flash (High Thinking) + Live Google Search across Asia & Europe..."):
        ae_rep = query_gemini_copilot(
          ae_prompt, [], "\n".join(ae_lines),
          model_pref="gemini-3.8-flash", thinking_level="HIGH", enable_search=True
        )
        st.session_state["asia_eu_ai_report"] = ae_rep
        st.session_state["asia_eu_ai_report_title"] = f"Asia & Europe Macro & Puts Audit ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
        st.rerun()

    if st.session_state.get("asia_eu_ai_report"):
      st.markdown(
        f'<div style="background:#ffffff;border:2px solid #0f291e;border-radius:10px;padding:16px 22px;margin:8px 0 14px 0;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #e2dcd0;padding-bottom:6px;margin-bottom:10px;">'
        f'<span style="font-family:Newsreader,serif;font-size:1.25rem;font-weight:700;color:#0f291e;">{st.session_state.get("asia_eu_ai_report_title", "Asia & Europe Analysis")}</span>'
        f'<span class="badge badge-tct-buy">FLASH · HIGH THINKING</span></div>',
        unsafe_allow_html=True
      )
      st.markdown(st.session_state["asia_eu_ai_report"])
      st.markdown("</div>", unsafe_allow_html=True)
      if st.button("Close Analysis Reader", key="close_ae_ai_rep"):
        st.session_state["asia_eu_ai_report"] = ""
        st.rerun()

    st.markdown("---")
    ae_c1, ae_c2 = st.columns(2)
    for i_m, mkt in enumerate(ASIA_EUROPE_MARKETS):
      etf_s = mkt["etf"]
      etf_r = ae_etf_data.get(etf_s)
      idx_q = ae_v8_map.get(mkt["index"].upper())
      fx_q = ae_v8_map.get(mkt["fx"].upper())
      sig_lbl, sig_bdg, sig_note = classify_intl_put_signal(etf_r)
      idx_txt = f"{idx_q['Price']:,.1f} ({idx_q['Change_Pct']:+.2f}%)" if idx_q else "N/A"
      idx_clr = "#15803d" if (idx_q and idx_q["Change"] >= 0) else "#b91c1c"
      fx_dec = 4 if mkt["fx"] == "EURUSD=X" else (0 if mkt["fx"] in ("IDR=X", "VND=X", "KRW=X") else 2)
      fx_txt = f"{fx_q['Price']:,.{fx_dec}f} ({fx_q['Change_Pct']:+.2f}%)" if fx_q else "N/A"
      etf_px_txt = f"${etf_r['Price']:,.2f} ({etf_r['Change_Pct']:+.2f}%)" if etf_r else "N/A"
      etf_clr = "#15803d" if (etf_r and etf_r["Change"] >= 0) else "#b91c1c"
      ema_line = (
        f"EMA20 ${etf_r['EMA20_Val']:,.2f} | EMA50 ${etf_r['EMA50_Val']:,.2f} | SMA150 ${etf_r['SMA150_Val']:,.2f} | RSI2 {etf_r.get('RSI2', 50):.0f}"
        if etf_r else "Loading moving averages..."
      )
      alt_link = f' / <a href="?inspect={mkt["alt_etf"]}" target="_self" class="ticker-link" style="font-size:0.92rem;">{mkt["alt_etf"]}</a>' if mkt["alt_etf"] else ""
      with (ae_c1 if i_m % 2 == 0 else ae_c2):
        st.markdown(
          f'<div class="stock-card">'
          f'<div style="display:flex;justify-content:space-between;align-items:center;">'
          f'<span style="font-size:0.74rem;font-weight:800;color:#64748b;text-transform:uppercase;">{mkt["region"]} · {mkt["name"]}</span>'
          f'<span class="badge {sig_bdg}">{sig_lbl}</span></div>'
          f'<div class="num" style="display:flex;justify-content:space-between;align-items:baseline;margin-top:5px;">'
          f'<div>US ETF: <a href="?inspect={etf_s}" target="_self" class="ticker-link">{etf_s}</a>{alt_link} '
          f'<span style="font-weight:800;color:{etf_clr};margin-left:5px;">{etf_px_txt}</span></div>'
          f'<span style="font-size:0.70rem;color:#475569;">Puts: <b>{mkt["put_liq"]}</b></span></div>'
          f'<div class="trade-ticket">'
          f'<div style="display:flex;justify-content:space-between;">'
          f'<span><b>{mkt["index_lbl"]}:</b> <a href="?inspect={mkt["index"]}" target="_self" style="color:{idx_clr};font-weight:700;text-decoration:none;">{idx_txt}</a></span>'
          f'<span><b>{mkt["fx_lbl"]}:</b> <b>{fx_txt}</b></span></div>'
          f'<div style="font-size:0.72rem;color:#334155;margin-top:3px;">{ema_line}</div>'
          f'<div style="font-size:0.72rem;color:#475569;margin-top:2px;"><i>{sig_note}</i></div>'
          f'</div></div>',
          unsafe_allow_html=True
        )
        if st.button(f"+ Send {etf_s} to Options Radar", key=f"ae_opt_{etf_s}_{i_m}", use_container_width=True):
          if "Options Radar" not in watchlists:
            watchlists["Options Radar"] = []
          if etf_s not in watchlists["Options Radar"]:
            watchlists["Options Radar"].insert(0, etf_s)
            sync_file_to_github(watchlists, DATA_FILE)
          st.toast(f"Added {etf_s} to Options Radar")

  elif navigation == "News & Earnings":
    st.markdown("<h1>News & Catalyst Monitor</h1>", unsafe_allow_html=True)
    n_col1, n_col2 = st.columns([2, 1])
    tracked_symbols = get_all_monitored_tickers()
    with n_col1:
      n_tab1, n_tab2, n_tab3 = st.tabs([
        f"Watchlist News ({len(tracked_symbols)})",
        "General Market News",
        "Commodities, Metals & Crypto"
      ])
      with n_tab1:
        pool_articles = fetch_watchlist_news_pool(tracked_symbols, max_items=settings["news_limit"], max_age_hours=settings["max_news_age_hours"])
        if pool_articles:
          _render_news_box(pool_articles, show_ticker=True)
      with n_tab2:
        mkt_articles = fetch_google_news_rss("US stock market news", max_items=settings["news_limit"], max_age_hours=settings["max_news_age_hours"])
        if mkt_articles:
          _render_news_box(mkt_articles, show_ticker=False)
      with n_tab3:
        mcf_articles = fetch_metals_crypto_fx_news(max_items=settings["news_limit"], max_age_hours=settings["max_news_age_hours"])
        if mcf_articles:
          _render_news_box(mcf_articles, show_ticker=True)
    with n_col2:
      ec1, ec2 = st.columns([2.4, 1.0])
      ec1.subheader("Upcoming Earnings (30d)")
      force_earn_ref = ec2.button("Refresh", use_container_width=True, key="ref_earn_now_btn")
      earnings_map = fetch_upcoming_earnings_map(tracked_symbols, days_ahead=30, force_refresh=force_earn_ref)
      store_e = st.session_state.get("earnings_cache_store", {})
      e_meta = {}
      if isinstance(store_e, dict):
        for _v in store_e.values():
          if isinstance(_v, dict) and _v.get("meta"):
            e_meta = _v["meta"]
      if earnings_map:
        rows = sorted(
          [{
            "Ticker": s,
            "Earnings Date": dt_str,
            "Session": sess,
            "Countdown": ("TODAY" if days_left == 0 else f"{days_left}d"),
            "_sort": (days_left, s)
          } for s, (days_left, dt_str, sess) in earnings_map.items()],
          key=lambda x: x["_sort"]
        )
        st.dataframe(
          pd.DataFrame([{"Ticker": r["Ticker"], "Earnings Date": r["Earnings Date"], "Session": r["Session"], "In": r["Countdown"]} for r in rows]),
          use_container_width=True, hide_index=True
        )
      else:
        st.info("No confirmed upcoming earnings within the next 30 days across your tracked watchlists.")
      src_txt = f"{e_meta.get('source', 'Nasdaq + Yahoo')} · {e_meta.get('total_market_events', 0)} market events · Updated {e_meta.get('updated_hkt', 'now')}" if e_meta else "Source: Nasdaq Earnings Calendar + Yahoo Fallback (Next 30 Days)"
      st.caption(src_txt)

  elif navigation == "Settings":
    st.markdown("<h1>Settings & Strategy Calibration</h1>", unsafe_allow_html=True)
    s_col1, s_col2 = st.columns(2)
    with s_col1:
      st.subheader("1. Account Risk & Composite Score Weights")
      acc_val = st.number_input("Total Trading Account Size ($ USD) — For 0.5% Risk Share Sizing", min_value=1000, max_value=50000000, value=int(settings.get("account_size", 100000)), step=5000)
      news_lim = st.slider("Max News Headlines in Scrollable Feed", 20, 100, int(settings.get("news_limit", 60)), 10)
      max_age_h = st.slider("Strict News Age Cutoff (Hours)", 24, 120, int(settings.get("max_news_age_hours", 72)), 12)
      w_f = st.slider("Real Fundamentals Weight (%)", 0, 100, int(settings.get("w_fund", 40)))
      w_t = st.slider("Technical Trend Weight (%)", 0, 100, int(settings.get("w_tech", 40)))
      w_m = st.slider("Momentum & Breakout Weight (%)", 0, 100, int(settings.get("w_mom", 20)))
      if st.button("Save Account & Scoring Settings", type="primary", use_container_width=True):
        settings.update({"account_size": acc_val, "news_limit": news_lim, "max_news_age_hours": max_age_h, "w_fund": w_f, "w_tech": w_t, "w_mom": w_m})
        ok_s, msg_s = sync_file_to_github(settings, SETTINGS_FILE)
        st.session_state.live_refresh_nonce = int(st.session_state.get("live_refresh_nonce", 0)) + 1
        st.success(f"Settings saved ({msg_s})")

      st.markdown("---")
      st.subheader("AI Model & Thinking Engine (AI Macro & Stock Dossier)")
      st.caption("Global engine applied automatically to both the AI Macro & Trade Co-Pilot tab and the Stock Dossier inline chat.")
      cur_m_lbl, _, cur_t_lbl, _, cur_ws = get_active_ai_config()
      ai_c1, ai_c2 = st.columns(2)
      sel_ai_model = ai_c1.selectbox(
        "AI Model",
        AI_MODEL_CHOICES,
        index=AI_MODEL_CHOICES.index(cur_m_lbl),
        format_func=lambda x: f"{x} ({AI_MODEL_ID_MAP[x]})",
        key="set_ai_model_sel"
      )
      sel_ai_think = ai_c2.selectbox(
        "Thinking Mode",
        AI_THINKING_CHOICES,
        index=AI_THINKING_CHOICES.index(cur_t_lbl),
        key="set_ai_think_sel"
      )
      sel_ai_ws = st.checkbox("Enable Live Google Search Grounding", value=cur_ws, key="set_ai_ws_chk")
      curr_api_k = get_gemini_api_key()
      if curr_api_k:
        st.caption("API Key Status: **GEMINI_API_KEY Connected**")
      else:
        st.warning('GEMINI_API_KEY not found. Add GEMINI_API_KEY = "AIzaSy..." in Streamlit Secrets or enter it in AI Macro tab.')
      ab1, ab2 = st.columns(2)
      if ab1.button("Save AI Engine Settings", type="primary", use_container_width=True, key="set_save_ai_btn"):
        settings.update({
          "ai_model": sel_ai_model,
          "ai_thinking_mode": sel_ai_think,
          "ai_web_search": bool(sel_ai_ws)
        })
        ok_a, msg_a = sync_file_to_github(settings, SETTINGS_FILE)
        st.success(f"Active AI set to {sel_ai_model} ({AI_MODEL_ID_MAP[sel_ai_model]}) | {sel_ai_think} ({msg_a})")
      if ab2.button("Test AI Connection", use_container_width=True, key="set_test_ai_btn"):
        settings.update({
          "ai_model": sel_ai_model,
          "ai_thinking_mode": sel_ai_think,
          "ai_web_search": bool(sel_ai_ws)
        })
        with st.spinner(f"Testing {sel_ai_model} ({sel_ai_think})..."):
          test_reply = query_gemini_copilot(
            "Reply with one short sentence confirming you are online.",
            [],
            "Connection health check.",
            model_pref=AI_MODEL_ID_MAP[sel_ai_model],
            thinking_level=AI_THINKING_LEVEL_MAP[sel_ai_think],
            enable_search=False
          )
        if test_reply.startswith("Gemini API Error") or test_reply.startswith("Please enter"):
          st.error(test_reply)
        else:
          st.success(test_reply.split("\n---")[0][:160])

    with s_col2:
      st.subheader("2. Notification Channel Setup (ntfy / Telegram)")
      ch_options = ["ntfy Push", "Telegram Bot", "Both ntfy & Telegram", "Disabled (In-App Toast Only)"]
      curr_ch = settings.get("notif_channel", "ntfy Push")
      sel_ch = st.selectbox("Active Notification Channel", ch_options, index=ch_options.index(curr_ch) if curr_ch in ch_options else 0)
      ntfy_val = st.text_input("ntfy Topic Name", value=str(settings.get("ntfy_topic", DEFAULT_NTFY_TOPIC)), placeholder="e.g. 2026_USstockspicks")
      tg_c1, tg_c2 = st.columns(2)
      tg_tok_val = tg_c1.text_input("Telegram Bot Token (Optional)", value=str(settings.get("tg_bot_token", "")), type="password")
      tg_chat_val = tg_c2.text_input("Telegram Chat ID (Optional)", value=str(settings.get("tg_chat_id", "")))

      btn_n1, btn_n2 = st.columns(2)
      if btn_n1.button("Save Notification Channel", type="primary", use_container_width=True):
        settings.update({"notif_channel": sel_ch, "ntfy_topic": ntfy_val.strip(), "tg_bot_token": tg_tok_val.strip(), "tg_chat_id": tg_chat_val.strip()})
        ok_n, msg_n = sync_file_to_github(settings, SETTINGS_FILE)
        st.success(f"Notification channel saved ({msg_n})")

      current_data = fetch_batch_market_data(get_all_monitored_tickers(), account_size=settings["account_size"])
      if btn_n2.button("Send Live 8-Playbook Briefing Now", use_container_width=True):
        settings.update({"notif_channel": sel_ch, "ntfy_topic": ntfy_val.strip(), "tg_bot_token": tg_tok_val.strip(), "tg_chat_id": tg_chat_val.strip()})
        st2_hl = [f"{k} (${v['Price']:.2f})" for k, v in current_data.items() if v.get("Is_Stage2_Higher_Low")]
        rev_150 = [f"{k} (${v['Price']:.2f} > 150MA ${v.get('SMA150_Val', v['Price']):.2f})" for k, v in current_data.items() if v.get("Is_150MA_Reversal_Radar")]
        buys = [f"{k} ({v['TCT_Short_Sig']} @ ${v['Price']:.2f} -> Tgt ${v['Target_Price']:.2f})" for k, v in current_data.items() if v["TCT_Priority"] == 0]
        tct_boxes = [f"{k} (BOS ${v['BOS_Level']:.2f})" for k, v in current_data.items() if v["TCT_Valid_Range"] and v["TCT_Priority"] != 0]
        sells = [f"{k} (${v['Price']:.2f})" for k, v in current_data.items() if v["TCT_Priority"] == 4]
        summary_msg = (
          f"STAGE 2 HIGHER LOW ({len(st2_hl)}): {', '.join(st2_hl[:6]) if st2_hl else 'None'}\n"
          f"150-MA REVERSAL RADAR ({len(rev_150)}): {', '.join(rev_150[:6]) if rev_150 else 'None'}\n"
          f"ALL BUY TRIGGERS ({len(buys)}): {', '.join(buys[:6]) if buys else 'None'}\n"
          f"TCT BOTTOM BOX ({len(tct_boxes)}): {', '.join(tct_boxes[:6]) if tct_boxes else 'None'}\n"
          f"BELOW 150/50 MA ({len(sells)}): {', '.join(sells[:8]) if sells else 'None'}"
        )
        ok, status_msg = send_ntfy_alert(summary_msg, "Daily Portfolio Briefing")
        st.success(f"Sent: {status_msg}") if ok else st.error(f"Failed: {status_msg}")

      st.markdown("---")
      if current_data:
        df_export = pd.DataFrame([{
          "Timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Ticker": sym_name,
          "Price": d["Price"], "Change_Pct": d["Change_Pct"],
          "Fund_Score": d.get("Fund_Score", 70), "Composite_Score": d["Score"],
          "Playbook": d["TCT_Model"], "Action": d["TCT_Action"],
          "Buy_Trigger": d["BOS_Level"], "Target": d["Target_Price"], "Stop_Loss": d["Stop_Price"],
          "RR": round(d["R_Multiple"], 2), "RV30_Pct": d.get("RV30_Pct", 38)
        } for sym_name, d in current_data.items()])
        st.download_button(
          "Download Full 8-Playbook Plan CSV",
          df_export.to_csv(index=False).encode("utf-8"),
          f"tct_swing_plan_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
          "text/csv", type="primary", use_container_width=True
        )

    st.markdown("---")
    st.subheader("3. Composite Score, Real Fundamentals & 8-Playbook Reference")
    with st.expander("Composite Score (0-100) — Real Fundamental + Technical + Momentum Formula", expanded=False):
      st.markdown(
        f"**Master Formula:** `int(Fund_Score * {settings['w_fund']}% + Tech_Score * {settings['w_tech']}% + Mom_Score * {settings['w_mom']}%)`\n\n"
        "- **1. Real Fundamental Score (15-100 pts, 4h cached):**\n"
        "  - **Valuation vs. Growth (0-35 pts):** Forward P/E relative to earnings/revenue growth (PEG proxy).\n"
        "  - **Profitability (0-35 pts):** Average score of Return on Equity (ROE) and Operating Margins.\n"
        "  - **Balance Sheet Strength (0-30 pts):** Debt-to-Equity ratio (<40 scores 30 pts; >250 scores 4 pts, penalizing highly leveraged balance sheets).\n"
        "  - Non-corporate assets (ETFs, futures, crypto, FX) receive a neutral 75/100 baseline.\n"
        "- **2. Technical Trend Sub-Score (0-100 pts):** Close > 50-EMA (+30), RSI(14) 45-70 (+40), Paced RVOL >= 1.2x (+30).\n"
        "- **3. Momentum Sub-Score (0-100 pts):** 20D High Breakout (+50), Within 10% of 52W High (+50)."
      )
    with st.expander("8-Playbooks Entry, Stop-Loss, Target & Risk Sizing Rules Reference", expanded=False):
      st.markdown(
        "- **Playbook 1 — TCT Bottom Box (`BUY TCT` / `TCT BOX`):** Slow decline (`>= 25` bars from peak) forming a clean multi-tap accumulation box (`3%–38%` height). **Trigger:** Break of Structure (BOS) above recent 1H/daily swing high. **Stop:** Below Tap-3 low minus `0.5 × ATR(1H)` (capped at `-7%`). **Target:** Range High (minimum `2.0R`).\n"
        "- **Playbook 2 — 20D Momentum Breakout (`BREAKOUT`):** Close >= prior 20-day high while holding above 50-EMA on `>= 1.25x` pace-adjusted relative volume. **Stop:** Tighter of 20-EMA or `Entry - 1.5 × ATR14` (capped at `-6%`). **Target:** `2.5R`.\n"
        "- **Playbook 3 — 20-EMA Pullback Swing (`SWING BUY`):** Established uptrend (`Close > 50-EMA` & `20-EMA > 50-EMA`) pulling back within `2.2%` of 20-EMA and printing a green/reversal close. **Stop:** Below 3-day low / 20-EMA minus `0.5 × ATR14` (capped at `-5%`). **Target:** Prior 20D High `+2%` or `2.4R`.\n"
        "- **Playbook 4 — Volatility Squeeze Coil (`SWING BUY`):** Bollinger Band width compressed within `18%` of its 25-day low while holding above 50-EMA, breaking above prior 3-day high. **Stop:** Below 3-day low minus `0.3 × ATR14` (capped at `-5%`). **Target:** `2.8R`.\n"
        "- **Playbook 5 — RSI-2 Oversold Bounce (`OVERSOLD`):** Price above `96%` of 200-EMA with extreme short-term washout (`RSI(2) <= 18` or touch of Lower Bollinger Band). **Stop:** `Entry - 1.5 × ATR14` (capped at `-5.5%`). **Target:** Mean reversion to 20-EMA or `2.0R`.\n"
        "- **Playbook 6 — High-Vol Gap Ignition (`BREAKOUT`):** Single-day surge `>= +3.2%` above 50-EMA on `>= 1.7x` paced RVOL closing in the upper `45%` of the day's range. **Stop:** Below ignition bar low minus `0.2 × ATR14` (capped at `-6%`). **Target:** `2.5R`.\n"
        "- **Playbook 7 — Stage 2 Higher Low (`STAGE 2 HL`):** Classic Weinstein Stage 2 uptrend (`Close > 150-SMA`, rising 150-SMA, `50-EMA >= 150-SMA`) carving a confirmed higher pullback low near rising 20/50-EMA and turning up. **Stop:** Below pullback low minus `0.35 × ATR14` / 150-SMA (capped at `-6.5%`). **Target:** `20D High +3%` or `2.5R`.\n"
        "- **Playbook 8 — 150-MA Reversal Radar (`150MA RADAR`):** Stock spent `>= 3` bars below 150-SMA in the past 30 sessions and just reclaimed it (within `+7.5%` above 150-SMA). Early Stage 1 -> Stage 2 turnaround watch. **Stop:** Below `150-SMA - 0.5 × ATR14`. **Target:** `2.5R`.\n"
        "- **Stage 4 Cut Rule (`CUT <150MA` / `BELOW 50MA`):** Flags broken Stage 4 downtrends below the 150-day SMA (or 50-EMA without a valid TCT box) to protect capital.\n"
        "- **Position Sizing Rule:** Every trade ticket auto-calculates exact share size risking **`0.5%` of your Account Size** (`Account × 0.005 ÷ (Entry - Stop)`)."
      )
