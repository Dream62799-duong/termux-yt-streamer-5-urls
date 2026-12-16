import os
import json
import time
import random
import shlex
import urllib.parse
import subprocess
import signal
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import html

# =========================================================================
# PART 1: DEFAULT CONFIGURATION
# =========================================================================
PORT = 8088
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VN_TZ = timezone(timedelta(hours=7))

DEFAULT_SLOTS = [
    {"dir": os.path.join(BASE_DIR, "music"), "time": "00:00"},
    {"dir": "", "time": "06:00"},
    {"dir": "", "time": "12:00"},
    {"dir": "", "time": "18:00"},
    {"dir": "", "time": "22:00"},
]

DEFAULT_CONFIG = {
    "rtmp_url": "rtmp://a.rtmp.youtube.com/live2",
    "stream_key": "",
    "title": "24/7 Chill & Relax Music - No Ads",
    "music_dir": os.path.join(BASE_DIR, "music"),
    "music_slots": [s.copy() for s in DEFAULT_SLOTS],
    "auto_schedule": True,
}

BG_IMAGE      = os.path.join(BASE_DIR, "anh.jpg")
BG_VIDEO      = os.path.join(BASE_DIR, "bg_loop.mp4")
PLAYLIST_FILE = os.path.join(BASE_DIR, "playlist.txt")
PID_FILE      = os.path.join(BASE_DIR, "stream.pid")
LOG_FILE      = os.path.join(BASE_DIR, "stream.log")
CONFIG_FILE   = os.path.join(BASE_DIR, "stream_config.json")
SH_FILE       = os.path.join(BASE_DIR, "run_ffmpeg.sh")

SUPPORTED_EXTS = (".mp3", ".m4a", ".opus", ".ogg", ".webm", ".wav", ".flac")

# =========================================================================
# PART 2: MULTI-FOLDER SCANNING, VN SCHEDULER & FFMPEG CONTROL
# =========================================================================
def get_vn_now():
    return datetime.now(VN_TZ)

def parse_hhmm(t_str):
    if not t_str:
        return None
    parts = t_str.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        h = int(parts[0])
        m = int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except ValueError:
        pass
    return None

def normalize_slots(raw_slots, fallback_dir=""):
    slots = []
    for i in range(5):
        default_item = DEFAULT_SLOTS[i].copy()
        if i == 0 and fallback_dir:
            default_item["dir"] = fallback_dir
        item = raw_slots[i] if isinstance(raw_slots, list) and i < len(raw_slots) and isinstance(raw_slots[i], dict) else {}
        d_val = str(item.get("dir", default_item["dir"]) or "").strip()
        t_val = str(item.get("time", default_item["time"]) or "").strip()
        if parse_hhmm(t_val) is None:
            t_val = default_item["time"]
        slots.append({"dir": d_val, "time": t_val})
    return slots

def load_config():
    cfg = {
        "rtmp_url": DEFAULT_CONFIG["rtmp_url"],
        "stream_key": DEFAULT_CONFIG["stream_key"],
        "title": DEFAULT_CONFIG["title"],
        "music_dir": DEFAULT_CONFIG["music_dir"],
        "music_slots": [s.copy() for s in DEFAULT_SLOTS],
        "auto_schedule": True,
    }
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                for k in ("rtmp_url", "stream_key", "title", "music_dir"):
                    if k in saved and saved[k] is not None:
                        cfg[k] = str(saved[k])
                if "auto_schedule" in saved:
                    cfg["auto_schedule"] = bool(saved["auto_schedule"])
                if "music_slots" in saved and isinstance(saved["music_slots"], list):
                    cfg["music_slots"] = normalize_slots(saved["music_slots"], cfg["music_dir"])
                elif saved.get("music_dir"):
                    cfg["music_slots"] = normalize_slots([{"dir": saved["music_dir"], "time": "00:00"}], saved["music_dir"])
        except Exception as e:
            print(f"[DEBUG] Failed to read config: {e}")
    else:
        cfg["music_slots"] = normalize_slots(DEFAULT_SLOTS, cfg["music_dir"])
    return cfg

def save_config(cfg):
    cfg["music_slots"] = normalize_slots(cfg.get("music_slots"), cfg.get("music_dir", ""))
    active_raw, _ = select_active_slot_raw_dirs(cfg)
    if active_raw:
        cfg["music_dir"] = active_raw
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

