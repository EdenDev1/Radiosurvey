import hashlib
import sqlite3
from datetime import datetime, timedelta

from flask import Flask, Response, jsonify

import db

app = Flask(__name__)

MASK_ADDRESSES = True    # hide the last 3 bytes of each address (safe for screenshots)
ACTIVE_MINUTES = 5       # "active" = seen in the last N minutes
RADAR_SECONDS = 60       # devices heard in the last N seconds show on the radar
TIMELINE_MINUTES = 30    # how much history the chart shows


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
</style>
</head><body>

<header>
  <div class="brand">RADIOSURVEY<small>// PASSIVE RF SURVEY</small></div>
  <div class="status"><span id="dot" class="dot"></span><span id="statusText">CONNECTING</span><span id="clock"></span></div>
</header>

<div class="tiles">
  <div class="panel tile"><div class="val" id="bleNow">0</div><div class="lbl">BLE active · 5 min</div></div>
  <div class="panel tile"><div class="val amber" id="wifiNow">0</div><div class="lbl">Wi-Fi APs active</div></div>
  <div class="panel tile"><div class="val green" id="newToday">0</div><div class="lbl">New today</div></div>
  <div class="panel tile"><div class="val" id="total">0</div><div class="lbl">Total logged</div></div>
  <div class="panel tile"><div class="val red" id="weakWifi">0</div><div class="lbl">Open / WEP Wi-Fi</div></div>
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


@app.route("/")
def index():
    return Response(PAGE, mimetype="text/html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)