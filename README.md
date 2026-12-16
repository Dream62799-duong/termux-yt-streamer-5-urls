YouTube Live Station (Termux 5-Slot Scheduled Streamer)

A lightweight, web-controlled 24/7 live streaming utility built in Python and powered by FFmpeg for Android Termux. Designed around a 5-slot source & schedule system, it allows you to define up to 5 separate music source paths (each supporting single or multiple folders) and automatically switch playlists throughout the day based on Vietnam Time (UTC+7).

Features

• 5-Slot Source & Schedule Manager: Configure up to 5 distinct source slots (#1 to #5), each paired with its own trigger time (HH:MM in Vietnam Time, UTC+7). The tool automatically selects the active slot matching the current time of day and transitions seamlessly between playlists.
• Multi-Folder Input per Slot: Each of the 5 slots accepts multiple space-separated folder paths (with double-quote "..." support for paths containing spaces), recursively scanning, deduplicating, and shuffling tracks across all valid directories.
• Web Control Dashboard: Manage your RTMP credentials, 5 source slots, live Vietnam clock, auto-schedule toggle, and real-time FFmpeg logs from any browser on port 8088 using Python's built-in http.server.
• Low-CPU Static Background Loop: Converts anh.jpg into a cached 720p@15fps H.264 loop (bg_loop.mp4) optimized for older Android devices and uses -c:v copy during broadcasts to minimize CPU and battery drain.
• Auto-Reconnect Watchdog: Generates a persistent Termux Bash wrapper (run_ffmpeg.sh) that monitors the RTMP stream and automatically reconnects after 5 seconds if the network drops.

Supported Media & Configuration


Component	Details
Audio Formats
	.mp3, .m4a, .opus, .ogg, .webm, .wav, .flac
Source Slots
	5 independent time-based slots (default: 00:00, 06:00, 12:00, 18:00, 22:00 VN Time)
Background Image
	anh.jpg (must be placed in the same directory as the script)


Prerequisites

• Android Termux (or Linux environment with Bash and pkill).
• Python 3.x (uses standard library modules only — no external pip packages required).
• FFmpeg installed and available in your system PATH.
	• Install on Termux: pkg install ffmpeg -y
	• Verify installation: Run ffmpeg -version in your terminal.
• A background image named anh.jpg placed next to tool_VN9xVX.py.

Usage

1. Prepare your files:
Place anh.jpg in the same folder as tool_VN9xVX.py and ensure Termux has storage permission (termux-setup-storage) if streaming from /sdcard.
2. Launch the control server:bash
python tool_VN9xVX.py

3. Open the Web UI:
Open http://127.0.0.1:8088 in your mobile browser (or http://<device-ip>:8088 from another device on the same network).
4. Configure the 5 Source Slots & Start:
	• Enter your Stream Server URL (defaults to rtmp://youtube.com) and Stream Key.
	• Fill in up to 5 source slots with your desired Vietnam Time (HH:MM) and music folder paths (e.g., /sdcard/Music ~/music "/sdcard/My Music").
	• Check Automatically switch music folder at scheduled VN time if you want the stream to switch playlists automatically at each scheduled slot.
	• Click ▶ START STREAM to begin broadcasting.