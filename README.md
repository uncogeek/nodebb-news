# 📡 Telegram → NodeBB Grabber

A Python tool that monitors Telegram channels and automatically forwards new messages (and optionally images) to a NodeBB forum topic — in real time.

---

## How It Works

```
┌─────────────────────────┐        MTProto         ┌──────────────┐
│  grabber_nodebb.py      │ ──────────────────────▸ │   Telegram   │
│  (runs on your machine) │ ◂────────────────────── │   Channels   │
└─────────────────────────┘                         └──────────────┘
            │
            │  HTTP + Bearer token
            ▼
    ┌───────────────┐
    │    NodeBB     │
    │  (your forum) │
    └───────────────┘
```

The grabber logs into Telegram using your personal account credentials (via the official MTProto API — the same protocol used by the Telegram app). It polls the channels you specify, detects new messages, and posts them to a NodeBB topic via the Write API.

A SOCKS5 proxy (v2rayN, Clash, etc.) can be configured for the Telegram connection, the NodeBB connection, or both independently.

---

## Features

- 📨 **Text messages** — posted immediately with channel name, timestamp (Tehran time), and a link to the original message
- 🖼️ **Images with captions** — optional; downloads and embeds them as base64 in the post (configurable size limit)
- 🔁 **Auto-join** — automatically joins public channels before reading if the account is not already a member
- 🔌 **Proxy support** — independent SOCKS5 proxy configuration for Telegram and NodeBB connections
- 📊 **Bandwidth logging** — tracks data usage in `bandwidth.log`
- 📝 **Full logging** — all activity saved to `grabber.log`
- 🔒 **Single-instance lock** — prevents accidentally running two copies at once

---

## Requirements

- Python 3.8 or higher
- A Telegram account with API credentials (from [my.telegram.org](https://my.telegram.org))
- A running NodeBB instance with API access enabled
- A SOCKS5 proxy if you are in a region with restricted internet access (e.g. Iran)

---

## Installation & Setup

### Step 1 — Get Telegram API credentials

1. Go to [https://my.telegram.org](https://my.telegram.org) and sign in with your phone number.
2. Click **API Development Tools**.
3. Enter any name for the app (e.g. `grabber`) and submit the form.
4. Copy your **App api_id** (a number) and **App api_hash** (a string). You will need them in Step 3.

### Step 2 — Get NodeBB API key

1. Log in to your NodeBB admin panel.
2. Go to **Settings → API Access** from the left menu.
3. Create a new token (or use an existing one) and copy it.
4. Note the **topic ID** for the topic you want posts to appear in — it is the last number in the topic's URL.

### Step 3 — Configure `config.ini`

Open `config.ini` in a text editor and fill in the required values:

| Field | Description |
|-------|-------------|
| `api_id` | The number from my.telegram.org |
| `api_hash` | The string from my.telegram.org |
| `phone` | Your phone number with country code, e.g. `+989123456789` |
| `url` | Full NodeBB address, e.g. `http://yourdomain.com` |
| `api_key` | The token you copied from NodeBB |
| `topic_id` | The NodeBB topic number |

If you use a proxy (v2rayN, Clash, etc.), also fill in the `[proxy]` section:

```ini
[proxy]
enabled = true
host    = 127.0.0.1
port    = 10808
```

### Step 4 — List your channels

Open (or create) `channels.txt` and add the Telegram channel usernames you want to monitor, one per line, without the `@`:

```
akkhbarfori
iranintltv
vahidheadline
```

### Step 5 — Install dependencies and log in (run once)

```bash
python install.py
```

This script:
- Installs all required Python packages (tries Iran-accessible PyPI mirrors first, then optionally via SOCKS5 proxy)
- Authenticates your Telegram account and saves the session to `session.session`

> **Security note:** Never share `session.session` with anyone. It grants full access to your Telegram account.

### Step 6 — Run the grabber

```bash
python grabber_nodebb.py
```

The grabber will:
1. **Seed phase** — fetch the latest message from each channel (within the configured time window) and post it
2. **Live phase** — poll every `poll_interval` seconds for new messages and forward them automatically

Press **Ctrl+C** to stop.

---

## Configuration Reference

### `[telegram]`

| Key | Description |
|-----|-------------|
| `api_id` | Telegram app ID from my.telegram.org |
| `api_hash` | Telegram app hash from my.telegram.org |
| `phone` | Your phone number with country code |

### `[proxy]`

| Key | Default | Description |
|-----|---------|-------------|
| `enabled` | `false` | Enable SOCKS5 proxy for Telegram connection |
| `host` | `127.0.0.1` | Proxy host |
| `port` | `10808` | Proxy port |
| `auth` | `false` | Enable username/password authentication |
| `user` | _(empty)_ | Proxy username |
| `pass` | _(empty)_ | Proxy password |

### `[nodebb]`

| Key | Description |
|-----|-------------|
| `url` | Full NodeBB URL without trailing slash |
| `api_key` | Bearer token from NodeBB API Access settings |
| `topic_id` | Topic ID to post messages into |
| `poster_uid` | NodeBB user ID to post as (1 = first admin) |
| `via_proxy` | `true` to route NodeBB HTTP requests through the SOCKS5 proxy |

### `[settings]`

| Key | Default | Description |
|-----|---------|-------------|
| `grab_mode` | `text` | `text` for text only; `text+image` to also forward images with captions |
| `poll_interval` | `20` | Seconds between each poll cycle |
| `hours_window` | `1` | On first run, only fetch messages from the last N hours |
| `max_image_kb` | `1024` | Maximum image size to download (KB) |
| `auto_join` | `true` | Automatically join public channels if not already a member |

---

## File Reference

| File | Purpose |
|------|---------|
| `grabber_nodebb.py` | Main grabber script |
| `install.py` | Installer and Telegram login helper |
| `config.ini` | All configuration |
| `channels.txt` | List of Telegram channel usernames to monitor |
| `session.session` | Saved Telegram login session (created by `install.py`) |
| `grabber.log` | Full activity log |
| `bandwidth.log` | Data usage statistics |
| `channels_cache.ini` | Cached channel display names |
| `grabber.pid` | Process lock file (auto-created and removed) |

---

## Tips

- To add or remove channels, edit `channels.txt` and restart the grabber.
- `auto_join = true` is useful for monitoring channels the account has not explicitly joined yet.
- The `via_proxy` option under `[nodebb]` is useful when your NodeBB server is behind a firewall, but your Telegram proxy is local — you can route each independently.
- All logs are UTF-8 encoded and safe for Persian/Arabic content.

---

## License

MIT
