# 📡 Social Media & Polymarket Monitor Bot

A Telegram bot that monitors **Elon Musk's X posts**, **White House X posts**, and **MrBeast's YouTube channel**, then correlates the data with live **Polymarket prediction markets** — giving you trend analytics, moving averages, and notifications the moment new content drops.

---

## 🤖 What It Does

| Feature | Detail |
|---|---|
| **Tweet monitoring** | Polls @elonmusk and @WhiteHouse every 15 min; sends instant alert on new post |
| **Tweet analytics** | Daily counts, 7-day avg, linear trend line, +7 d / +30 d projection |
| **YouTube monitoring** | Checks MrBeast every 10 min for new uploads and live view counts |
| **Video milestones** | Notifies at 1 M, 2 M, 3 M, 4 M, 5 M, 10 M, 20 M… 200 M views per video |
| **Channel milestones** | Notifies every 500 M cumulative channel views |
| **MrBeast analytics** | Moving average (last 10 videos), linear regression, next-video projections |
| **Polymarket** | Finds live markets for Elon / White House / MrBeast; shows top 2-3 positions on track |
| **Correlation** | Each analytics command tells you which Polymarket outcome your data best supports |

---

## 💬 Bot Commands

| Command | Description |
|---|---|
| `/start` | Subscribe to live notifications |
| `/elon` | Elon Musk tweet analytics + Polymarket positions |
| `/whitehouse` | White House tweet analytics + Polymarket positions |
| `/mrbeast` | MrBeast YouTube analytics + moving avg + Polymarket |
| `/markets` | Browse all tracked Polymarket markets |
| `/status` | API health & data coverage |
| `/help` | Command list |

---

## 🔑 API Keys You Need