def select_active_slot_raw_dirs(cfg, now_vn=None):
    """Select raw_dirs from the 5 slots based on the current VN time (UTC+7)."""
    if now_vn is None:
        now_vn = get_vn_now()
    now_mins = now_vn.hour * 60 + now_vn.minute

    slots = normalize_slots(cfg.get("music_slots"), cfg.get("music_dir", ""))
    active_candidates = []
    for idx, s in enumerate(slots):
        mins = parse_hhmm(s.get("time", ""))
        raw_d = (s.get("dir") or "").strip()
        if mins is not None and raw_d:
            active_candidates.append((mins, idx, s["time"], raw_d))

    if active_candidates:
        # Sort by time of day (00:00 -> 23:59)
        active_candidates.sort(key=lambda x: (x[0], x[1]))
        chosen = None
        for item in active_candidates:
            if item[0] <= now_mins:
                chosen = item
        # If current time is earlier than the earliest slot of the day -> use the latest slot from yesterday
        if chosen is None:
            chosen = active_candidates[-1]
        _, idx, t_str, raw_d = chosen
        return raw_d, f"Slot #{idx + 1} ({t_str} VN)"

    fallback = (cfg.get("music_dir") or DEFAULT_CONFIG["music_dir"]).strip()
    return fallback, "Default"

def parse_music_dirs(raw_input):
    try:
        tokens = shlex.split(raw_input.strip())
    except ValueError:
        tokens = raw_input.strip().split()
    return [os.path.expanduser(t.strip('"').strip("'")) for t in tokens if t.strip('"').strip("'")]

def scan_local_music(raw_input):
    dirs = parse_music_dirs(raw_input)
    files = set()
    missing_dirs = []

    for folder_path in dirs:
        print(f"[DEBUG] Scanning music folder: {folder_path}")
        if not os.path.exists(folder_path) or not os.path.isdir(folder_path):
            print(f"[DEBUG] Warning - Folder not found: {folder_path}")
            missing_dirs.append(folder_path)
            continue

        for root, _, filenames in os.walk(folder_path):
            for name in filenames:
                if name.lower().endswith(SUPPORTED_EXTS):
                    files.add(os.path.abspath(os.path.join(root, name)))

    print(f"[DEBUG] Found {len(files)} valid tracks across {len(dirs) - len(missing_dirs)}/{len(dirs)} folders.")
    return list(files), missing_dirs

def is_stream_running():
    if not os.path.exists(PID_FILE):
        return False
    try:
        with open(PID_FILE, "r") as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return True
    except Exception:
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)
        return False

