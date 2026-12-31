# Baxx Mobile Companion App (Transport-Agnostic)

> **Status: Under Development (Experimental).** Features and UI are actively changing; for daily use, prefer the main Web UI (`python baxx.py --ui`).

A thin, private mobile voice & chat companion for Baxx. It runs zero heavy AI on the phone — your phone captures voice, sends it to your Baxx laptop, and plays back smooth local **Piper neural voices** (`Alan`, `Lessac`, `Ryan`).

## Zero Vendor Lock-In (Works With Any Network)
Just enter one `Server URL` in **Server ⚙**:

| Setup | Example Server URL | Lock-in |
|---|---|---|
| **Home Wi-Fi (LAN)** | `http://192.168.1.50:8765` | None (zero internet) |
| **Plain WireGuard** | `http://10.8.0.2:8765` | None (100% open-source) |
| **Headscale** | `http://100.64.0.2:8765` | None (self-hosted open-source) |
| **NetBird** | `http://100.64.x.x:8765` | None (open-source) |
| **Tailscale** | `http://<laptop>.ts.net:8765` | Easy today; swap anytime by changing 1 URL |

Start Baxx on your laptop with remote access enabled:
```bash
BAXX_UI_BIND=0.0.0.0 BAXX_UI_REMOTE=1 BAXX_UI_REMOTE_TOKEN=your-passcode .venv-trial/bin/python baxx.py
```

## Build the Android `.apk`
### Option A — Cloud Build (No Android Studio needed)
1. Push this repo to GitHub.
2. Open **Actions → Build Android Companion APK → Run workflow**.
3. Download the `baxx-companion-debug-apk` artifact and install it on your phone.

### Option B — Local Build (Requires Node 20 + Android SDK)
```bash
cd mobile
npm install
npx cap add android
npx cap sync android
npx cap open android
```
