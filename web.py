import hashlib
import html
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from flask import Flask, Response, jsonify, request

import db
import geo

app = Flask(__name__)

MASK_ADDRESSES = True    # hide the last 3 bytes of each address (safe for screenshots)
ACTIVE_MINUTES = 5       # "active" = seen in the last N minutes
RADAR_SECONDS = 60       # devices heard in the last N seconds show on the radar
TIMELINE_MINUTES = 30    # how much history the chart shows
GPS_FRESH_SECONDS = 60   # a phone fix older than this counts as "no fix"

# Shared secret the phone must send with its location. Created on first run.
TOKEN_FILE = Path(__file__).resolve().parent / "secret_token.txt"
if not TOKEN_FILE.exists():
    TOKEN_FILE.write_text(secrets.token_urlsafe(16))
TOKEN = TOKEN_FILE.read_text().strip()


def mask(address):
    return address[:8] + ":••:••:••" if MASK_ADDRESSES else address


def iso(dt):
    return dt.isoformat(timespec="seconds")


def angle_for(address):
    # Stable pseudo-random bearing per device, so blips don't jump around.
    # (We can't know real direction - only signal strength.)
    return int(hashlib.md5(address.encode()).hexdigest()[:4], 16) / 0xFFFF * 360


@app.route("/api/state")
def state():
    conn = db.connect()
    conn.row_factory = sqlite3.Row

    def one(sql, *args):
        return conn.execute(sql, args).fetchone()[0]

    def rows(sql, *args):
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    now = datetime.now()
    active = iso(now - timedelta(minutes=ACTIVE_MINUTES))
    hour = iso(now - timedelta(hours=1))
    today = iso(now.replace(hour=0, minute=0, second=0, microsecond=0))
    tl_start = iso(now - timedelta(minutes=TIMELINE_MINUTES))

    def age(ts):
        return int((now - datetime.fromisoformat(ts)).total_seconds())

    stats = {
        "ble_now":   one("SELECT COUNT(*) FROM devices WHERE kind='ble'  AND last_seen >= ?", active),
        "wifi_now":  one("SELECT COUNT(*) FROM devices WHERE kind='wifi' AND last_seen >= ?", active),
        "new_today": one("SELECT COUNT(*) FROM devices WHERE first_seen >= ?", today),
        "total":     one("SELECT COUNT(*) FROM devices"),
        "weak_wifi": one("""SELECT COUNT(*) FROM devices WHERE kind='wifi' AND last_seen >= ?
                            AND (security = 'open' OR security LIKE '%WEP%')""", active),
    }
    last_ts = one("SELECT MAX(ts) FROM sightings")
    loc = db.latest_location(conn)

    addr_types = rows("""
        SELECT COALESCE(addr_type, '?') AS t, COUNT(*) AS n
        FROM devices WHERE last_seen >= ?
        GROUP BY t ORDER BY n DESC""", hour)

    vendors = rows("""
        SELECT COALESCE(vendor, 'Unknown') AS v, COUNT(*) AS n
        FROM devices WHERE last_seen >= ?
        GROUP BY v ORDER BY n DESC LIMIT 8""", hour)

    recent = rows("""
        SELECT d.kind, d.address, d.addr_type, d.vendor, d.name, d.first_seen, d.last_seen,
               (SELECT rssi FROM sightings s WHERE s.device_id = d.id
                ORDER BY s.ts DESC LIMIT 1) AS rssi
        FROM devices d WHERE d.last_seen >= ?
        ORDER BY d.last_seen DESC LIMIT 60""", hour)

    wifi = rows("""
        SELECT d.address, d.name, d.vendor, d.channel, d.security, d.last_seen,
               (SELECT rssi FROM sightings s WHERE s.device_id = d.id
                ORDER BY s.ts DESC LIMIT 1) AS rssi
        FROM devices d WHERE d.kind = 'wifi' AND d.last_seen >= ?
        ORDER BY rssi DESC LIMIT 40""", hour)

    new_log = rows("""
        SELECT kind, address, addr_type, vendor, name, first_seen
        FROM devices ORDER BY first_seen DESC LIMIT 15""")

    per_minute = rows("""
        SELECT substr(s.ts, 1, 16) AS minute, d.kind AS kind,
               COUNT(DISTINCT s.device_id) AS n
        FROM sightings s JOIN devices d ON d.id = s.device_id
        WHERE s.ts >= ?
        GROUP BY minute, d.kind""", tl_start)
    conn.close()

    devices = [{
        "kind": r["kind"],
        "address": mask(r["address"]),
        "addr_type": r["addr_type"],
        "vendor": r["vendor"],
        "name": r["name"],
        "rssi": r["rssi"],
        "age": age(r["last_seen"]),
        "is_new": age(r["first_seen"]) < 120,
        "angle": angle_for(r["address"]),
    } for r in recent]

    minutes = [(now - timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M")
               for i in range(TIMELINE_MINUTES - 1, -1, -1)]
    counts = {(r["minute"], r["kind"]): r["n"] for r in per_minute}

    return jsonify({
        "stats": stats,
        "scanner_age": age(last_ts) if last_ts else None,
        "gps": None if not loc else {
            "age": age(loc["ts"]), "lat": loc["lat"], "lon": loc["lon"],
            "acc": loc["acc"], "speed": loc["speed"],
        },
        "addr_types": addr_types,
        "vendors": vendors,
        "devices": devices,
        "radar": [d for d in devices if d["age"] <= RADAR_SECONDS],
        "wifi": [{
            "address": mask(r["address"]),
            "ssid": r["name"],
            "vendor": r["vendor"],
            "channel": r["channel"],
            "band": None if r["channel"] is None else ("2.4" if r["channel"] <= 14 else "5"),
            "security": r["security"],
            "rssi": r["rssi"],
            "age": age(r["last_seen"]),
        } for r in wifi],
        "new_log": [{
            "time": r["first_seen"][11:],
            "kind": r["kind"],
            "address": mask(r["address"]),
            "addr_type": r["addr_type"],
            "vendor": r["vendor"],
            "name": r["name"],
        } for r in new_log],
        "timeline": {
            "labels": [m[11:] for m in minutes],
            "ble":  [counts.get((m, "ble"), 0) for m in minutes],
            "wifi": [counts.get((m, "wifi"), 0) for m in minutes],
        },
    })


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RADIOSURVEY</title>
<script src="/static/chart.umd.min.js"></script>
<style>
  :root {
    --bg: #04070a; --panel: rgba(6, 18, 24, 0.88); --line: rgba(0, 229, 255, 0.16);
    --cyan: #00e5ff; --green: #39ff88; --amber: #ffb000; --red: #ff4d6d;
    --dim: #5b7a86; --text: #cfe9ef;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; }
  body {
    background-color: var(--bg);
    background-image:
      linear-gradient(rgba(0,229,255,0.035) 1px, transparent 1px),
      linear-gradient(90deg, rgba(0,229,255,0.035) 1px, transparent 1px);
    background-size: 32px 32px;
    color: var(--text);
    font: 13px/1.4 ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
    min-height: 100vh; padding: 14px;
  }
  body::after {            /* CRT scanlines */
    content: ""; position: fixed; inset: 0; pointer-events: none;
    background: repeating-linear-gradient(0deg, rgba(0,0,0,0.18) 0 1px, transparent 1px 3px);
  }

  header { display: flex; justify-content: space-between; align-items: center;
           border-bottom: 1px solid var(--line); padding-bottom: 10px; margin-bottom: 14px; }
  .brand { font-size: 18px; font-weight: 700; letter-spacing: 0.3em; color: var(--cyan);
           text-shadow: 0 0 12px rgba(0,229,255,0.6); }
  .brand small { font-size: 11px; letter-spacing: 0.15em; color: var(--dim); font-weight: 400;
                 text-shadow: none; margin-left: 12px; }
  .status { display: flex; align-items: center; gap: 10px; font-size: 12px; letter-spacing: 0.15em; }
  #clock { color: var(--dim); }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--dim); }
  .dot.live { background: var(--green); box-shadow: 0 0 10px var(--green); animation: pulse 1.4s infinite; }
  .dot.idle { background: var(--amber); box-shadow: 0 0 10px var(--amber); }
  .dot.off  { background: var(--red);   box-shadow: 0 0 10px var(--red); }
  @keyframes pulse { 50% { opacity: 0.3; } }

  .panel { position: relative; background: var(--panel); border: 1px solid var(--line); padding: 12px 14px; }
  .panel::before, .panel::after { content: ""; position: absolute; width: 10px; height: 10px; }
  .panel::before { top: -1px; left: -1px; border-top: 2px solid var(--cyan); border-left: 2px solid var(--cyan); }
  .panel::after { bottom: -1px; right: -1px; border-bottom: 2px solid var(--cyan); border-right: 2px solid var(--cyan); }
  .panel h2 { margin: 0 0 10px; font-size: 11px; font-weight: 600; letter-spacing: 0.2em;
              color: var(--dim); text-transform: uppercase; display: flex; justify-content: space-between; }
  .panel h2 span { color: var(--cyan); letter-spacing: 0.1em; }

  .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 12px; }
  .tile .val { font-size: 36px; font-weight: 700; color: var(--cyan); text-shadow: 0 0 14px rgba(0,229,255,0.55); }
  .tile .val.amber { color: var(--amber); text-shadow: 0 0 14px rgba(255,176,0,0.5); }
  .tile .val.green { color: var(--green); text-shadow: 0 0 14px rgba(57,255,136,0.5); }
  .tile .lbl { font-size: 10px; letter-spacing: 0.2em; color: var(--dim); text-transform: uppercase; }

  .main { display: grid; grid-template-columns: minmax(280px, 440px) 1fr; gap: 12px; margin-bottom: 12px; }
  .row3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; margin-bottom: 12px; }
  @media (max-width: 820px) { .main { grid-template-columns: 1fr; } }
  @media (max-width: 520px) { .brand small { display: none; } .brand { font-size: 15px; letter-spacing: 0.2em; } }

  #radarWrap { width: 100%; max-width: 420px; margin: 0 auto; }
  #radar { display: block; }
  .note { font-size: 10px; color: var(--dim); text-align: center; margin-top: 6px; letter-spacing: 0.05em; }
  .chartbox { position: relative; height: 340px; }

  .bar { display: grid; grid-template-columns: 140px 1fr 32px; gap: 8px; align-items: center; margin: 6px 0; }
  .bar .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .track { height: 6px; background: rgba(0,229,255,0.08); }
  .fill { display: block; height: 100%; background: linear-gradient(90deg, rgba(0,229,255,0.3), var(--cyan));
          box-shadow: 0 0 8px rgba(0,229,255,0.6); }
  .bar .n { text-align: right; color: var(--cyan); }

  #log { max-height: 230px; overflow-y: auto; }
  .ev { padding: 3px 0; border-bottom: 1px dashed rgba(0,229,255,0.08); white-space: nowrap;
        overflow: hidden; text-overflow: ellipsis; }
  .ev .t { color: var(--dim); margin-right: 8px; }

  .k { display: inline-block; padding: 0 6px; font-size: 10px; letter-spacing: 0.1em;
       text-transform: uppercase; border: 1px solid; margin-right: 6px; }
  .k.ble  { color: var(--cyan);  border-color: rgba(0,229,255,0.4); }
  .k.wifi { color: var(--amber); border-color: rgba(255,176,0,0.4); }
  .dim { color: var(--dim); }

  .scroll { max-height: 460px; overflow: auto; }
  table { width: 100%; border-collapse: collapse; }
  th { position: sticky; top: 0; background: #071419; color: var(--dim); font-weight: 400;
       font-size: 10px; letter-spacing: 0.2em; text-transform: uppercase; text-align: left; padding: 6px; }
  td { padding: 5px 6px; border-bottom: 1px solid rgba(0,229,255,0.06); white-space: nowrap; }
  tr:hover td { background: rgba(0,229,255,0.04); }
  tr.new td { color: var(--green); }
  tr.new td:first-child { box-shadow: inset 2px 0 0 var(--green); }
  .sig { display: inline-flex; align-items: flex-end; gap: 2px; height: 17px; vertical-align: middle; margin-right: 6px; }
  .sig i { width: 3px; background: rgba(0,229,255,0.15); }
  .sig i.on { background: var(--green); box-shadow: 0 0 4px var(--green); }
  .empty { color: var(--dim); font-style: italic; }
  .tile .val.red { color: var(--red); text-shadow: 0 0 14px rgba(255,77,109,0.5); }
  .sec { display: inline-block; padding: 0 6px; font-size: 10px; letter-spacing: 0.08em; border: 1px solid; }
  .sec.bad  { color: var(--red);   border-color: rgba(255,77,109,0.5); background: rgba(255,77,109,0.08); }
  .sec.meh  { color: var(--amber); border-color: rgba(255,176,0,0.5); }
  .sec.good { color: var(--green); border-color: rgba(57,255,136,0.4); }
  .gap { margin-bottom: 12px; }
  .navlink { color: var(--cyan); text-decoration: none; border: 1px solid var(--line); padding: 2px 8px; margin-right: 6px; }
  .navlink:hover { background: rgba(0,229,255,0.08); }
