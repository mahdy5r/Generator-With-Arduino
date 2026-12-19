"""
Arduino Function Generator - Streamlit app (works with Generator.ino on an Arduino Uno)

Run it on the computer the Arduino is plugged into:
    pip install -r requirements.txt
    streamlit run app.py

Python (pySerial) talks to the Arduino. The panel (knobs, animated waveform) is a small
custom Streamlit component that is written next to this file on first run.
"""
import threading
import time
from pathlib import Path

import serial
import serial.tools.list_ports
import streamlit as st
import streamlit.components.v1 as components

BAUD = 250000
DEFAULTS = {"w": 0, "f": 100.0, "a": 2.0, "o": 2.5, "d": 50, "en": True}

# --------------------------------------------------------------------------------------
# Front-end of the panel (HTML/JS), written to disk so Streamlit can serve it as a component
# --------------------------------------------------------------------------------------
PANEL_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { --bg:#0b0f0c; --panel:#141a16; --line:#25302a; --txt:#cfe8d5; --acc:#39ff7a; }
  * { box-sizing: border-box; }
  html, body { margin:0; background:var(--bg); color:var(--txt); font:14px/1.4 system-ui, sans-serif; }
  body { padding:4px 2px 12px; }
  .bar { display:flex; flex-wrap:wrap; gap:10px; align-items:center; background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:10px; margin-bottom:10px; }
  button { background:#1d2620; color:var(--txt); border:1px solid var(--line); border-radius:6px; padding:6px 14px; font:inherit; cursor:pointer; }
  button:hover { border-color:var(--acc); }
  button.active { background:var(--acc); color:#04140a; border-color:var(--acc); font-weight:600; }
  button.off { background:#3a1b1b; border-color:#7a2e2e; }
  .led { width:10px; height:10px; border-radius:50%; background:#c33; display:inline-block; margin-right:6px; }
  .led.on { background:var(--acc); box-shadow:0 0 8px var(--acc); }
  .sep { width:1px; height:24px; background:var(--line); }
  canvas { width:100%; height:auto; display:block; background:#050806; border:2px solid var(--line); border-radius:8px; }
  .knobs { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin-top:10px; }
  .knob { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:8px; text-align:center; user-select:none; transition:opacity .2s; }
  .knob.dim { opacity:.35; pointer-events:none; }
  .kl { font-size:12px; text-transform:uppercase; opacity:.7; }
  .knob svg { touch-action:none; cursor:grab; }
  .knob svg:active { cursor:grabbing; }
  .knob .body { fill:#1d2620; stroke:#33443a; stroke-width:2; }
  .knob .track { fill:none; stroke:#26332b; stroke-width:5; stroke-linecap:round; }
  .knob .val { fill:none; stroke:var(--acc); stroke-width:5; stroke-linecap:round; }
  .knob .ptr line { stroke:var(--acc); stroke-width:4; stroke-linecap:round; }
  .kv { display:flex; justify-content:center; align-items:center; gap:4px; }
  .kv input { width:80px; background:#0b0f0c; color:var(--acc); border:1px solid var(--line); border-radius:6px; padding:4px 6px; font:600 15px ui-monospace, monospace; text-align:right; }
  .meas { display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); gap:8px; margin-top:10px; }
  .meas div { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:8px 10px; }
  .meas span { display:block; font-size:11px; opacity:.6; text-transform:uppercase; }
  .meas b { font:600 18px ui-monospace, monospace; color:var(--acc); }
  #msg { margin-top:10px; font-size:12px; opacity:.7; }
  #clip { color:#ffb347; font-weight:600; }
</style>
</head>
<body>

<div class="bar">
  <span><i class="led" id="led"></i><span id="status">Disconnected</span></span>
  <i class="sep"></i>
  <button class="wave active" data-w="0">Sine</button>
  <button class="wave" data-w="1">Square</button>
  <button class="wave" data-w="2">Triangle</button>
  <button class="wave" data-w="3">Sawtooth</button>
  <i class="sep"></i>
  <button id="out">Output ON</button>
  <span id="clip"></span>
</div>

<canvas id="scr" width="1000" height="500"></canvas>
<div class="knobs" id="knobs"></div>

<div class="meas">
  <div><span>Frequency</span><b id="m-f">&mdash;</b></div>
  <div><span>Period</span><b id="m-t">&mdash;</b></div>
  <div><span>Vpp</span><b id="m-pp">&mdash;</b></div>
  <div><span>Vmax</span><b id="m-max">&mdash;</b></div>
  <div><span>Vmin</span><b id="m-min">&mdash;</b></div>
  <div><span>Vavg</span><b id="m-avg">&mdash;</b></div>
  <div><span>Time/div</span><b id="m-td">&mdash;</b></div>
</div>
<div id="msg">Press on a knob and move the mouse in a circle around it to turn it (Shift = fine), or use the mouse wheel, type a value, or double-click to reset. The screen shows the waveform the Arduino reports it is generating (8-bit PWM, about 20 mV per step). The trace scrolls at a visual speed that grows with frequency; the real period is in the readouts. The Time/div knob zooms the time axis (limited to 0.5&ndash;40 periods on screen).</div>

<script>
// ---------- Streamlit component protocol ----------
function post(m) { window.parent.postMessage(Object.assign({ isStreamlitMessage: true }, m), '*'); }
const ST = {
  ready:  () => post({ type: 'streamlit:componentReady', apiVersion: 1 }),
  value:  v  => post({ type: 'streamlit:setComponentValue', value: v, dataType: 'json' }),
  height: h  => post({ type: 'streamlit:setFrameHeight', height: h }),
};

const W = 1000, H = 500;
const ctx = document.getElementById('scr').getContext('2d');
const $ = id => document.getElementById(id);
const state = { w: 0, f: 100, a: 2, o: 2.5, d: 50, en: true };
let link = { connected: false, alive: false, frame: null, port: '' };
let inited = false, emitT = null;

function emit() { if (!emitT) emitT = setTimeout(() => { emitT = null; ST.value(Object.assign({}, state)); }, 80); }

window.addEventListener('message', e => {
  if (!e.data || e.data.type !== 'streamlit:render') return;
  link = Object.assign({ connected: false, alive: false, frame: null, port: '' }, e.data.args || {});
  const live = link.connected && link.alive;
  $('led').classList.toggle('on', live);
  $('status').textContent = !link.connected ? 'Disconnected (pick a port in the sidebar)'
                          : !link.alive ? 'Connected, no data' : 'Connected \u00b7 ' + link.port;
  if (!inited) { inited = true; ST.value(Object.assign({}, state)); }
});
ST.ready();
new ResizeObserver(() => ST.height(Math.ceil(document.body.getBoundingClientRect().height) + 16)).observe(document.body);

// ---------- controls ----------
document.querySelectorAll('.wave').forEach(b => b.onclick = () => {
  state.w = +b.dataset.w;
  document.querySelectorAll('.wave').forEach(x => x.classList.toggle('active', x === b));
  knobs.d.root.classList.toggle('dim', state.w !== 1);
  emit();
});
$('out').onclick = () => {
  state.en = !state.en;
  $('out').textContent = state.en ? 'Output ON' : 'Output OFF';
  $('out').classList.toggle('off', !state.en);
  emit();
};

// ---------- knobs ----------
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
function polar(a, r) { const t = a * Math.PI / 180; return [r * Math.sin(t), -r * Math.cos(t)]; }
function arc(a0, a1, r) {
  if (a1 - a0 < 0.5) return '';
  const [x0, y0] = polar(a0, r), [x1, y1] = polar(a1, r);
  return `M${x0.toFixed(2)} ${y0.toFixed(2)} A${r} ${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}

function makeKnob(cfg) {
  const root = document.createElement('div');
  root.className = 'knob';
  root.innerHTML = `
    <div class="kl">${cfg.label}</div>
    <svg viewBox="-60 -60 120 120" width="120" height="120">
      <path class="track" d="${arc(-135, 135, 52)}"/>
      <path class="val"/>
      <circle class="body" r="40"/>
      <g class="ptr"><line x1="0" y1="-12" x2="0" y2="-34"/></g>
    </svg>
    <div class="kv"><input type="number" step="any"><span>${cfg.unit}</span></div>`;
  $('knobs').appendChild(root);
  const svg = root.querySelector('svg'), val = root.querySelector('.val'), ptr = root.querySelector('.ptr'), inp = root.querySelector('input');
  let v = cfg.value;
  const toT = x => cfg.log ? Math.log(x / cfg.min) / Math.log(cfg.max / cfg.min) : (x - cfg.min) / (cfg.max - cfg.min);
  const fromT = t => cfg.log ? cfg.min * Math.exp(t * Math.log(cfg.max / cfg.min)) : cfg.min + t * (cfg.max - cfg.min);
  const round = x => +x.toFixed(cfg.dec);

  function draw() {
    const ang = -135 + 270 * toT(v);
    ptr.setAttribute('transform', `rotate(${ang})`);
    val.setAttribute('d', arc(-135, ang, 52));
    if (document.activeElement !== inp) inp.value = v.toFixed(cfg.dec);
  }
  function set(x, notify = true) {
    v = round(clamp(x, cfg.min, cfg.max));
    draw();
    if (notify) cfg.onChange(v);
  }

  // circular drag: the knob follows the angle of the mouse around its center
  let dragging = false, lastA = 0, tNow = 0;
  const angleOf = e => {
    const r = svg.getBoundingClientRect();
    const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2);
    return { a: Math.atan2(dx, -dy) * 180 / Math.PI, d: Math.hypot(dx, dy) };
  };
  svg.addEventListener('pointerdown', e => { dragging = true; lastA = angleOf(e).a; tNow = toT(v); svg.setPointerCapture(e.pointerId); });
  svg.addEventListener('pointermove', e => {
    if (!dragging) return;
    const { a, d } = angleOf(e);
    if (d < 8) return;
    let da = a - lastA;
    if (da > 180) da -= 360; else if (da < -180) da += 360;
    lastA = a;
    tNow = clamp(tNow + da / 270 * (e.shiftKey ? 0.2 : 1), 0, 1);
    set(fromT(tNow));
  });
  svg.addEventListener('pointerup', () => dragging = false);
  svg.addEventListener('wheel', e => { e.preventDefault(); set(fromT(clamp(toT(v) - Math.sign(e.deltaY) * (e.shiftKey ? 0.002 : 0.01), 0, 1))); }, { passive: false });
  svg.addEventListener('dblclick', () => set(cfg.value));
  inp.addEventListener('change', () => { const x = parseFloat(inp.value); if (Number.isFinite(x)) set(x); else draw(); });
  inp.addEventListener('blur', draw);

  set(cfg.value, false);
  return { root, set };
}

const view = { tdiv: 0.002 };   // time per division in seconds (display only, not sent to the Arduino)
const knobs = {
  f: makeKnob({ label: 'Frequency', unit: 'Hz', min: 1, max: 5000, log: true, value: 100, dec: 1, onChange: x => { state.f = x; state.fk = 1; emit(); } }),
  a: makeKnob({ label: 'Amplitude (Vpp)', unit: 'V', min: 0, max: 5, value: 2, dec: 2, onChange: x => { state.a = x; emit(); } }),
  o: makeKnob({ label: 'Offset', unit: 'V', min: 0, max: 5, value: 2.5, dec: 2, onChange: x => { state.o = x; emit(); } }),
  d: makeKnob({ label: 'Duty (square)', unit: '%', min: 1, max: 99, value: 50, dec: 0, onChange: x => { state.d = x; emit(); } }),
  t: makeKnob({ label: 'Time/div', unit: 'ms', min: 0.01, max: 1000, log: true, value: 2, dec: 2, onChange: x => { view.tdiv = x / 1000; } }),
};
knobs.d.root.classList.add('dim');

// ---------- screen ----------
function grid() {
  ctx.fillStyle = '#050806'; ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = '#16251b'; ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i <= 10; i++) { ctx.moveTo(i * W / 10, 0); ctx.lineTo(i * W / 10, H); ctx.moveTo(0, i * H / 10); ctx.lineTo(W, i * H / 10); }
  ctx.stroke();
  ctx.strokeStyle = '#2b4a36';
  ctx.beginPath(); ctx.moveTo(0, H / 2); ctx.lineTo(W, H / 2); ctx.moveTo(W / 2, 0); ctx.lineTo(W / 2, H); ctx.stroke();
  ctx.fillStyle = '#4b7a5c'; ctx.font = '11px ui-monospace, monospace';
  for (let i = 0; i <= 10; i += 2) ctx.fillText((5 - i * 0.5).toFixed(1) + ' V', 4, Math.min(H - 4, i * H / 10 + 12));
}
const yOf = v => H - (v / 5) * H;
const fmtF = f => f >= 1000 ? (f / 1000).toFixed(3) + ' kHz' : f.toFixed(2) + ' Hz';
const fmtT = t => t >= 1 ? t.toFixed(2) + ' s' : t >= 1e-3 ? (t * 1e3).toFixed(2) + ' ms' : (t * 1e6).toFixed(1) + ' \u00b5s';
function clearMeas() { for (const id of ['m-f','m-t','m-pp','m-max','m-min','m-avg','m-td']) $(id).textContent = '\u2014'; }

let scrollPos = 0, lastTs = 0;
function render(ts) {
  grid();
  const dt = lastTs ? Math.min(0.1, (ts - lastTs) / 1000) : 0;
  lastTs = ts;
  const frame = link.frame;
  if (!(link.connected && link.alive && frame)) {
    ctx.fillStyle = '#3a5a46'; ctx.font = '600 28px system-ui'; ctx.textAlign = 'center';
    ctx.fillText(link.connected ? (link.alive ? 'WAITING FOR ARDUINO...' : 'NO SIGNAL') : 'NO SIGNAL', W / 2, H / 2 - 10);
    ctx.textAlign = 'left';
    clearMeas(); $('clip').textContent = '';
    requestAnimationFrame(render); return;
  }

  const v = frame.s.map(x => x * 5 / 255);
  const wave = frame.w;
  const pRaw = 10 * view.tdiv * frame.f;                       // periods across the 10 divisions
  const P = clamp(pRaw, 0.5, 40);
  const speed = Math.min(8, 0.15 * Math.sqrt(frame.f));        // visual periods per second, grows with frequency
  scrollPos = (scrollPos + speed * dt) % 1;                    // phase offset, in periods
  ctx.strokeStyle = '#39ff7a'; ctx.lineWidth = 2; ctx.shadowColor = '#39ff7a'; ctx.shadowBlur = 6;
  ctx.beginPath();
  let prevY = 0;
  for (let x = 0; x <= W; x += 2) {
    const ph = (((x / W * P + scrollPos) % 1) + 1) % 1 * 128;
    const i = Math.floor(ph), fr = ph - i;
    const y = wave === 1 ? yOf(v[i]) : yOf(v[i] * (1 - fr) + v[(i + 1) % 128] * fr);
    if (x === 0) ctx.moveTo(x, y);
    else { if (wave === 1) ctx.lineTo(x, prevY); ctx.lineTo(x, y); }   // square: sharp edges
    prevY = y;
  }
  ctx.stroke(); ctx.shadowBlur = 0; ctx.lineWidth = 1;

  let mx = -1, mn = 99, sum = 0;
  for (const x of v) { if (x > mx) mx = x; if (x < mn) mn = x; sum += x; }
  const T = 1 / frame.f;
  $('m-f').textContent = fmtF(frame.f);
  $('m-t').textContent = fmtT(T);
  $('m-pp').textContent = (mx - mn).toFixed(2) + ' V';
  $('m-max').textContent = mx.toFixed(2) + ' V';
  $('m-min').textContent = mn.toFixed(2) + ' V';
  $('m-avg').textContent = (sum / 128).toFixed(2) + ' V';
  $('m-td').textContent = fmtT(P * T / 10) + (P !== pRaw ? ' (limit)' : '');
  $('clip').textContent = (state.en && (state.o + state.a / 2 > 5.001 || state.o - state.a / 2 < -0.001)) ? 'Clipped to 0\u20135 V' : '';
  requestAnimationFrame(render);
}
requestAnimationFrame(render);
</script>
</body>
</html>
"""

FRONT_DIR = Path(__file__).parent / "_fg_frontend"
FRONT_DIR.mkdir(exist_ok=True)
_index = FRONT_DIR / "index.html"
if not _index.exists() or _index.read_text(encoding="utf-8") != PANEL_HTML:
    _index.write_text(PANEL_HTML, encoding="utf-8")

panel = components.declare_component("fg_panel", path=str(FRONT_DIR))


# --------------------------------------------------------------------------------------
# Serial link to the Arduino (one shared connection)
# --------------------------------------------------------------------------------------
class Link:
    def __init__(self):
        self.lock = threading.RLock()
        self.ser = None
        self.port = ""
        self.buf = b""
        self.frame = None          # {"f": Hz, "s": [128 ints], "w": wave index}
        self.seq = 0
        self.last_rx = 0.0
        self.connect_time = 0.0
        self.settings = dict(DEFAULTS)

    @property
    def connected(self):
        return self.ser is not None and self.ser.is_open

    @property
    def alive(self):
        return self.connected and (time.time() - self.last_rx) < 2.0

    def connect(self, port):
        with self.lock:
            self.close()
            self.ser = serial.Serial(port, BAUD, timeout=0, write_timeout=1)
            self.port = port
            self.buf = b""
            self.frame = None
            self.last_rx = time.time()
            self.connect_time = time.time()

    def close(self):
        with self.lock:
            try:
                if self.ser is not None:
                    self.ser.close()
            except Exception:
                pass
            self.ser = None
            self.frame = None
            self.buf = b""

    def send(self):
        with self.lock:
            if not self.connected:
                return
            s = self.settings
            line = "S{} {} {} {} {} {}\n".format(
                int(s["w"]), round(float(s["f"]) * 10), round(float(s["a"]) * 1000),
                round(float(s["o"]) * 1000), round(float(s["d"])), 1 if s["en"] else 0)
            try:
                self.ser.write(line.encode())
            except Exception:
                self.close()

    def poll(self):
        with self.lock:
            if not self.connected:
                return
            try:
                n = self.ser.in_waiting
                data = self.ser.read(n) if n else b""
            except Exception:                      # unplugged
                self.close()
                return
            if data:
                self.buf += data
                if len(self.buf) > 20000:
                    self.buf = b""
            while b"\n" in self.buf:
                raw, self.buf = self.buf.split(b"\n", 1)
                self._on_line(raw.decode(errors="ignore").strip())
            # fallback: Uno did not announce READY (no auto-reset), push settings once
            if self.frame is None and self.connect_time and time.time() - self.connect_time > 3.0:
                self.connect_time = 0.0
                self.send()

    def _on_line(self, line):
        self.last_rx = time.time()
        if line == "READY":
            self.connect_time = 0.0
            self.send()
        elif line.startswith("D,"):
            try:
                p = line.split(",")
                f = float(p[1])
                s = [int(x) for x in p[2:]]
                if len(s) == 128 and all(0 <= x <= 255 for x in s):
                    self.frame = {"f": f, "s": s, "w": int(self.settings["w"])}
                    self.seq += 1
            except ValueError:
                pass

    def send_and_wait(self, timeout=0.4):
        with self.lock:
            seq = self.seq
            self.send()
            t0 = time.time()
            while self.connected and self.seq == seq and time.time() - t0 < timeout:
                time.sleep(0.01)
                self.poll()


@st.cache_resource
def get_link():
    return Link()


# --------------------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------------------
st.set_page_config(page_title="Arduino Function Generator", page_icon="\u3030\ufe0f", layout="wide")
st.markdown(
    """
    <style>
      .stApp { background:#0b0f0c; color:#cfe8d5; }
      [data-testid="stSidebar"] { background:#141a16; }
      .block-container { padding-top:1.2rem; }
      h1 { font-size:1.2rem !important; letter-spacing:.05em; }
    </style>
    """,
    unsafe_allow_html=True,
)
st.title("ARDUINO FUNCTION GENERATOR \u00b7 PIN 9 \u00b7 0\u20135 V")

link = get_link()

with st.sidebar:
    st.header("Arduino")
    ports = list(serial.tools.list_ports.comports())
    options = {f"{p.device} \u2014 {p.description}": p.device for p in ports}
    labels = list(options.keys())
    default = 0
    for i, p in enumerate(ports):
        text = f"{p.description} {p.manufacturer or ''}".lower()
        if "arduino" in text or "ch340" in text or p.vid in (0x2341, 0x1A86):
            default = i
            break
    if labels:
        choice = st.selectbox("Serial port", labels, index=default)
    else:
        choice = None
        st.warning("No serial ports found. Plug in the Arduino, then press R.")

    c1, c2 = st.columns(2)
    if c1.button("Connect", use_container_width=True, disabled=choice is None):
        try:
            current = st.session_state.get("fg")
            if isinstance(current, dict):
                link.settings = current
            link.connect(options[choice])
        except Exception as e:
            st.error(f"Could not open the port: {e}\n\nClose the Arduino IDE Serial Monitor and try again.")
    if c2.button("Disconnect", use_container_width=True):
        link.close()
    st.caption("Upload Generator.ino to the Uno first. Run this app on the computer the Arduino is plugged into.")


@st.fragment(run_every=0.5)
def live_panel():
    link.poll()
    val = st.session_state.get("fg")
    if isinstance(val, dict) and val != link.settings:
        link.settings = val
        if link.connected:
            link.send_and_wait()
    panel(
        connected=link.connected,
        alive=link.alive,
        port=link.port,
        frame=link.frame,
        key="fg",
        default=None,
    )


live_panel()
