"""Generate mobile-first single-screen Macro Pulse PWA dashboard."""

import json
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

# Each entry: (display_name, symbol_or_cross_key, decimals)
MARKET_GROUPS = [
    (
        "Equities / Vol / Assets",
        [
            ("DOW", "^DJI", 0),
            ("S&P 500", "^GSPC", 0),
            ("Nasdaq", "^IXIC", 0),
            ("NQ100 Fut", "NQ=F", 0),
            ("HSI", "^HSI", 0),
            ("SSE Comp", "000001.SS", 0),
            ("Nikkei 225", "^N225", 0),
            ("VIX", "^VIX", 2),
            ("Gold", "GC=F", 1),
            ("Oil (WTI)", "CL=F", 2),
            ("BTC", "BTC-USD", 0),
            ("ETH", "ETH-USD", 0),
        ],
    ),
    (
        "FX",
        [
            ("DXY", "DX-Y.NYB", 2),
            ("EUR/USD", "EURUSD=X", 4),
            ("USD/JPY", "JPY=X", 2),
            ("USD/HKD", "HKD=X", 4),
            ("USD/CNY", "CNY=X", 4),
            ("HKD/CNH", "__CROSS_HKD_CNH__", 4),
        ],
    ),
]

TREASURY_TENORS = [
    ("3M", "BC_3MONTH"),
    ("6M", "BC_6MONTH"),
    ("1Y", "BC_1YEAR"),
    ("2Y", "BC_2YEAR"),
    ("5Y", "BC_5YEAR"),
    ("10Y", "BC_10YEAR"),
    ("30Y", "BC_30YEAR"),
]

SPARK_DAYS = 14
MONTH_TRADING_DAYS = 21


def fmt_num(val, decimals):
    if decimals == 0:
        return f"{val:,.0f}"
    return f"{val:,.{decimals}f}"


def fmt_abs_change(diff, decimals):
    sign = "+" if diff >= 0 else ""
    if decimals == 0:
        return f"{sign}{diff:,.0f}"
    return f"{sign}{diff:,.{decimals}f}"


def download_close(symbol):
    try:
        df = yf.download(
            symbol,
            period="2mo",
            interval="1d",
            progress=False,
            auto_adjust=False,
        )
    except Exception as exc:
        print(f"[WARN] Failed {symbol}: {exc}")
        return None
    if df is None or df.empty or "Close" not in df:
        return None
    close = df["Close"].dropna()
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    return close if len(close) >= 2 else None


def series_to_item(name, symbol, close, decimals):
    tail = close.dropna().tail(SPARK_DAYS)
    if len(tail) < 2:
        return None
    latest = float(tail.iloc[-1])
    prev = float(tail.iloc[-2])
    chg_abs = latest - prev
    chg_pct = (chg_abs / prev * 100.0) if prev else 0.0
    return {
        "name": name,
        "symbol": symbol,
        "display": fmt_num(latest, decimals),
        "chg_abs_str": fmt_abs_change(chg_abs, decimals),
        "latest": round(latest, decimals),
        "chg_pct": round(chg_pct, 2),
        "date": tail.index[-1].strftime("%m-%d"),
        "dates": [d.strftime("%m-%d") for d in tail.index],
        "values": [round(float(v), max(decimals, 2)) for v in tail.values],
    }


def fetch_hkd_cnh_series():
    """Calculate HKD/CNH reliably as (USD/CNH) / (USD/HKD), falling back to USD/CNY."""
    hkd = download_close("HKD=X")
    cnh = download_close("CNH=X")
    if cnh is None or len(cnh) < 2:
        cnh = download_close("CNY=X")
    if hkd is None or cnh is None:
        return None
    df = pd.concat([hkd.rename("hkd"), cnh.rename("cnh")], axis=1).ffill().dropna()
    if len(df) < 2:
        return None
    return df["cnh"] / df["hkd"]


def fetch_market_data():
    groups_out = []
    for group_name, tickers in MARKET_GROUPS:
        items = []
        for name, symbol, decimals in tickers:
            if symbol == "__CROSS_HKD_CNH__":
                close = fetch_hkd_cnh_series()
                display_sym = "CNH=X/HKD=X"
            else:
                close = download_close(symbol)
                display_sym = symbol
            if close is None:
                continue
            item = series_to_item(name, display_sym, close, decimals)
            if item:
                items.append(item)
        groups_out.append({"group": group_name, "items": items})
    return groups_out