</style>
</head><body>

<header>
  <div class="brand">RADIOSURVEY<small>// PASSIVE RF SURVEY</small></div>
  <div class="status"><a class="navlink" href="/map">MAP ›</a><span id="dot" class="dot"></span><span id="statusText">CONNECTING</span><span id="clock"></span></div>
</header>

<div class="tiles">
  <div class="panel tile"><div class="val" id="bleNow">0</div><div class="lbl">BLE active · 5 min</div></div>
  <div class="panel tile"><div class="val amber" id="wifiNow">0</div><div class="lbl">Wi-Fi APs active</div></div>
  <div class="panel tile"><div class="val green" id="newToday">0</div><div class="lbl">New today</div></div>
  <div class="panel tile"><div class="val" id="total">0</div><div class="lbl">Total logged</div></div>
  <div class="panel tile"><div class="val red" id="weakWifi">0</div><div class="lbl">Open / WEP Wi-Fi</div></div>
  <div class="panel tile"><div class="val" id="gpsVal">—</div><div class="lbl" id="gpsLbl">Phone GPS</div></div>
</div>

<div class="main">
  <div class="panel">
    <h2>Proximity radar <span id="radarCount">0 in range</span></h2>
    <div id="radarWrap"><canvas id="radar"></canvas></div>
    <div class="note">distance = signal strength · bearing is not real</div>
  </div>
  <div class="panel">
    <h2>Devices per minute <span>last 30 min</span></h2>
    <div class="chartbox"><canvas id="timeline"></canvas></div>
  </div>