def start_stream(cfg, now_vn=None, reason_prefix=""):
    rtmp_server = cfg["rtmp_url"].strip().rstrip("/")
    stream_key  = cfg["stream_key"].strip().lstrip("/")
    raw_dirs, slot_label = select_active_slot_raw_dirs(cfg, now_vn=now_vn)
    raw_dirs = raw_dirs.strip()

    if not rtmp_server or not stream_key:
        return "❌ Error: Please enter both the RTMP Server URL and Stream Key!"
    if not os.path.exists(BG_IMAGE):
        return "❌ Error: 'anh.jpg' was not found next to this Python script!"
    if not raw_dirs:
        return "❌ Error: You have not entered a music folder path!"
    if is_stream_running():
        return "⚠️ The stream is already running! Click Stop first if you want to restart it."

    # 1. Generate a lightweight background video from anh.jpg (720p, 15fps optimized for older Android devices)
    if not os.path.exists(BG_VIDEO) or os.path.getmtime(BG_IMAGE) > os.path.getmtime(BG_VIDEO):
        print("[DEBUG] Generating background video bg_loop.mp4 from anh.jpg...")
        cmd_bg = [
            "ffmpeg", "-y", "-loop", "1", "-i", BG_IMAGE,
            "-c:v", "libx264", "-preset", "ultrafast", "-t", "10", "-pix_fmt", "yuv420p",
            "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
            "-r", "15", "-g", "30", BG_VIDEO
        ]
        try:
            subprocess.run(cmd_bg, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            return "❌ Error: FFmpeg is not installed in Termux! Run: pkg install ffmpeg -y"

    # 2. Scan audio files across multiple folders (same logic as original)
    music_files, missing_dirs = scan_local_music(raw_dirs)
    if not music_files:
        return f"❌ No audio files found from {slot_label}! (Invalid/missing folders: {', '.join(missing_dirs) if missing_dirs else 'Empty'})"

    random.shuffle(music_files)
    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        for m_path in music_files:
            clean_path = m_path.replace("'", "'\\''")
            f.write(f"file '{clean_path}'\n")

    # 3. Create auto-reconnecting Bash (.sh) script
    full_rtmp = f"{rtmp_server}/{stream_key}"
    sh_content = f"""#!/data/data/com.termux/files/usr/bin/bash
while true; do
  echo "[$(TZ='Asia/Ho_Chi_Minh' date '+%Y-%m-%d %H:%M:%S')] Starting stream ({slot_label}) to YouTube..." >> "{LOG_FILE}"
  ffmpeg -re -stream_loop -1 -i "{BG_VIDEO}" \\
  -f concat -safe 0 -stream_loop -1 -i "{PLAYLIST_FILE}" \\
  -c:v copy -c:a aac -b:a 128k -ar 44100 -f flv "{full_rtmp}" >> "{LOG_FILE}" 2>&1
  echo "[$(TZ='Asia/Ho_Chi_Minh' date '+%Y-%m-%d %H:%M:%S')] Connection lost, retrying automatically in 5 seconds..." >> "{LOG_FILE}"
  sleep 5
done
"""
    with open(SH_FILE, "w", encoding="utf-8") as f:
        f.write(sh_content)
    os.chmod(SH_FILE, 0o755)

    proc = subprocess.Popen(
        ["bash", SH_FILE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True
    )
    with open(PID_FILE, "w") as f:
        f.write(str(proc.pid))

    warn_text = f" (⚠️ Skipped non-existent folders: {', '.join(missing_dirs)})" if missing_dirs else ""
    prefix = f"{reason_prefix} " if reason_prefix else ""
    return f"✅ {prefix}Started live streaming using {slot_label} ({len(music_files)} tracks)!{warn_text}"

def stop_stream():
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r") as f:
                pid = int(f.read().strip())
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception as e:
            print(f"[DEBUG] Failed to stop process: {e}")

        subprocess.run(["pkill", "-f", "ffmpeg"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)
        return "🛑 Live stream stopped!"
    return "ℹ️ Stream is currently off."

def get_logs(lines=18):
    if not os.path.exists(LOG_FILE):
        return "No activity logs yet."
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
            return "".join(f.readlines()[-lines:])
    except Exception:
        return "Unable to read log file."

# =========================================================================
# PART 3: WEB CONTROL INTERFACE
# =========================================================================
class StreamHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def render_page(self, message=""):
        cfg = load_config()
        running = is_stream_running()
        vn_now = get_vn_now()
        vn_time_str = vn_now.strftime("%H:%M:%S")
        vn_date_str = vn_now.strftime("%d/%m/%Y")
        _, active_slot_label = select_active_slot_raw_dirs(cfg, vn_now)

        logs = html.escape(get_logs(18))
        msg_html = f'<div class="msg">{html.escape(message)}</div>' if message else ""

        status_class = "online" if running else "offline"
        status_text  = "🟢 LIVE STREAMING" if running else "⚪ OFFLINE"
        btn_html     = (
            '<button type="submit" name="action" value="stop" class="btn btn-stop">⏹ STOP STREAM</button>'
            if running else
            '<button type="submit" name="action" value="start" class="btn btn-start">▶ START STREAM</button>'
        )

        slots = normalize_slots(cfg.get("music_slots"), cfg.get("music_dir", ""))
        slot_rows_html = ""
        for idx, s in enumerate(slots):
            slot_num = idx + 1
            d_val = html.escape(s["dir"])
            t_val = html.escape(s["time"])
            slot_rows_html += f"""
            <div class="slot-row">
                <div class="slot-badge">#{slot_num}</div>
                <div class="slot-time-wrap">
                    <span class="slot-mini-label">VN Time</span>
                    <input type="time" name="slot_time_{slot_num}" value="{t_val}" class="slot-time">
                </div>
                <div class="slot-dir-wrap">
                    <span class="slot-mini-label">Music Folders</span>
                    <input type="text" name="slot_dir_{slot_num}" value="{d_val}" placeholder='e.g., /sdcard/Music ~/music "/sdcard/My Music"'>
                </div>
            </div>
            """

        auto_checked = "checked" if cfg.get("auto_schedule", True) else ""

        page = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>YouTube Live Termux Station</title>
    <style>
        body {{ font-family: sans-serif; background: #121212; color: #e0e0e0; padding: 15px; max-width: 720px; margin: auto; }}
        .card {{ background: #1e1e1e; padding: 20px; border-radius: 10px; box-shadow: 0 4px 10px rgba(0,0,0,0.5); margin-bottom: 15px; }}
        .header-row {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }}
        h2 {{ margin: 0; color: #ff4444; }}
        .vn-clock-box {{ background: #252525; border: 1px solid #3a3a3a; border-radius: 8px; padding: 8px 12px; text-align: right; min-width: 170px; }}
        .vn-clock-title {{ font-size: 11px; color: #aaa; text-transform: uppercase; letter-spacing: 0.4px; }}
        .vn-clock-time {{ font-size: 20px; font-weight: bold; color: #74c69d; font-variant-numeric: tabular-nums; margin-top: 2px; }}
        .vn-clock-date {{ font-size: 12px; color: #bbb; }}
        .vn-active-slot {{ font-size: 11px; color: #ffd166; margin-top: 2px; }}
        label {{ display: block; margin: 12px 0 5px; font-weight: bold; font-size: 14px; }}
        input[type="text"], input[type="password"], input[type="time"] {{ width: 100%; padding: 10px; border-radius: 6px; border: 1px solid #333; background: #2c2c2c; color: #fff; box-sizing: border-box; }}
        .hint {{ font-size: 12px; color: #999; margin-top: 6px; line-height: 1.45; }}
        .slots-box {{ background: #181818; border: 1px solid #2e2e2e; border-radius: 8px; padding: 10px; margin-top: 6px; }}
        .slot-row {{ display: flex; align-items: center; gap: 8px; margin-bottom: 10px; flex-wrap: wrap; }}
        .slot-row:last-child {{ margin-bottom: 0; }}
        .slot-badge {{ background: #333; color: #fff; font-weight: bold; font-size: 12px; padding: 8px 10px; border-radius: 6px; align-self: flex-end; }}
        .slot-time-wrap {{ width: 120px; }}
        .slot-dir-wrap {{ flex: 1; min-width: 210px; }}
        .slot-mini-label {{ display: block; font-size: 11px; color: #aaa; margin-bottom: 3px; }}
        .auto-row {{ display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 13px; color: #ddd; }}
        .auto-row input[type="checkbox"] {{ width: 16px; height: 16px; accent-color: #cc0000; }}
        .btn-group {{ display: flex; gap: 10px; margin-top: 15px; flex-wrap: wrap; }}
        .btn {{ display: inline-block; padding: 12px; border: none; border-radius: 6px; font-size: 15px; font-weight: bold; cursor: pointer; }}
        .btn-main {{ flex: 1; min-width: 200px; }}
        .btn-save {{ background: #2b4c7e; color: #fff; padding: 12px 16px; }}
        .btn-start {{ background: #cc0000; color: white; }}
        .btn-stop {{ background: #444; color: white; }}
        .status {{ padding: 10px; border-radius: 6px; margin: 12px 0 15px; font-weight: bold; text-align: center; }}
        .online {{ background: #1b4332; color: #74c69d; }}
        .offline {{ background: #3d1c1c; color: #ff8fa3; }}
        .msg {{ background: #2b2d42; color: #a8dadc; padding: 10px; border-radius: 6px; margin-bottom: 15px; }}
        pre {{ background: #000; color: #0f0; padding: 10px; border-radius: 6px; overflow-x: auto; font-size: 12px; max-height: 240px; white-space: pre-wrap; }}
    </style>
</head>
<body>
<div class="card">
    <div class="header-row">
        <h2>📱 YouTube Live Station (Termux)</h2>
        <div class="vn-clock-box">
            <div class="vn-clock-title">🇻🇳 Vietnam Time (UTC+7)</div>
            <div id="vn-clock" class="vn-clock-time">{vn_time_str}</div>
            <div id="vn-date" class="vn-clock-date">{vn_date_str}</div>
            <div class="vn-active-slot">Active: {html.escape(active_slot_label)}</div>
        </div>
    </div>

    <div class="status {status_class}">Status: {status_text}</div>
    {msg_html}
    <form method="POST">
        <label>1. Stream Note / Title:</label>
        <input type="text" name="title" value="{html.escape(cfg['title'])}" placeholder="e.g., 24/7 Lofi Chill Music...">

        <label>2. Stream Server URL:</label>
        <input type="text" name="rtmp_url" value="{html.escape(cfg['rtmp_url'])}" placeholder="rtmp://a.rtmp.youtube.com/live2" required>

        <label>3. Stream Key:</label>
        <input type="password" name="stream_key" value="{html.escape(cfg['stream_key'])}" placeholder="Paste Stream Key from YouTube Studio" required>

        <label>4. Schedule &amp; 5 Music Folder Paths (VN Time):</label>
        <div class="slots-box">
            {slot_rows_html}
            <label class="auto-row">
                <input type="checkbox" name="auto_schedule" value="1" {auto_checked}>
                <span>Automatically switch music folder at scheduled VN time</span>
            </label>
        </div>
        <div class="hint">
            Enter multiple folders separated by spaces in each slot. If a folder name contains spaces, wrap it in double quotes <b>"..."</b>.<br>
            Example: <code>/sdcard/Music ~/music "/sdcard/My Music"</code>
        </div>

        <div class="btn-group">
            <button type="submit" name="action" value="save" class="btn btn-save">💾 Save Settings</button>
            {btn_html.replace('class="btn ', 'class="btn btn-main ')}
        </div>
    </form>
</div>
<div class="card">
    <strong>📜 FFmpeg Log:</strong>
    <pre>{logs}</pre>
</div>

<script>
(function() {{
    const clockEl = document.getElementById("vn-clock");
    const dateEl = document.getElementById("vn-date");
    function updateVnClock() {{
        const now = new Date();
        const timeStr = new Intl.DateTimeFormat("en-GB", {{
            timeZone: "Asia/Ho_Chi_Minh",
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false
        }}).format(now);
        const dateStr = new Intl.DateTimeFormat("en-GB", {{
            timeZone: "Asia/Ho_Chi_Minh",
            day: "2-digit",
            month: "2-digit",
            year: "numeric"
        }}).format(now);
        if (clockEl) clockEl.textContent = timeStr;
        if (dateEl) dateEl.textContent = dateStr;
    }}
    updateVnClock();
    setInterval(updateVnClock, 1000);
}})();
</script>
</body>
</html>"""
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(page.encode("utf-8"))

    def extract_form_config(self, params):
        current = load_config()
        slots = []
        for idx in range(1, 6):
            d_val = params.get(f"slot_dir_{idx}", [""])[0].strip()
            t_val = params.get(f"slot_time_{idx}", [DEFAULT_SLOTS[idx - 1]["time"]])[0].strip()
            slots.append({"dir": d_val, "time": t_val})

        raw_dirs, _ = select_active_slot_raw_dirs({"music_slots": slots, "music_dir": current.get("music_dir", "")})
        return {
            "title": params.get("title", [""])[0],
            "rtmp_url": params.get("rtmp_url", [""])[0],
            "stream_key": params.get("stream_key", [""])[0],
            "music_dir": raw_dirs.strip(),
            "music_slots": slots,
            "auto_schedule": "auto_schedule" in params,
        }

    def do_GET(self):
        self.render_page()

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        post_data = self.rfile.read(content_length).decode("utf-8")
        params = urllib.parse.parse_qs(post_data)

        action = params.get("action", [""])[0]
        if action == "save":
            cfg = self.extract_form_config(params)
            save_config(cfg)
            self.render_page("💾 Saved configuration and schedule (VN time)!")
        elif action == "start":
            cfg = self.extract_form_config(params)
            save_config(cfg)
            msg = start_stream(cfg)
            self.render_page(msg)
        elif action == "stop":
            msg = stop_stream()
            self.render_page(msg)
        else:
            self.render_page()

def restart_stream_for_schedule(cfg, now_vn, slot_label):
    if is_stream_running():
        stop_stream()
        time.sleep(1)
    msg = start_stream(cfg, now_vn=now_vn, reason_prefix=f"[VN Schedule {now_vn.strftime('%H:%M')}]")
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{now_vn.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass
    print(f"[SCHEDULE] {msg}")

def schedule_watcher_loop():
    last_triggered_key = None
    while True:
        try:
            time.sleep(15)
            cfg = load_config()
            if not cfg.get("auto_schedule", True):
                continue
            now_vn = get_vn_now()
            hhmm = now_vn.strftime("%H:%M")
            slots = normalize_slots(cfg.get("music_slots"), cfg.get("music_dir", ""))

            matched_slot = None
            for idx, s in enumerate(slots):
                if (s.get("dir") or "").strip() and s.get("time") == hhmm:
                    matched_slot = (idx, s)

            if matched_slot is not None:
                idx, s = matched_slot
                trigger_key = f"{now_vn.strftime('%Y-%m-%d')}#{idx}#{hhmm}"
                if trigger_key != last_triggered_key:
                    last_triggered_key = trigger_key
                    if is_stream_running():
                        restart_stream_for_schedule(cfg, now_vn, f"Slot #{idx + 1} ({hhmm} VN)")
        except Exception as e:
            print(f"[DEBUG] Schedule watcher error: {e}")

if __name__ == "__main__":
    import threading
    watcher = threading.Thread(target=schedule_watcher_loop, daemon=True)
    watcher.start()

    print(f"🚀 Control Web UI running at: http://127.0.0.1:{PORT}")
    server = HTTPServer(("0.0.0.0", PORT), StreamHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[DEBUG] Web Server stopped.")