def fetch_treasury_year(year):
    url = (
        "https://home.treasury.gov/resource-center/data-chart-center/"
        f"interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value={year}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        xml_bytes = resp.read()

    ns = {
        "a": "http://www.w3.org/2005/Atom",
        "m": "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata",
        "d": "http://schemas.microsoft.com/ado/2007/08/dataservices",
    }
    root = ET.fromstring(xml_bytes)
    rows = []
    for entry in root.findall("a:entry", ns):
        props = entry.find(".//m:properties", ns)
        if props is None:
            continue
        date_el = props.find("d:NEW_DATE", ns)
        if date_el is None or not date_el.text:
            continue
        row = {"date": date_el.text[:10]}
        for label, xml_tag in TREASURY_TENORS:
            el = props.find(f"d:{xml_tag}", ns)
            row[label] = float(el.text) if el is not None and el.text else None
        rows.append(row)
    return rows


def fetch_treasury_curve():
    year = datetime.now(timezone.utc).year
    rows = fetch_treasury_year(year)
    if len(rows) < 35:
        rows = fetch_treasury_year(year - 1) + rows

    df = pd.DataFrame(rows).drop_duplicates(subset=["date"]).sort_values("date")
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").ffill()

    latest_row = df.iloc[-1]
    latest_date = df.index[-1]

    target_date = latest_date - timedelta(days=30)
    past_df = df.loc[:target_date]
    past_idx = 0 if past_df.empty else df.index.get_loc(past_df.index[-1])
    past_row = df.iloc[past_idx]
    past_date = df.index[past_idx]

    labels = [label for label, _ in TREASURY_TENORS]
    latest_vals = [round(float(latest_row[l]), 2) for l in labels]
    past_vals = [round(float(past_row[l]), 2) for l in labels]
    chg_1m_bps = [round((a - b) * 100) for a, b in zip(latest_vals, past_vals)]

    spread_10_2 = round((float(latest_row["10Y"]) - float(latest_row["2Y"])) * 100)
    spread_10_3m = round((float(latest_row["10Y"]) - float(latest_row["3M"])) * 100)
    shape = "Normal" if spread_10_2 > 10 else ("Inverted" if spread_10_2 < -10 else "Flat")

    # 10Y yield history over the last month
    y10_slice = df.iloc[past_idx:]["10Y"].dropna()
    y10_latest = round(float(y10_slice.iloc[-1]), 2)
    y10_past = round(float(y10_slice.iloc[0]), 2)
    y10_chg_bps = round((y10_latest - y10_past) * 100)

    return {
        "labels": labels,
        "latest": latest_vals,
        "month_ago": past_vals,
        "chg_1m_bps": chg_1m_bps,
        "latest_date": latest_date.strftime("%Y-%m-%d"),
        "past_date": past_date.strftime("%Y-%m-%d"),
        "spread_10_2_bps": spread_10_2,
        "spread_10_3m_bps": spread_10_3m,
        "shape": shape,
        "y10": {
            "latest": y10_latest,
            "month_ago": y10_past,
            "chg_1m_bps": y10_chg_bps,
            "dates": [d.strftime("%m-%d") for d in y10_slice.index],
            "values": [round(float(v), 2) for v in y10_slice.values],
            "latest_date": y10_slice.index[-1].strftime("%Y-%m-%d"),
            "past_date": y10_slice.index[0].strftime("%Y-%m-%d"),
        },
    }


def fetch_baa10y():
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAA10Y"
    df = pd.read_csv(url, parse_dates=["observation_date"], index_col="observation_date")
    df["BAA10Y"] = pd.to_numeric(df["BAA10Y"], errors="coerce")
    s = df["BAA10Y"].dropna()

    recent = s.tail(MONTH_TRADING_DAYS + 1)
    latest = float(recent.iloc[-1])
    month_ago = float(recent.iloc[0])
    chg_1m_bps = round((latest - month_ago) * 100)
    prev = float(recent.iloc[-2]) if len(recent) >= 2 else latest
    chg_1d_bps = round((latest - prev) * 100)

    return {
        "latest": round(latest, 2),
        "month_ago": round(month_ago, 2),
        "chg_1d_bps": chg_1d_bps,
        "chg_1m_bps": chg_1m_bps,
        "latest_date": recent.index[-1].strftime("%Y-%m-%d"),
        "past_date": recent.index[0].strftime("%Y-%m-%d"),
        "dates": [d.strftime("%m-%d") for d in recent.index],
        "values": [round(float(v), 2) for v in recent.values],
    }


def render_html(groups, curve, baa, updated_hkt, is_preview=False):
    payload = json.dumps(
        {
            "groups": groups,
            "curve": curve,
            "baa": baa,
            "updated": updated_hkt,
            "is_preview": is_preview,
        },
        ensure_ascii=False,
    )
    badge_text = "預覽模式（債息實數）" if is_preview else f"更新 {updated_hkt}"
    badge_cls = "badge warn" if is_preview else "badge"

    return f"""<!DOCTYPE html>
<html lang="zh-HK">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <meta name="apple-mobile-web-app-title" content="Macro" />
  <meta name="theme-color" content="#090f1d" />
  <link rel="manifest" href="./manifest.json" />
  <link rel="icon" type="image/svg+xml" href="./icon.svg" />
  <link rel="apple-touch-icon" href="./icon.svg" />
  <title>Macro Pulse</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
  <style>
    :root {{
      --bg: #090f1d;
      --card: #131e36;
      --border: rgba(148, 163, 184, 0.14);
      --text: #f8fafc;
      --muted: #94a3b8;
      --up: #22c55e;
      --down: #f43f5e;
      --accent: #38bdf8;
      --amber: #f59e0b;
      --teal: #2dd4bf;
    }}
    * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang HK", "Noto Sans TC", sans-serif;
      display: flex;
      justify-content: center;
      padding: 8px 8px 24px;
      font-size: 15px;
    }}
    .app {{ width: 100%; max-width: 480px; }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 4px 2px 8px;
    }}
    .title {{
      font-size: 1.15rem;
      font-weight: 700;
      letter-spacing: -0.02em;
      display: flex;
      align-items: center;
      gap: 6px;
    }}
    .dot {{
      width: 8px; height: 8px; border-radius: 50%;
      background: var(--up);
      box-shadow: 0 0 8px var(--up);
    }}
    .badge {{
      font-size: 0.72rem;
      padding: 3px 9px;
      border-radius: 999px;
      background: rgba(56, 189, 248, 0.12);
      color: var(--accent);
      border: 1px solid rgba(56, 189, 248, 0.25);
      white-space: nowrap;
    }}
    .badge.warn {{
      background: rgba(245, 158, 11, 0.14);
      color: var(--amber);
      border-color: rgba(245, 158, 11, 0.28);
    }}
    .tabs {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 4px;
      background: rgba(255,255,255,0.04);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 3px;
      margin-bottom: 9px;
    }}
    .tab {{
      border: none;
      background: transparent;
      color: var(--muted);
      font-size: 0.80rem;
      font-weight: 600;
      padding: 6px 0;
      border-radius: 7px;
      cursor: pointer;
    }}
    .tab.active {{ background: var(--card); color: var(--text); }}
    .view {{ display: none; }}
    .view.active {{ display: block; }}
    .sec {{
      font-size: 0.70rem;
      font-weight: 600;
      color: var(--muted);
      letter-spacing: 0.04em;
      text-transform: uppercase;
      margin: 9px 2px 5px;
      display: flex;
      justify-content: space-between;
    }}
    .grid3 {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 5px;
    }}
    .tile {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 7px 6px 5px;
      min-width: 0;
    }}
    .t-name {{
      font-size: 0.70rem;
      font-weight: 600;
      color: #cbd5e1;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .t-val {{
      font-size: 0.90rem;
      font-weight: 700;
      font-variant-numeric: tabular-nums;
      margin-top: 2px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .t-chg {{
      font-size: 0.68rem;
      font-weight: 600;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      line-height: 1.25;
    }}
    .t-subchg {{
      font-size: 0.64rem;
      font-weight: 600;
      font-variant-numeric: tabular-nums;
      opacity: 0.9;
      white-space: nowrap;
    }}
    .up {{ color: var(--up); }}
    .down {{ color: var(--down); }}
    .spark {{ height: 20px; margin-top: 3px; position: relative; }}
    .ystrip {{
      display: grid;
      grid-template-columns: repeat(7, 1fr);
      gap: 3px;
      margin-bottom: 8px;
    }}
    .ybox {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 5px 1px;
      text-align: center;
    }}
    .yt {{ font-size: 0.64rem; color: var(--muted); }}
    .yv {{ font-size: 0.76rem; font-weight: 700; font-variant-numeric: tabular-nums; margin: 1px 0; }}
    .yc {{ font-size: 0.62rem; font-weight: 600; font-variant-numeric: tabular-nums; }}
    .panel {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 11px;
      padding: 10px 10px;
      margin-bottom: 9px;
    }}
    .p-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.80rem;
      font-weight: 600;
      margin-bottom: 4px;
    }}
    .pill {{
      font-size: 0.65rem;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 4px;
      background: rgba(34,197,94,0.16);
      color: var(--up);
    }}
    .stack-chart {{ height: 145px; position: relative; margin-top: 5px; }}
    .detail-chart {{ height: 230px; position: relative; margin-top: 8px; }}
    .meta-row {{
      display: flex;
      justify-content: space-between;
      font-size: 0.72rem;
      color: var(--muted);
      margin-top: 4px;
      font-variant-numeric: tabular-nums;
    }}
    .meta-row strong {{ color: var(--text); }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.80rem;
      margin-top: 6px;
      font-variant-numeric: tabular-nums;
    }}
    th, td {{
      padding: 6px 4px;
      border-bottom: 1px solid var(--border);
      text-align: right;
    }}
    th:first-child, td:first-child {{ text-align: left; color: var(--muted); }}
    .foot {{
      text-align: center;
      font-size: 0.66rem;
      color: var(--muted);
      margin-top: 6px;
    }}
  </style>
</head>
<body>
  <div class="app">
    <header>
      <div class="title"><span class="dot"></span>Macro Pulse</div>
      <span class="{badge_cls}">{badge_text}</span>
    </header>

    <div class="tabs">
      <button class="tab active" onclick="showView('all', this)">總覽</button>
      <button class="tab" onclick="showView('curve', this)">Yield Curve</button>
      <button class="tab" onclick="showView('baa', this)">Baa 息差</button>
    </div>

    <!-- OVERVIEW -->
    <div id="view-all" class="view active">
      <div id="market-sections"></div>

      <div class="sec">
        <span>US Treasury Yield (下排: 1M 變動 bps)</span>
        <span id="curve-date"></span>
      </div>
      <div class="ystrip" id="ystrip"></div>

      <!-- 1) Yield Curve Chart -->
      <div class="panel">
        <div class="p-head">
          <span>US Treasury Yield Curve — 最新 vs 1M 前</span>
          <span class="pill" id="curve-pill"></span>
        </div>
        <div class="meta-row">
          <span id="curve-dates-row"></span>
          <strong id="curve-spreads-row"></strong>
        </div>
        <div class="stack-chart"><canvas id="curveMini"></canvas></div>
      </div>

      <!-- 2) NEW: 10Y Yield 1-Month Change Chart -->
      <div class="panel">
        <div class="p-head">
          <span>US 10Y Yield (過去 1 個月走勢)</span>
          <span id="y10-1m-chg" style="font-size:0.72rem;font-weight:700;"></span>
        </div>
        <div class="meta-row">
          <span id="y10-date-range"></span>
          <strong id="y10-latest"></strong>
        </div>
        <div class="stack-chart"><canvas id="y10Chart"></canvas></div>
      </div>

      <!-- 3) BAA10Y Chart -->
      <div class="panel">
        <div class="p-head">
          <span>Moody's Baa − 10Y UST (過去 1 個月)</span>
          <span id="baa-1m-chg" style="font-size:0.72rem;font-weight:700;"></span>
        </div>
        <div class="meta-row">
          <span id="baa-date-short"></span>
          <strong id="baa-latest"></strong>
        </div>
        <div class="stack-chart"><canvas id="baaMini"></canvas></div>
      </div>

      <div class="foot" id="foot-note"></div>
    </div>

    <!-- YIELD CURVE DETAIL -->
    <div id="view-curve" class="view">
      <div class="panel">
        <div class="p-head">
          <span>US Treasury Curve: 最新 vs 1 個月前</span>
          <span class="pill" id="curve-pill-d"></span>
        </div>
        <div class="meta-row">
          <span id="curve-compare-dates"></span>
          <strong id="curve-spreads-d"></strong>
        </div>
        <div class="detail-chart"><canvas id="curveDetail"></canvas></div>
      </div>
      <div class="panel">
        <div class="p-head"><span>各年期 1 個月變動明細</span></div>
        <table id="curve-table">
          <thead><tr><th>Tenor</th><th>最新</th><th>1M 前</th><th>變動</th></tr></thead>
          <tbody></tbody>
        </table>
      </div>
    </div>

    <!-- BAA10Y DETAIL -->
    <div id="view-baa" class="view">
      <div class="panel">
        <div class="p-head">
          <span>Moody's Baa − 10Y UST (過去 1 個月)</span>
          <span style="font-size:0.68rem;color:#f59e0b;">FRED BAA10Y (T-1)</span>
        </div>
        <div class="meta-row">
          <span id="baa-range"></span>
          <strong id="baa-detail-kpi"></strong>
        </div>
        <div class="detail-chart"><canvas id="baaDetail"></canvas></div>
      </div>
      <div class="panel">
        <div class="meta-row"><span>最新息差</span><strong id="baa-latest-d"></strong></div>
        <div class="meta-row"><span>1 個月前</span><strong id="baa-past-d"></strong></div>
        <div class="meta-row"><span>過去 1 個月變動</span><strong id="baa-chg-d"></strong></div>
      </div>
    </div>
  </div>

  <script>
    const DATA = {payload};

    function showView(id, btn) {{
      document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
      btn.classList.add('active');
      document.getElementById('view-' + id).classList.add('active');
    }}

    function bpsTxt(v) {{
      return (v >= 0 ? '+' : '') + v + ' bps';
    }}

    const mRoot = document.getElementById('market-sections');
    let sparkIdx = 0;
    DATA.groups.forEach(g => {{
      const sec = document.createElement('div');
      sec.className = 'sec';
      sec.innerHTML = `<span>${{g.group}}</span><span>日變動 (點/價 &amp; %)</span>`;
      mRoot.appendChild(sec);

      const grid = document.createElement('div');
      grid.className = 'grid3';
      g.items.forEach(item => {{
        const up = item.chg_pct >= 0;
        const tile = document.createElement('div');
        tile.className = 'tile';
        const cid = `sp-${{sparkIdx++}}`;
        tile.innerHTML = `
          <div class="t-name">${{item.name}}</div>
          <div class="t-val">${{item.display}}</div>
          <div class="t-chg ${{up ? 'up' : 'down'}}">${{item.chg_abs_str}}</div>
          <div class="t-subchg ${{up ? 'up' : 'down'}}">${{up ? '+' : ''}}${{item.chg_pct.toFixed(2)}}%</div>
          <div class="spark"><canvas id="${{cid}}"></canvas></div>
        `;
        grid.appendChild(tile);

        requestAnimationFrame(() => {{
          new Chart(document.getElementById(cid), {{
            type: 'line',
            data: {{
              labels: item.dates,
              datasets: [{{
                data: item.values,
                borderColor: up ? '#22c55e' : '#f43f5e',
                borderWidth: 1.6,
                pointRadius: 0,
                tension: 0.28
              }}]
            }},
            options: {{
              responsive: true,
              maintainAspectRatio: false,
              animation: false,
              plugins: {{ legend: {{ display: false }}, tooltip: {{ enabled: false }} }},
              scales: {{ x: {{ display: false }}, y: {{ display: false }} }}
            }}
          }});
        }});
      }});
      mRoot.appendChild(grid);
    }});

    const c = DATA.curve;
    document.getElementById('curve-date').textContent = c.latest_date.slice(5);
    const ystrip = document.getElementById('ystrip');
    c.labels.forEach((label, i) => {{
      const chg = c.chg_1m_bps[i];
      const box = document.createElement('div');
      box.className = 'ybox';
      box.innerHTML = `
        <div class="yt">${{label}}</div>
        <div class="yv">${{c.latest[i].toFixed(2)}}</div>
        <div class="yc ${{chg >= 0 ? 'up' : 'down'}}">${{chg >= 0 ? '+' : ''}}${{chg}}</div>
      `;
      ystrip.appendChild(box);
    }});

    document.getElementById('curve-pill').textContent = c.shape;
    document.getElementById('curve-pill-d').textContent = c.shape;
    const spreadText = `10-2Y: ${{bpsTxt(c.spread_10_2_bps)}} | 10-3M: ${{bpsTxt(c.spread_10_3m_bps)}}`;
    document.getElementById('curve-dates-row').textContent = `${{c.latest_date}} vs ${{c.past_date}}`;
    document.getElementById('curve-spreads-row').textContent = spreadText;
    document.getElementById('curve-compare-dates').textContent = `${{c.latest_date}} vs ${{c.past_date}}`;
    document.getElementById('curve-spreads-d').textContent = spreadText;

    const tbody = document.querySelector('#curve-table tbody');
    c.labels.forEach((l, i) => {{
      const chg = c.chg_1m_bps[i];
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>US ${{l}}</td>
        <td>${{c.latest[i].toFixed(2)}}%</td>
        <td>${{c.month_ago[i].toFixed(2)}}%</td>
        <td class="${{chg >= 0 ? 'up' : 'down'}}">${{bpsTxt(chg)}}</td>
      `;
      tbody.appendChild(tr);
    }});

    // 10Y 1-Month chart labels
    const y10 = c.y10;
    const y10ChgEl = document.getElementById('y10-1m-chg');
    y10ChgEl.textContent = `1M ${{bpsTxt(y10.chg_1m_bps)}}`;
    y10ChgEl.className = y10.chg_1m_bps >= 0 ? 'up' : 'down';
    document.getElementById('y10-date-range').textContent = `${{y10.past_date}} → ${{y10.latest_date}}`;
    document.getElementById('y10-latest').textContent = `最新 ${{y10.latest.toFixed(2)}}%`;

    // BAA10Y labels
    const b = DATA.baa;
    const bChgEl = document.getElementById('baa-1m-chg');
    bChgEl.textContent = `1M ${{bpsTxt(b.chg_1m_bps)}}`;
    bChgEl.className = b.chg_1m_bps >= 0 ? 'down' : 'up';
    document.getElementById('baa-date-short').textContent = `${{b.past_date}} → ${{b.latest_date}} (T-1)`;
    document.getElementById('baa-latest').textContent = `最新 ${{b.latest.toFixed(2)}}%`;
    document.getElementById('baa-range').textContent = `${{b.past_date}} → ${{b.latest_date}}`;
    document.getElementById('baa-detail-kpi').textContent = bpsTxt(b.chg_1m_bps);
    document.getElementById('baa-latest-d').textContent = `${{b.latest.toFixed(2)}}%`;
    document.getElementById('baa-past-d').textContent = `${{b.month_ago.toFixed(2)}}%`;
    document.getElementById('baa-chg-d').textContent = bpsTxt(b.chg_1m_bps);
    document.getElementById('foot-note').textContent = DATA.is_preview
      ? '預覽說明：美債曲線及 10Y 走勢為 2026-12 財政部實數；其餘指標為版面示意數據'
      : '數據：yfinance · U.S. Treasury XML · FRED BAA10Y (T-1)';

    const curveDatasets = [
      {{ label: `最新 (${{c.latest_date.slice(5)}})`, data: c.latest, borderColor: '#38bdf8', borderWidth: 2.2, pointRadius: 2.5, tension: 0.22 }},
      {{ label: `1M 前 (${{c.past_date.slice(5)}})`, data: c.month_ago, borderColor: '#64748b', borderDash: [4, 4], borderWidth: 1.8, pointRadius: 2, tension: 0.22 }},
    ];
    new Chart(document.getElementById('curveMini'), {{
      type: 'line',
      data: {{ labels: c.labels, datasets: curveDatasets }},
      options: {{
        responsive: true, maintainAspectRatio: false,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{ legend: {{ labels: {{ color: '#cbd5e1', boxWidth: 10, font: {{ size: 10 }} }} }} }},
        scales: {{
          x: {{ ticks: {{ color: '#94a3b8', font: {{ size: 10 }} }}, grid: {{ color: 'rgba(148,163,184,0.06)' }} }},
          y: {{ ticks: {{ color: '#94a3b8', font: {{ size: 10 }}, callback: v => v.toFixed(1) + '%' }}, grid: {{ color: 'rgba(148,163,184,0.08)' }} }}
        }}
      }}
    }});
    new Chart(document.getElementById('curveDetail'), {{
      type: 'line',
      data: {{ labels: c.labels, datasets: curveDatasets }},
      options: {{
        responsive: true, maintainAspectRatio: false,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{ legend: {{ labels: {{ color: '#cbd5e1', boxWidth: 12 }} }} }},
        scales: {{
          x: {{ ticks: {{ color: '#94a3b8' }}, grid: {{ color: 'rgba(148,163,184,0.08)' }} }},
          y: {{ ticks: {{ color: '#94a3b8', callback: v => v.toFixed(1) + '%' }}, grid: {{ color: 'rgba(148,163,184,0.08)' }} }}
        }}
      }}
    }});

    new Chart(document.getElementById('y10Chart'), {{
      type: 'line',
      data: {{
        labels: y10.dates,
        datasets: [{{
          label: '10Y Yield (%)',
          data: y10.values,
          borderColor: '#2dd4bf',
          backgroundColor: 'rgba(45,212,191,0.12)',
          fill: true,
          borderWidth: 2,
          pointRadius: 1.5,
          tension: 0.25
        }}]
      }},
      options: {{
        responsive: true, maintainAspectRatio: false,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{ legend: {{ display: false }} }},
        scales: {{
          x: {{ ticks: {{ color: '#94a3b8', font: {{ size: 9 }}, maxTicksLimit: 5 }}, grid: {{ color: 'rgba(148,163,184,0.06)' }} }},
          y: {{ ticks: {{ color: '#94a3b8', font: {{ size: 10 }}, callback: v => v.toFixed(2) + '%' }}, grid: {{ color: 'rgba(148,163,184,0.08)' }} }}
        }}
      }}
    }});

    const baaDataset = [{{
      label: 'BAA10Y (%)',
      data: b.values,
      borderColor: '#f59e0b',
      backgroundColor: 'rgba(245,158,11,0.12)',
      fill: true,
      borderWidth: 2,
      pointRadius: 1.5,
      tension: 0.25
    }}];
    new Chart(document.getElementById('baaMini'), {{
      type: 'line',
      data: {{ labels: b.dates, datasets: baaDataset }},
      options: {{
        responsive: true, maintainAspectRatio: false,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{ legend: {{ display: false }} }},
        scales: {{
          x: {{ ticks: {{ color: '#94a3b8', font: {{ size: 9 }}, maxTicksLimit: 5 }}, grid: {{ color: 'rgba(148,163,184,0.06)' }} }},
          y: {{ ticks: {{ color: '#94a3b8', font: {{ size: 10 }}, callback: v => v.toFixed(2) + '%' }}, grid: {{ color: 'rgba(148,163,184,0.08)' }} }}
        }}
      }}
    }});
    new Chart(document.getElementById('baaDetail'), {{
      type: 'line',
      data: {{ labels: b.dates, datasets: baaDataset }},
      options: {{
        responsive: true, maintainAspectRatio: false,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{ legend: {{ display: false }} }},
        scales: {{
          x: {{ ticks: {{ color: '#94a3b8', maxTicksLimit: 6 }}, grid: {{ color: 'rgba(148,163,184,0.08)' }} }},
          y: {{ ticks: {{ color: '#94a3b8', callback: v => v.toFixed(2) + '%' }}, grid: {{ color: 'rgba(148,163,184,0.08)' }} }}
        }}
      }}
    }});
  </script>
</body>
</html>
"""


def main():
    groups = fetch_market_data()
    curve = fetch_treasury_curve()
    baa = fetch_baa10y()
    hkt_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M HKT")
    out_dir = Path("docs")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(
        render_html(groups, curve, baa, hkt_now, is_preview=False),
        encoding="utf-8",
    )
    print(f"Generated docs/index.html at {hkt_now}")


if __name__ == "__main__":
    main()