</div>

<div class="row3">
  <div class="panel"><h2>Address types <span>last hour</span></h2><div id="types"></div></div>
  <div class="panel"><h2>Vendors <span>last hour</span></h2><div id="vendors"></div></div>
  <div class="panel"><h2>New device log</h2><div id="log"></div></div>
</div>

<div class="panel gap">
  <h2>Wi-Fi networks <span id="wifiCount"></span></h2>
  <div class="scroll"><table>
    <thead><tr><th>SSID</th><th>BSSID</th><th>Band</th><th>Ch</th><th>Security</th><th>Signal</th><th>Seen</th></tr></thead>
    <tbody id="wifiRows"></tbody>
  </table></div>
</div>

<div class="panel">
  <h2>Devices <span id="devCount"></span></h2>
  <div class="scroll"><table>
    <thead><tr><th>Kind</th><th>Address</th><th>Type</th><th>Vendor</th><th>Name</th><th>Signal</th><th>Seen</th></tr></thead>
    <tbody id="rows"></tbody>
  </table></div>
</div>

<script>
const $ = (id) => document.getElementById(id);

// Device names come from the air - anyone nearby can set them to anything,
// including HTML/JS. Always escape before putting them in the page.
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const ago = (s) => s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 3600)}h`;

function signal(rssi) {
  if (rssi == null) return "";
  const lvl = rssi > -50 ? 5 : rssi > -60 ? 4 : rssi > -70 ? 3 : rssi > -80 ? 2 : 1;
  let h = "";
  for (let i = 1; i <= 5; i++) h += `<i class="${i <= lvl ? "on" : ""}" style="height:${i * 3 + 2}px"></i>`;
  return `<span class="sig">${h}</span>`;
}

function tween(el, to) {
  const from = Number(el.dataset.v || 0);
  el.dataset.v = to;
  if (from === to) { el.textContent = to; return; }
  const t0 = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - t0) / 600);
    el.textContent = Math.round(from + (to - from) * (1 - Math.pow(1 - k, 3)));
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function bars(el, rows, key) {
  if (!rows.length) { el.innerHTML = '<div class="empty">no data yet</div>'; return; }
  const max = Math.max(...rows.map((r) => r.n));
  el.innerHTML = rows.map((r) => `
    <div class="bar"><span class="name">${esc(r[key])}</span>
    <span class="track"><span class="fill" style="width:${(r.n / max) * 100}%"></span></span>
    <span class="n">${r.n}</span></div>`).join("");
}

// Rate Wi-Fi security: open/WEP = anyone can read traffic, WPA1/TKIP = outdated
function secBadge(sec) {
  const s = sec || "?";
  const cls = s === "open" || s.includes("WEP") ? "bad"
            : s.includes("WPA2") || s.includes("WPA3") || s.includes("OWE") ? "good" : "meh";
  return `<span class="sec ${cls}">${esc(s === "open" ? "OPEN" : s)}</span>`;
}

function setStatus(cls, text) {
  $("dot").className = "dot " + cls;
  $("statusText").textContent = text;
}

setInterval(() => {
  $("clock").textContent = new Date().toLocaleTimeString("en-AU", { hour12: false });
}, 1000);

// ---------- chart ----------
const mono = { family: "ui-monospace, Menlo, Consolas, monospace", size: 10 };
const chart = typeof Chart === "undefined" ? null : new Chart($("timeline"), {
  type: "bar",
  data: { labels: [], datasets: [
    { label: "BLE",   data: [], backgroundColor: "rgba(0,229,255,0.45)", borderColor: "#00e5ff", borderWidth: 1 },
    { label: "WI-FI", data: [], backgroundColor: "rgba(255,176,0,0.45)", borderColor: "#ffb000", borderWidth: 1 },
  ]},
  options: {
    animation: false, responsive: true, maintainAspectRatio: false,
    scales: {
      x: { ticks: { color: "#5b7a86", maxTicksLimit: 8, font: mono }, grid: { color: "rgba(0,229,255,0.05)" } },
      y: { beginAtZero: true, ticks: { color: "#5b7a86", precision: 0, font: mono }, grid: { color: "rgba(0,229,255,0.07)" } },
    },
    plugins: { legend: { labels: { color: "#cfe9ef", font: mono, boxWidth: 10 } } },
  },
});

// ---------- radar ----------
const rc = $("radar");
const ctx = rc.getContext("2d");
let blips = [];
let sweep = 0;
let size = 0;

function sizeRadar() {
  size = $("radarWrap").clientWidth;
  const dpr = window.devicePixelRatio || 1;
  rc.style.width = rc.style.height = size + "px";
  rc.width = rc.height = size * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function drawRadar() {
  const c = size / 2, R = c - 6;
  ctx.clearRect(0, 0, size, size);

  // rings, crosshair, labels
  ctx.lineWidth = 1;
  ctx.strokeStyle = "rgba(0,229,255,0.18)";
  for (let i = 1; i <= 4; i++) { ctx.beginPath(); ctx.arc(c, c, (R * i) / 4, 0, Math.PI * 2); ctx.stroke(); }
  ctx.beginPath(); ctx.moveTo(c - R, c); ctx.lineTo(c + R, c); ctx.moveTo(c, c - R); ctx.lineTo(c, c + R); ctx.stroke();
  ctx.font = "10px ui-monospace, Menlo, monospace";
  ctx.fillStyle = "#5b7a86";
  for (let i = 1; i <= 4; i++) ctx.fillText(`${Math.round(-30 - 70 * i / 4)}`, c + 4, c - (R * i) / 4 + 12);

  // sweep beam with a fading trail
  sweep = (sweep + 1.5) % 360;
  ctx.lineWidth = 2;
  for (let i = 0; i < 45; i++) {
    const a = ((sweep - i) * Math.PI) / 180;
    ctx.strokeStyle = `rgba(0,229,255,${0.4 * (1 - i / 45)})`;
    ctx.beginPath(); ctx.moveTo(c, c); ctx.lineTo(c + R * Math.cos(a), c + R * Math.sin(a)); ctx.stroke();
  }

  // blips: closer to the centre = stronger signal
  for (const b of blips) {
    const rssi = b.rssi ?? -100;
    const dist = Math.min(1, Math.max(0.08, (-rssi - 30) / 70));
    const a = (b.angle * Math.PI) / 180;
    const x = c + R * dist * Math.cos(a), y = c + R * dist * Math.sin(a);
    const since = (sweep - b.angle + 360) % 360;          // degrees since the beam passed
    const glow = Math.max(0.25, 1 - since / 300);
    const col = b.kind === "wifi" ? "255,176,0" : b.is_new ? "57,255,136" : "0,229,255";
    ctx.shadowColor = `rgb(${col})`;
    ctx.shadowBlur = 14 * glow;
    ctx.fillStyle = `rgba(${col},${glow})`;
    ctx.beginPath(); ctx.arc(x, y, b.kind === "wifi" ? 4.5 : 3.5, 0, Math.PI * 2); ctx.fill();
    ctx.shadowBlur = 0;
    const label = b.name || b.vendor;
    if (label) {
      ctx.fillStyle = `rgba(207,233,239,${glow * 0.85})`;
      ctx.fillText(label.slice(0, 16), x + 7, y + 3);   // canvas text, so no HTML injection risk
    }
  }
  requestAnimationFrame(drawRadar);
}

window.addEventListener("resize", sizeRadar);
sizeRadar();
requestAnimationFrame(drawRadar);

// ---------- polling ----------
async function poll() {
  try {
    const res = await fetch("/api/state", { cache: "no-store" });
    const d = await res.json();

    tween($("bleNow"), d.stats.ble_now);
    tween($("wifiNow"), d.stats.wifi_now);
    tween($("newToday"), d.stats.new_today);
    tween($("total"), d.stats.total);
    tween($("weakWifi"), d.stats.weak_wifi);
    const g = d.gps;
    if (g && g.age < 60) {
      $("gpsVal").textContent = g.acc != null ? `±${Math.round(g.acc)}m` : "FIX";
      $("gpsVal").className = "val green";
      $("gpsLbl").textContent = `Phone GPS · ${g.speed != null ? Math.round(g.speed * 3.6) + " km/h · " : ""}${ago(g.age)} ago`;
    } else {
      $("gpsVal").textContent = "NO FIX";
      $("gpsVal").className = "val amber";
      $("gpsLbl").textContent = g ? `Phone GPS · last ${ago(g.age)} ago` : "Phone GPS · open /setup";
    }

    if (d.scanner_age !== null && d.scanner_age < 30) setStatus("live", "LIVE");
    else setStatus("idle", "SCANNER IDLE");

    bars($("types"), d.addr_types, "t");
    bars($("vendors"), d.vendors, "v");

    $("log").innerHTML = d.new_log.map((e) => `
      <div class="ev"><span class="t">${esc(e.time)}</span><span class="k ${esc(e.kind)}">${esc(e.kind)}</span>${esc(e.vendor || "unknown")}
      <span class="dim">${esc(e.addr_type)}</span> ${esc(e.name || "")}</div>`).join("")
      || '<div class="empty">nothing yet</div>';

    $("rows").innerHTML = d.devices.map((x) => `
      <tr class="${x.is_new ? "new" : ""}">
        <td><span class="k ${esc(x.kind)}">${esc(x.kind)}</span></td>
        <td>${esc(x.address)}</td>
        <td class="dim">${esc(x.addr_type)}</td>
        <td>${esc(x.vendor || "—")}</td>
        <td>${esc(x.name || "")}</td>
        <td>${signal(x.rssi)}<span class="dim">${x.rssi ?? ""}</span></td>
        <td class="dim">${ago(x.age)}</td>
      </tr>`).join("");
    $("devCount").textContent = `${d.devices.length} in last hour`;

    $("wifiRows").innerHTML = d.wifi.map((w) => `
      <tr>
        <td>${w.ssid ? esc(w.ssid) : '<span class="dim">(hidden)</span>'}</td>
        <td>${esc(w.address)}</td>
        <td class="dim">${w.band ? esc(w.band) + " GHz" : ""}</td>
        <td>${w.channel ?? ""}</td>
        <td>${secBadge(w.security)}</td>
        <td>${signal(w.rssi)}<span class="dim">${w.rssi ?? ""}</span></td>
        <td class="dim">${ago(w.age)}</td>
      </tr>`).join("") || '<tr><td colspan="7" class="empty">no networks yet</td></tr>';
    $("wifiCount").textContent = `${d.wifi.length} in last hour`;

    if (chart) {
      chart.data.labels = d.timeline.labels;
      chart.data.datasets[0].data = d.timeline.ble;
      chart.data.datasets[1].data = d.timeline.wifi;
      chart.update("none");
    }

    blips = d.radar;
    $("radarCount").textContent = `${d.radar.length} in range`;
  } catch (err) {
    setStatus("off", "OFFLINE");
  }
}

poll();
setInterval(poll, 2000);
</script>
</body></html>
"""


STYLE_BASE = r"""
  :root { --bg:#04070a; --panel:rgba(6,18,24,0.92); --line:rgba(0,229,255,0.16); --cyan:#00e5ff;
          --green:#39ff88; --amber:#ffb000; --red:#ff4d6d; --dim:#5b7a86; --text:#cfe9ef; }
  * { box-sizing: border-box; }
  html, body { margin: 0; background: var(--bg); color: var(--text);
               font: 13px/1.45 ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace; }
  a { color: var(--cyan); }
  .panel { position: relative; background: var(--panel); border: 1px solid var(--line); padding: 12px 14px; }
  .panel::before, .panel::after { content: ""; position: absolute; width: 10px; height: 10px; }
  .panel::before { top: -1px; left: -1px; border-top: 2px solid var(--cyan); border-left: 2px solid var(--cyan); }
  .panel::after { bottom: -1px; right: -1px; border-bottom: 2px solid var(--cyan); border-right: 2px solid var(--cyan); }
  h2 { margin: 0 0 10px; font-size: 11px; letter-spacing: .2em; color: var(--dim); text-transform: uppercase; }
  .brand { font-size: 18px; font-weight: 700; letter-spacing: .3em; color: var(--cyan); text-shadow: 0 0 12px rgba(0,229,255,.6); }
"""

SETUP_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>RADIOSURVEY · phone GPS setup</title>
<style>""" + STYLE_BASE + r"""
  body { padding: 18px; max-width: 640px; margin: 0 auto; }
  .panel { margin-top: 14px; }
  .btn { display: block; text-align: center; padding: 14px; margin: 10px 0 4px; font-weight: 700; letter-spacing: .15em;
         color: #04070a; background: var(--cyan); text-decoration: none; box-shadow: 0 0 18px rgba(0,229,255,.45); }
  code { display: block; word-break: break-all; background: #071419; border: 1px solid var(--line); padding: 8px; margin: 4px 0 10px; color: var(--green); }
  li { margin: 6px 0; }
  .dim { color: var(--dim); }
</style></head><body>
<div class="brand">RADIOSURVEY</div>
<div class="dim">// phone GPS setup</div>

<div class="panel">
  <h2>Option 1 · Overland (recommended)</h2>
  <ol>
    <li>Install <b>Overland GPS Tracker</b> from the App Store (free).</li>
    <li>On this iPhone, tap the button below. Overland opens with everything filled in.</li>
  </ol>
  <a class="btn" href="{{LINK}}">SET UP OVERLAND</a>
  <ol start="3">
    <li>Allow location access <b>Always</b>.</li>
    <li>Turn tracking on. Set accuracy to the highest option and the send interval short (about 10–30 s).</li>
  </ol>
</div>

<div class="panel">
  <h2>Option 2 · OwnTracks</h2>
  <ol>
    <li>Settings → Mode: <b>HTTP</b></li>
    <li>URL:</li>
  </ol>
  <code>{{ENDPOINT}}?token={{TOKEN}}</code>
  <ol start="3"><li>Switch the monitoring mode to <b>Move</b> for frequent updates.</li></ol>
</div>

<div class="panel">
  <h2>Manual settings</h2>
  Endpoint <code>{{ENDPOINT}}</code>
  Token <code>{{TOKEN}}</code>
  <div class="dim">Open this page using the Pi's IP address (not .local) so the link uses the IP.
  The token stops anything else on the network from posting fake locations.</div>
</div>
<p><a href="/">‹ dashboard</a> · <a href="/map">map ›</a></p>
</body></html>
"""

MAP_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>RADIOSURVEY · MAP</title>
<link rel="stylesheet" href="/static/leaflet/leaflet.css">
<script src="/static/leaflet/leaflet.js"></script>
<style>""" + STYLE_BASE + r"""
  html, body { height: 100%; overflow: hidden; }
  #map { position: absolute; inset: 0; background: #04070a; }
  .leaflet-container { font: inherit; }
  .leaflet-top { top: 54px; }
  .leaflet-tile-pane { filter: invert(1) hue-rotate(180deg) brightness(0.85) contrast(0.9) saturate(0.5); }
  .hud { position: absolute; z-index: 1000; }
  #top { top: 10px; left: 10px; right: 10px; display: flex; justify-content: space-between; align-items: center; gap: 10px;
         background: var(--panel); border: 1px solid var(--line); padding: 8px 12px; }
  #top a { text-decoration: none; border: 1px solid var(--line); padding: 2px 8px; }
  select { background: #071419; color: var(--cyan); border: 1px solid var(--line); font: inherit; padding: 3px 6px; }
  #stats { bottom: 22px; left: 10px; width: 280px; }
  #stats .row { display: flex; justify-content: space-between; padding: 2px 0; border-bottom: 1px dashed rgba(0,229,255,.08); }
  #stats .row b { color: var(--cyan); font-weight: 600; }
  #legend { bottom: 22px; right: 10px; width: 210px; }
  .sw { display: inline-block; width: 18px; height: 4px; margin-right: 6px; vertical-align: middle; }
  .dotk { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; vertical-align: middle; }
  .leaflet-popup-content-wrapper, .leaflet-popup-tip { background: #071419; color: var(--text); border: 1px solid var(--line); }
  .leaflet-popup-content { margin: 10px 12px; font: 12px/1.5 ui-monospace, Menlo, monospace; }
  .leaflet-control-attribution { background: rgba(4,7,10,.7) !important; color: var(--dim) !important; }
  .leaflet-control-attribution a { color: var(--dim) !important; }
  .leaflet-bar a { background: #071419; color: var(--cyan); border-color: var(--line); }
  .leaflet-control-layers { background: #071419; color: var(--text); border: 1px solid var(--line) !important; }
  #empty { top: 50%; left: 50%; transform: translate(-50%, -50%); text-align: center; display: none; max-width: 320px; }
  .you { animation: pulse 1.6s infinite; }
  @keyframes pulse { 50% { opacity: .35; } }
  #stats h2 { cursor: pointer; }
  #stats.min #statRows { display: none; }
  #stats.min h2 { margin: 0; }
  @media (max-width: 560px) { #legend { display: none; } #stats { width: auto; right: 10px; } .brand small { display: none; } }
</style></head><body>
<div id="map"></div>

<div id="top" class="hud">
  <div class="brand" style="font-size:15px">RADIOSURVEY<small style="font-size:10px;color:var(--dim);letter-spacing:.15em;margin-left:10px;font-weight:400;text-shadow:none">// MAP</small></div>
  <div>
    <select id="range">
      <option value="1">1 h</option><option value="3">3 h</option><option value="24" selected>24 h</option>
      <option value="72">3 days</option><option value="336">14 days</option>
    </select>
    <a href="/">‹ DASH</a>
  </div>
</div>

<div id="stats" class="hud panel"><h2>Survey ▾</h2><div id="statRows" class="dim">loading…</div></div>

<div id="legend" class="hud panel">
  <h2>Route · devices / min</h2>
  <div><span class="sw" style="background:#00e5ff"></span>quiet (&lt;20)</div>
  <div><span class="sw" style="background:#39ff88"></span>20–50</div>
  <div><span class="sw" style="background:#ffb000"></span>50–100</div>
  <div><span class="sw" style="background:#ff4d6d"></span>100+</div>
  <h2 style="margin-top:10px">Wi-Fi APs</h2>
  <div><span class="dotk" style="background:#39ff88"></span>WPA2 / WPA3</div>
  <div><span class="dotk" style="background:#ffb000"></span>WPA1 / other</div>
  <div><span class="dotk" style="background:#ff4d6d"></span>open / WEP</div>
  <div class="dim" style="margin-top:8px;font-size:10px">AP positions are estimates from where the signal was strongest.</div>
</div>

<div id="empty" class="hud panel">
  <h2>No GPS data yet</h2>
  Connect your iPhone's GPS on the <a href="/setup">setup page</a>, then go for a drive.
</div>

<script>
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

if (typeof L === "undefined") {
  $("statRows").textContent = "Leaflet is missing: download it into static/leaflet/ (see README).";
  throw new Error("Leaflet not loaded");
}

const map = L.map("map", { zoomControl: false, attributionControl: true }).setView([-26.63, 152.96], 12);
L.control.zoom({ position: "topright" }).addTo(map);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);

const routeLayer = L.layerGroup().addTo(map);
const apLayer = L.layerGroup().addTo(map);
const weakLayer = L.layerGroup();
const youLayer = L.layerGroup().addTo(map);
L.control.layers(null, { "Route": routeLayer, "Wi-Fi APs": apLayer, "Open / WEP only": weakLayer, "Phone": youLayer },
                 { position: "topright", collapsed: true }).addTo(map);

const busyColour = (n) => n >= 100 ? "#ff4d6d" : n >= 50 ? "#ffb000" : n >= 20 ? "#39ff88" : "#00e5ff";
const secColour = (s) => !s || s === "open" || s.includes("WEP") ? (s ? "#ff4d6d" : "#5b7a86")
                       : s.includes("WPA2") || s.includes("WPA3") || s.includes("OWE") ? "#39ff88" : "#ffb000";

let firstFit = true;

function drawRoute(track) {
  routeLayer.clearLayers();
  if (track.length < 2) return;
  // Join consecutive points that share a colour into one line (much faster than one line per segment)
  let run = [[track[0].lat, track[0].lon]];
  let colour = busyColour(track[0].ble + track[0].wifi);
  for (let i = 1; i < track.length; i++) {
    const p = track[i];
    const c = busyColour(p.ble + p.wifi);
    run.push([p.lat, p.lon]);
    if (c !== colour || i === track.length - 1) {
      L.polyline(run, { color: colour, weight: 9, opacity: 0.18 }).addTo(routeLayer);   // glow
      L.polyline(run, { color: colour, weight: 3.5, opacity: 0.95 }).addTo(routeLayer);
      run = [[p.lat, p.lon]];
      colour = c;
    }
  }
  // Clickable points every ~40 entries so you can see the time and counts
  for (let i = 0; i < track.length; i += 40) {
    const p = track[i];
    L.circleMarker([p.lat, p.lon], { radius: 3, color: "#cfe9ef", weight: 1, fillOpacity: 0.6 })
      .bindPopup(`<b>${esc(p.t)}</b><br>BLE ${p.ble} · Wi-Fi ${p.wifi} / min`).addTo(routeLayer);
  }
}

function apPopup(a) {
  return `<b>${a.ssid ? esc(a.ssid) : "<i>(hidden)</i>"}</b><br>
    <span style="color:${secColour(a.security)}">${esc(a.security === "open" ? "OPEN" : a.security || "?")}</span>
    · ch ${esc(a.channel ?? "?")} · ${a.channel ? (a.channel <= 14 ? "2.4" : "5") + " GHz" : ""}<br>
    ${esc(a.address)}${a.vendor ? " · " + esc(a.vendor) : ""}<br>
    best ${esc(a.rssi)} dBm · heard ${esc(a.heard)}×`;
}

function drawAps(aps) {
  apLayer.clearLayers(); weakLayer.clearLayers();
  for (const a of aps) {
    const col = secColour(a.security);
    const weak = col === "#ff4d6d";
    const m = () => L.circleMarker([a.lat, a.lon], {
      radius: weak ? 7 : 5, color: col, weight: weak ? 2 : 1, fillColor: col, fillOpacity: weak ? 0.5 : 0.35,
    }).bindPopup(apPopup(a));
    m().addTo(apLayer);
    if (weak) m().addTo(weakLayer);
  }
}

function drawYou(now) {
  youLayer.clearLayers();
  if (!now || now.age > 120) return;
  if (now.acc) L.circle([now.lat, now.lon], { radius: now.acc, color: "#00e5ff", weight: 1, fillOpacity: 0.08 }).addTo(youLayer);
  L.circleMarker([now.lat, now.lon], { radius: 7, color: "#fff", weight: 2, fillColor: "#00e5ff", fillOpacity: 1, className: "you" })
    .bindPopup(`You · ${now.age}s ago`).addTo(youLayer);
}

function drawStats(s) {
  if (!s) { $("statRows").innerHTML = '<span class="dim">no GPS points in this range</span>'; return; }
  const rows = [
    ["From", s.start.replace("T", " ").slice(5, 16)], ["To", s.end.replace("T", " ").slice(5, 16)],
    ["Distance", `${s.distance_km} km`], ["Top speed", s.max_speed_kmh != null ? `${s.max_speed_kmh} km/h` : "—"],
    ["Devices placed", s.devices_located], ["Wi-Fi APs mapped", s.aps_mapped],
    ["Open / WEP APs", s.weak_aps], ["Busiest minute", s.busiest_minute || "—"], ["GPS points", s.gps_points],
  ];
  $("statRows").innerHTML = rows.map(([k, v]) => `<div class="row"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("");
}