### 1. Twitter / X Bearer Token (Free)
1. Go to [developer.twitter.com](https://developer.twitter.com) and sign in with your X account.
2. Click **+ Create Project**, give it any name (e.g. "Monitor Bot"), pick **Exploring the API** as the use case.
3. Create an **App** inside the project.
4. Go to **Keys and Tokens** tab → copy the **Bearer Token**.
5. Paste it into your `.env` as `TWITTER_BEARER_TOKEN`.

> ⚠️ The Free tier allows reading public tweets. If you hit limits, the bot backs off and retries automatically.

---

### 2. YouTube Data API v3 Key (Free)
1. Go to [console.cloud.google.com](https://console.cloud.google.com).
2. Create a **New Project** (top-left dropdown → New Project).
3. In the sidebar go to **APIs & Services → Library**.
4. Search for **YouTube Data API v3** → click it → **Enable**.
5. Go to **APIs & Services → Credentials → + Create Credentials → API Key**.
6. Copy the key and paste it into `.env` as `YOUTUBE_API_KEY`.

> The free quota is 10,000 units/day. The bot uses ~50 units per poll — well within limits.

---

## 📁 File Structure

```
social_monitor_bot/
├── bot.py                      # Main bot (all logic)
├── requirements.txt            # Python dependencies
├── .env.example                # Template – copy to .env and fill keys
├── .env                        # Your real keys (never commit this!)
├── monitor_state.json          # Auto-created – persists data between restarts
├── social-monitor-bot.service  # systemd service file (for VPS auto-start)
└── README.md                   # This file
```

---

## 🖥️ VPS Deployment (PuTTY → GitHub → systemd)

Follow these steps exactly to get the bot running 24/7 on your server. The bot will stay alive even after you close PuTTY.

---

### STEP 1 — Connect to your VPS with PuTTY

1. Open **PuTTY**.
2. In **Host Name** enter your server's IP address (e.g. `123.45.67.89`).
3. Port: `22`, Connection type: `SSH` → click **Open**.
4. Log in with your username (usually `ubuntu` or `root`) and password.

---

### STEP 2 — Update the server and install dependencies

Run these commands one at a time, pressing Enter after each:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3 python3-pip python3-venv git
```

---

### STEP 3 — Clone the repository from GitHub

> If you haven't pushed to GitHub yet, do that first (see below). Otherwise skip to the clone command.

```bash
cd /opt
sudo git clone https://github.com/YOUR_USERNAME/social_monitor_bot.git
sudo chown -R $USER:$USER /opt/social_monitor_bot
cd /opt/social_monitor_bot
```

Replace `YOUR_USERNAME` with your actual GitHub username.

---

### STEP 4 — Create and activate a Python virtual environment

```bash
python3 -m venv venv
source venv/bin/activate
```

Your prompt will change to show `(venv)` — this is normal.

---

### STEP 5 — Install Python dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

This takes 1–2 minutes.

---

### STEP 6 — Set up your API keys

```bash
cp .env.example .env
nano .env
```

In the nano editor:
- Replace `YOUR_TWITTER_BEARER_TOKEN_HERE` with your Twitter Bearer Token
- Replace `YOUR_YOUTUBE_API_KEY_HERE` with your YouTube API key
- Press **Ctrl + X**, then **Y**, then **Enter** to save.

---

### STEP 7 — Test the bot manually (optional but recommended)

```bash
source venv/bin/activate
python bot.py
```

Open Telegram, send `/start` to your bot. If it replies, it's working. Press **Ctrl + C** to stop.

---

### STEP 8 — Install the systemd service (runs bot after PuTTY closes)

```bash
# Copy the service file to systemd
sudo cp /opt/social_monitor_bot/social-monitor-bot.service /etc/systemd/system/

# If your Linux user is NOT 'ubuntu', update the service file:
sudo nano /etc/systemd/system/social-monitor-bot.service
# Change "User=ubuntu" to your actual username, then save.

# Reload systemd and enable the service
sudo systemctl daemon-reload
sudo systemctl enable social-monitor-bot
sudo systemctl start social-monitor-bot
```

---

### STEP 9 — Verify it's running

```bash
sudo systemctl status social-monitor-bot
```

You should see `Active: active (running)` in green. You can now **close PuTTY** — the bot keeps running.

---

### STEP 10 — View live logs any time

```bash
sudo journalctl -u social-monitor-bot -f
```

Press **Ctrl + C** to stop watching logs.

---

## 🔄 Updating the Bot After Changes

```bash
cd /opt/social_monitor_bot
sudo git pull
sudo systemctl restart social-monitor-bot
sudo systemctl status social-monitor-bot
```

---

## 🛑 Stop / Restart Commands

```bash
sudo systemctl stop social-monitor-bot       # Stop
sudo systemctl start social-monitor-bot      # Start
sudo systemctl restart social-monitor-bot    # Restart
sudo systemctl disable social-monitor-bot    # Don't auto-start on reboot
```

---

## 📤 Pushing to GitHub (First Time)

If you haven't put this on GitHub yet:

1. Create a new **private** repository at [github.com/new](https://github.com/new).
2. On your local machine (not the VPS), open a terminal in the `social_monitor_bot` folder and run:

```bash
git init
git add .
git commit -m "Initial commit"
git remote add origin https://github.com/YOUR_USERNAME/social_monitor_bot.git
git push -u origin main
```

> ⚠️ Make sure `.env` is in your `.gitignore` (already included) so your API keys are never uploaded.

---

## ⚠️ Troubleshooting

| Problem | Fix |
|---|---|
| Bot doesn't respond | Check `/status` command; ensure keys are in `.env` |
| No tweet alerts | Twitter Bearer Token missing or invalid |
| No YouTube alerts | YouTube API Key missing or quota exceeded |
| Service won't start | Run `sudo journalctl -u social-monitor-bot -n 50` to see errors |
| Polymarket shows 0 markets | Normal if no active markets match — refreshes every 15 min |

---

## 📜 License

MIT — free to use and modify.