async function load() {
  try {
    const res = await fetch(`/api/map?hours=${$("range").value}`, { cache: "no-store" });
    const d = await res.json();
    $("empty").style.display = d.track.length || d.now ? "none" : "block";
    drawRoute(d.track); drawAps(d.aps); drawYou(d.now); drawStats(d.summary);
    if (firstFit && d.track.length > 1) {
      map.fitBounds(L.latLngBounds(d.track.map((p) => [p.lat, p.lon])), { padding: [60, 60] });
      firstFit = false;
    } else if (firstFit && d.now) {
      map.setView([d.now.lat, d.now.lon], 16); firstFit = false;
    }
  } catch (e) {
    $("statRows").innerHTML = '<span style="color:var(--red)">OFFLINE</span>';
  }
}

$("range").addEventListener("change", () => { firstFit = true; load(); });
// Tap "Survey" to hide/show the stats (starts hidden on phones so the map has room)
if (window.innerWidth < 560) $("stats").classList.add("min");
$("stats").querySelector("h2").addEventListener("click", () => $("stats").classList.toggle("min"));
load();
setInterval(load, 10000);
</script>
</body></html>
"""


@app.post("/api/location")
def receive_location():
    """The phone posts its GPS here (Overland or OwnTracks format)."""
    auth = request.headers.get("Authorization", "")
    sent = request.args.get("token") or (auth[7:] if auth.startswith("Bearer ") else "")
    if not secrets.compare_digest(sent, TOKEN):
        return jsonify({"error": "bad token"}), 401
    body = request.get_json(silent=True, force=True)
    points = geo.parse_payload(body)
    if points:
        conn = db.connect()
        db.add_locations(conn, points)
        conn.close()
    # Overland deletes its queued batch only after it sees {"result": "ok"}
    if isinstance(body, dict) and "locations" in body:
        return jsonify({"result": "ok"})
    return jsonify([])   # OwnTracks expects a JSON array


@app.route("/api/map")
def map_data():
    hours = min(max(request.args.get("hours", default=24, type=float), 0.25), 24 * 14)
    since = iso(datetime.now() - timedelta(hours=hours))
    conn = db.connect()
    data = geo.build_map(conn, since, mask)
    loc = db.latest_location(conn)
    conn.close()
    data["now"] = None if not loc else {"lat": loc[1], "lon": loc[2], "acc": loc[3],
                                        "age": int((datetime.now() - datetime.fromisoformat(loc[0])).total_seconds())}
    return jsonify(data)


@app.route("/setup")
def setup():
    endpoint = f"http://{request.host}/api/location"
    link = ("overland://setup?url=" + quote(endpoint, safe="") +
            "&token=" + quote(TOKEN, safe="") + "&device_id=iphone")
    return Response(SETUP_PAGE.replace("{{LINK}}", html.escape(link))
                               .replace("{{ENDPOINT}}", html.escape(endpoint))
                               .replace("{{TOKEN}}", html.escape(TOKEN)), mimetype="text/html")


@app.route("/map")
def map_page():
    return Response(MAP_PAGE, mimetype="text/html")


@app.route("/")
def index():
    return Response(PAGE, mimetype="text/html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)