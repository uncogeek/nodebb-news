"""
Telegram → NodeBB Grabber  v7.6
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Settings: config.ini
Channels: channels.txt  (one username per line)
Run  install.py  first to install dependencies and log in.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""

import asyncio
import sys
import json
import logging
import re
import io
import base64
import os
import configparser
from datetime import datetime, timezone, timedelta
from pathlib import Path

import aiohttp
try:
    from aiohttp_socks import ProxyConnector
    _SOCKS_AVAILABLE = True
except ImportError:
    _SOCKS_AVAILABLE = False
try:
    import jdatetime
    _JDATE_AVAILABLE = True
except ImportError:
    _JDATE_AVAILABLE = False
try:
    import colorama
    from colorama import Fore, Style
    colorama.init(autoreset=False)
    _COLOR = True
except ImportError:
    _COLOR = False

import pytz
from telethon import TelegramClient
from telethon.network.connection import ConnectionTcpFull
from telethon.tl.types import MessageMediaPhoto, Channel, Chat
from telethon.tl.functions.channels import JoinChannelRequest, GetParticipantRequest
from telethon.errors import UserAlreadyParticipantError, ChannelPrivateError, InviteHashExpiredError


# ═══════════════════════════════════════════════════════════════
#  Load configuration from config.ini
# ═══════════════════════════════════════════════════════════════

CONFIG_FILE = 'config.ini'

def _load_config():
    if not os.path.exists(CONFIG_FILE):
        print(f'ERROR: {CONFIG_FILE} not found.  Run install.py first.')
        sys.exit(1)
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_FILE, encoding='utf-8')
    return cfg

_cfg = _load_config()

# Telegram
API_ID   = _cfg.get('telegram', 'api_id',   fallback='').strip()
API_HASH = _cfg.get('telegram', 'api_hash', fallback='').strip()
PHONE    = _cfg.get('telegram', 'phone',    fallback='').strip()

# Proxy
PROXY_ENABLED = _cfg.getboolean('proxy', 'enabled', fallback=False)
PROXY_HOST    = _cfg.get('proxy', 'host',   fallback='127.0.0.1')
PROXY_PORT    = _cfg.getint('proxy', 'port', fallback=10818)
PROXY_AUTH    = _cfg.getboolean('proxy', 'auth', fallback=False)
PROXY_USER    = _cfg.get('proxy', 'user',   fallback='')
PROXY_PASS    = _cfg.get('proxy', 'pass',   fallback='')

# NodeBB
NODEBB_URL       = _cfg.get('nodebb', 'url',        fallback='').rstrip('/')
NODEBB_API_KEY   = _cfg.get('nodebb', 'api_key',    fallback='')
NODEBB_TOPIC_ID  = _cfg.getint('nodebb', 'topic_id',  fallback=1)
POSTER_UID       = _cfg.getint('nodebb', 'poster_uid', fallback=1)
NODEBB_VIA_PROXY = _cfg.getboolean('nodebb', 'via_proxy', fallback=False)

# Settings
GRAB_MODE       = _cfg.get('settings', 'grab_mode',     fallback='text')
POLL_INTERVAL   = _cfg.getint('settings', 'poll_interval', fallback=20)
HOURS_WINDOW    = _cfg.getint('settings', 'hours_window',  fallback=1)
MAX_IMAGE_BYTES = _cfg.getint('settings', 'max_image_kb',  fallback=1024) * 1024
AUTO_JOIN       = _cfg.getboolean('settings', 'auto_join', fallback=True)

# Fixed internal settings
LOG_FILE           = 'grabber.log'
BW_LOG_FILE        = 'bandwidth.log'
LOCK_FILE          = 'grabber.pid'
IMAGE_DIR          = 'images'
CHANNELS_FILE      = 'channels.txt'
CHANNELS_CACHE     = 'channels_cache.ini'
NODEBB_RETRIES     = 3
NODEBB_RETRY_DELAY = 5

assert GRAB_MODE in ('text', 'text+image'), \
    "grab_mode in config.ini must be 'text' or 'text+image'"

TEHRAN_TZ = pytz.timezone('Asia/Tehran')
Path(IMAGE_DIR).mkdir(exist_ok=True)


# ═══════════════════════════════════════════════════════════════
#  Colored logging
# ═══════════════════════════════════════════════════════════════

_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')

class _PlainFormatter(logging.Formatter):
    """Strip ANSI codes for the log file so it stays clean."""
    def format(self, record):
        return _ANSI_RE.sub('', super().format(record))

class _ColorFormatter(logging.Formatter):
    """Color-coded levels for the console."""
    _COLORS = {}
    if _COLOR:
        _COLORS = {
            'DEBUG':    Fore.CYAN   + Style.DIM,
            'INFO':     Fore.WHITE,
            'WARNING':  Fore.YELLOW + Style.BRIGHT,
            'ERROR':    Fore.RED    + Style.BRIGHT,
            'CRITICAL': Fore.RED    + Style.BRIGHT,
        }

    def format(self, record):
        msg = super().format(record)
        color = self._COLORS.get(record.levelname, '')
        if color:
            return color + msg + Style.RESET_ALL
        return msg

def setup_logging():
    fmt     = '%(asctime)s  %(levelname)-7s  %(message)s'
    datefmt = '%Y-%m-%d %H:%M:%S'

    fh = logging.FileHandler(LOG_FILE, encoding='utf-8')
    fh.setFormatter(_PlainFormatter(fmt, datefmt=datefmt))

    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(_ColorFormatter(fmt, datefmt=datefmt))

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(fh)
    root.addHandler(ch)

    logging.getLogger('telethon').setLevel(logging.WARNING)
    logging.getLogger('aiohttp').setLevel(logging.WARNING)

log = logging.getLogger('grabber')


# Runtime channel names (populated at startup from Telegram)
_CHANNEL_NAMES: dict = {}

# ── Color helpers (safe when colorama not installed) ───────────
def _c(fore, text):
    if not _COLOR:
        return text
    return fore + text + Style.RESET_ALL

def _result_tag(result):
    if result == 'ok':
        return _c(Fore.GREEN + Style.BRIGHT, '[ok]')
    return _c(Fore.RED, f'[{result}]')

def _ch(channel):
    return _c(Fore.YELLOW, f'@{channel}')


# ═══════════════════════════════════════════════════════════════
#  PID Lock
# ═══════════════════════════════════════════════════════════════

def acquire_lock():
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE) as f:
                old_pid = int(f.read().strip())
            try:
                import psutil
                if psutil.pid_exists(old_pid):
                    print(f'Already running (PID {old_pid})')
                    sys.exit(1)
                else:
                    os.remove(LOCK_FILE)
            except ImportError:
                import time
                if os.path.getmtime(LOCK_FILE) < (time.time() - 3600):
                    os.remove(LOCK_FILE)
                else:
                    print(f'Lock exists (PID {old_pid}). Delete grabber.pid if stale.')
                    sys.exit(1)
        except Exception:
            pass
    with open(LOCK_FILE, 'w') as f:
        f.write(str(os.getpid()))

def release_lock():
    try:
        os.remove(LOCK_FILE)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════
#  Bandwidth tracker
# ═══════════════════════════════════════════════════════════════

class BandwidthTracker:
    def __init__(self):
        self.proxy_bytes_sent     = 0
        self.proxy_bytes_received = 0
        self.messages_fetched     = 0
        self.images_downloaded    = 0
        self.start_time           = datetime.now()

    def add_message(self, text, img_raw_bytes=0):
        overhead = 60
        payload  = len(text.encode('utf-8'))
        self.proxy_bytes_received += payload + overhead + img_raw_bytes
        self.proxy_bytes_sent     += overhead
        self.messages_fetched     += 1
        if img_raw_bytes:
            self.images_downloaded += 1

    def proxy_kb(self):
        return round((self.proxy_bytes_sent + self.proxy_bytes_received) / 1024, 2)

    def summary_line(self):
        kb   = _c(Fore.CYAN if _COLOR else '', f'{self.proxy_kb()} KB')
        msgs = _c(Fore.CYAN if _COLOR else '', str(self.messages_fetched))
        imgs = _c(Fore.CYAN if _COLOR else '', str(self.images_downloaded))
        return f'Proxy: {kb}  |  Msgs: {msgs}  |  Imgs: {imgs}'

    def save_report(self):
        elapsed = (datetime.now() - self.start_time).total_seconds()
        report  = {
            'session_start':     self.start_time.strftime('%Y-%m-%d %H:%M:%S'),
            'session_end':       datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'elapsed_seconds':   round(elapsed),
            'messages_fetched':  self.messages_fetched,
            'images_downloaded': self.images_downloaded,
            'proxy_total_kb':    self.proxy_kb(),
        }
        with open(BW_LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(json.dumps(report, ensure_ascii=False) + '\n')
        log.info('━' * 55)
        log.info(f'SESSION END  |  {self.summary_line()}  |  {round(elapsed)}s')
        log.info('━' * 55)

bw = BandwidthTracker()


# ═══════════════════════════════════════════════════════════════
#  Telegram client
# ═══════════════════════════════════════════════════════════════

def build_tg_client(session_name='session'):
    if PROXY_ENABLED:
        proxy = {'proxy_type': 'socks5', 'addr': PROXY_HOST, 'port': PROXY_PORT, 'rdns': True}
        if PROXY_AUTH:
            proxy['username'] = PROXY_USER
            proxy['password'] = PROXY_PASS
            log.info(f'[Telegram] SOCKS5 {PROXY_HOST}:{PROXY_PORT}  auth=yes  user={PROXY_USER}')
        else:
            log.info(f'[Telegram] SOCKS5 {PROXY_HOST}:{PROXY_PORT}  auth=no')
    else:
        proxy = None
        log.info('[Telegram] Direct connection (no proxy)')

    kwargs = dict(connection=ConnectionTcpFull, connection_retries=5,
                  timeout=30, retry_delay=5, use_ipv6=False)
    if proxy:
        kwargs['proxy'] = proxy
    return TelegramClient(session_name, int(API_ID), API_HASH, **kwargs)


# ═══════════════════════════════════════════════════════════════
#  HTTP session for NodeBB
# ═══════════════════════════════════════════════════════════════

def build_http_session():
    # NODEBB_VIA_PROXY is fully independent of PROXY_ENABLED.
    # Set  via_proxy = false  in [nodebb] to reach NodeBB directly even when
    # the Telegram proxy is on — useful when NodeBB is on a local/reachable server.
    if NODEBB_VIA_PROXY:
        if not _SOCKS_AVAILABLE:
            log.warning('[NodeBB] via_proxy=true but aiohttp-socks not installed — falling back to direct.')
            connector = aiohttp.TCPConnector(ssl=False, limit=10)
            log.info('[NodeBB] HTTP direct (no proxy)')
        else:
            purl = (f'socks5://{PROXY_USER}:{PROXY_PASS}@{PROXY_HOST}:{PROXY_PORT}'
                    if PROXY_AUTH else f'socks5://{PROXY_HOST}:{PROXY_PORT}')
            connector = ProxyConnector.from_url(purl, ssl=False, limit=10, rdns=True)
            auth_lbl = f'auth=yes  user={PROXY_USER}' if PROXY_AUTH else 'auth=no'
            log.info(f'[NodeBB] HTTP via SOCKS5 {PROXY_HOST}:{PROXY_PORT}  {auth_lbl}')
    else:
        connector = aiohttp.TCPConnector(ssl=False, limit=10)
        log.info('[NodeBB] HTTP direct (no proxy)')
    return aiohttp.ClientSession(connector=connector, trust_env=False)


# ═══════════════════════════════════════════════════════════════
#  Helpers
# ═══════════════════════════════════════════════════════════════

_FA_WEEKDAYS = [
    'دوشنبه', 'سه‌شنبه', 'چهارشنبه', 'پنج‌شنبه',
    'جمعه', 'شنبه', 'یک‌شنبه',
]

def get_window_start():
    return datetime.now(timezone.utc) - timedelta(hours=HOURS_WINDOW)

def utc_to_tehran(dt):
    return dt.replace(tzinfo=timezone.utc).astimezone(TEHRAN_TZ).strftime('%Y-%m-%d %H:%M:%S')

def format_date_persian(dt):
    """
    Returns: جمعه 07-01-1405 ساعت 02:31
    Falls back to Gregorian if jdatetime not installed.
    """
    local      = dt.replace(tzinfo=timezone.utc).astimezone(TEHRAN_TZ)
    weekday_fa = _FA_WEEKDAYS[local.weekday()]
    time_str   = local.strftime('%H:%M')
    if _JDATE_AVAILABLE:
        jdt = jdatetime.datetime.fromgregorian(datetime=local)
        return f'{weekday_fa} {jdt.day:02d}-{jdt.month:02d}-{jdt.year} ساعت {time_str}'
    return f'{weekday_fa} {local.strftime("%d-%m-%Y")} ساعت {time_str}'

def channel_display(channel):
    name = _CHANNEL_NAMES.get(channel.lower())
    return f'@{channel} [{name}]' if name else f'@{channel}'


# ═══════════════════════════════════════════════════════════════
#  Channel list & name-cache helpers
# ═══════════════════════════════════════════════════════════════

def load_channels():
    """Read channels.txt — one @username per line, # = comment."""
    if not os.path.exists(CHANNELS_FILE):
        log.error(
            f'{CHANNELS_FILE} not found!  '
            'Create it with one channel username per line and restart.'
        )
        sys.exit(1)
    channels = []
    with open(CHANNELS_FILE, encoding='utf-8') as f:
        for line in f:
            ch = line.strip().lstrip('@').strip()
            if ch and not ch.startswith('#'):
                channels.append(ch)
    if not channels:
        log.error(f'{CHANNELS_FILE} is empty — add at least one channel.')
        sys.exit(1)
    return channels


def load_name_cache():
    """Return {username_lower: display_name} from channels_cache.ini."""
    cache = {}
    if os.path.exists(CHANNELS_CACHE):
        cfg = configparser.ConfigParser()
        cfg.read(CHANNELS_CACHE, encoding='utf-8')
        if cfg.has_section('names'):
            for k, v in cfg.items('names'):
                cache[k.strip().lower()] = v.strip()
    return cache


def save_name_cache(names: dict):
    """Write updated name dict back to channels_cache.ini."""
    cfg = configparser.ConfigParser()
    cfg['names'] = {k.lower(): v for k, v in sorted(names.items())}
    with open(CHANNELS_CACHE, 'w', encoding='utf-8') as f:
        f.write('# Auto-generated — do not edit by hand\n')
        cfg.write(f)


async def sync_channel_names(client, channels: list, cached: dict) -> dict:
    """
    Ensure every channel in `channels` has a display name.
    - New channels  → fetch title from Telegram and add to cache
    - Removed channels → pruned from cache automatically
    Returns the updated names dict (already saved to disk if changed).
    """
    names    = {}
    to_fetch = []

    for ch in channels:
        key = ch.lower()
        if key in cached:
            names[key] = cached[key]
        else:
            to_fetch.append(ch)

    changed = bool(to_fetch) or (len(cached) != len(names))

    if to_fetch:
        log.info(_c(Fore.CYAN if _COLOR else '', f'[Names] Fetching display names for {len(to_fetch)} new channel(s)…'))
        for ch in to_fetch:
            try:
                entity = await client.get_entity(ch)
                title  = getattr(entity, 'title', None) or getattr(entity, 'first_name', None) or ch
                names[ch.lower()] = title
                log.info(f'  {_c(Fore.YELLOW if _COLOR else "", "@"+ch)}  →  {title}')
            except Exception as e:
                log.warning(f'  Could not fetch name for @{ch}: {e}  (using username)')
                names[ch.lower()] = ch

    if changed:
        save_name_cache(names)
        log.info(f'[Names] Cache saved to  {CHANNELS_CACHE}')

    return names

def classify_msg(msg):
    has_text = bool(msg.text and msg.text.strip())
    if msg.media is None:
        return 'text' if has_text else 'skip'
    if isinstance(msg.media, MessageMediaPhoto):
        return 'image' if has_text else 'skip'
    return 'skip'

def clean_text(text):
    lines, cleaned = text.split('\n'), []
    for line in lines:
        core = re.sub(
            r'[\U0001F000-\U0001FFFF\u2600-\u26FF\u2700-\u27BF\uFE00-\uFE0F'
            r'⭐🤖📢👤🔔📣💬📰🗞\-–—•|\s\u200b-\u200f\u202a-\u202e\uFEFF]',
            '', line.strip()
        )
        if re.match(r'^@[A-Za-z0-9_]{3,}$', core):
            continue
        cleaned.append(line)
    return '\n'.join(cleaned).strip()


# ═══════════════════════════════════════════════════════════════
#  Image handling
# ═══════════════════════════════════════════════════════════════

async def download_photo_to_disk(client, msg, channel):
    try:
        filename = f'{channel}_{msg.id}.jpg'
        filepath = os.path.join(IMAGE_DIR, filename)

        if os.path.exists(filepath):
            log.debug(f'      [img] cached: {filename}')
            return filepath

        buf = io.BytesIO()
        await client.download_media(msg.media, file=buf)
        raw = buf.getvalue()

        if not raw or len(raw) > MAX_IMAGE_BYTES:
            log.warning(f'      [img] size {len(raw)//1024} KB exceeds limit — skipped')
            return None

        try:
            from PIL import Image
            img = Image.open(io.BytesIO(raw))
            out = io.BytesIO()
            img.convert('RGB').save(out, format='JPEG', quality=82, optimize=True)
            raw = out.getvalue()
        except Exception:
            pass

        with open(filepath, 'wb') as f:
            f.write(raw)

        bw.add_message('', len(raw))
        log.debug(f'      [img] saved {len(raw)//1024} KB → {filename}')
        return filepath

    except Exception as e:
        log.error(f'      [img] download failed: {e}')
        return None


async def upload_image_to_nodebb(http, filepath):
    """
    Encode image as base64 data URI for inline NodeBB markdown embedding.
    (The /api/v3/files upload endpoint is unavailable on this NodeBB version.)
    """
    try:
        with open(filepath, 'rb') as f:
            raw = f.read()
        b64 = base64.b64encode(raw).decode('ascii')
        log.debug(f'      [img] encoded as base64 ({len(raw)//1024} KB)')
        return f'data:image/jpeg;base64,{b64}'
    except Exception as e:
        log.error(f'      [img] base64 encode failed: {e}')
        return None


# ═══════════════════════════════════════════════════════════════
#  NodeBB push
# ═══════════════════════════════════════════════════════════════

async def push_to_nodebb(http, channel, msg_id, date_str, text, img_url=None):
    header  = f'**📡 {channel_display(channel)}** — {date_str}\n\n'
    content = header + text
    if img_url:
        content += f'\n\n![image]({img_url})'

    payload = {'content': content, '_uid': POSTER_UID}
    headers = {'Authorization': f'Bearer {NODEBB_API_KEY}', 'Content-Type': 'application/json'}
    url     = f'{NODEBB_URL}/api/v3/topics/{NODEBB_TOPIC_ID}'

    last_error = 'error'
    for attempt in range(1, NODEBB_RETRIES + 1):
        try:
            async with http.post(url, json=payload, headers=headers,
                                 timeout=aiohttp.ClientTimeout(total=30), ssl=False) as resp:
                if resp.status in (200, 201):
                    return 'ok'
                body = await resp.text()
                log.error(f'[NodeBB] HTTP {resp.status} (attempt {attempt}/{NODEBB_RETRIES}): {body[:300]}')
                last_error = f'HTTP {resp.status}'

        except aiohttp.ClientConnectorError as e:
            via = f'via proxy {PROXY_HOST}:{PROXY_PORT}' if (NODEBB_VIA_PROXY and PROXY_ENABLED) else 'direct'
            log.error(f'[NodeBB] Cannot connect to {NODEBB_URL} ({via}) — attempt {attempt}/{NODEBB_RETRIES}. ({e})')
            last_error = 'conn refused'

        except asyncio.TimeoutError:
            log.error(f'[NodeBB] Timeout (attempt {attempt}/{NODEBB_RETRIES})')
            last_error = 'timeout'

        except Exception as e:
            log.error(f'[NodeBB] Unexpected error (attempt {attempt}/{NODEBB_RETRIES}): {e}')
            last_error = 'error'

        if attempt < NODEBB_RETRIES:
            await asyncio.sleep(NODEBB_RETRY_DELAY)

    return last_error


# ═══════════════════════════════════════════════════════════════
#  Message processors
# ═══════════════════════════════════════════════════════════════

async def process_text_only(http, channel, msg, prefix=''):
    text = clean_text(msg.text)
    if not text:
        return False
    date_str = format_date_persian(msg.date)
    bw.add_message(text, 0)
    result = await push_to_nodebb(http, channel, msg.id, date_str, text)
    tag    = _c(Fore.BLUE if _COLOR else '', '[txt]')
    res    = _c(Fore.GREEN + Style.BRIGHT if _COLOR else '', '[ok]') if result == 'ok' \
             else _c(Fore.RED if _COLOR else '', f'[{result}]')
    log.info(f'{prefix}#{msg.id}  {tag}  {res}')
    return True


async def process_with_image_async(client, http, channel, msg, prefix=''):
    text = clean_text(msg.text)
    if not text:
        return False
    date_str = format_date_persian(msg.date)

    try:
        filepath = await download_photo_to_disk(client, msg, channel)
        img_url  = await upload_image_to_nodebb(http, filepath) if filepath else None
        bw.add_message(text, 0)
        result   = await push_to_nodebb(http, channel, msg.id, date_str, text, img_url)

        tag = _c(Fore.MAGENTA if _COLOR else '', '[cap+img]')    if img_url \
              else _c(Fore.YELLOW if _COLOR else '', '[cap-noimg]')
        res = _c(Fore.GREEN + Style.BRIGHT if _COLOR else '', '[ok]') if result == 'ok' \
              else _c(Fore.RED if _COLOR else '', f'[{result}]')
        log.info(f'{prefix}#{msg.id}  {tag}  {res}')

    except Exception as e:
        log.error(f'{prefix}#{msg.id} [img] failed ({e}) — retrying text-only')
        try:
            bw.add_message(text, 0)
            result = await push_to_nodebb(http, channel, msg.id, date_str, text)
            tag    = _c(Fore.YELLOW if _COLOR else '', '[cap-fallback]')
            res    = _c(Fore.GREEN + Style.BRIGHT if _COLOR else '', '[ok]') if result == 'ok' \
                     else _c(Fore.RED if _COLOR else '', f'[{result}]')
            log.info(f'{prefix}#{msg.id}  {tag}  {res}')
        except Exception as e2:
            log.error(f'{prefix}#{msg.id} [fallback] also failed: {e2}')
    return True


async def process_message(client, http, channel, msg, prefix=''):
    msg_type = classify_msg(msg)
    if msg_type == 'skip':
        return False
    if msg_type == 'text':
        return await process_text_only(http, channel, msg, prefix)
    if msg_type == 'image':
        if GRAB_MODE == 'text+image':
            return await process_with_image_async(client, http, channel, msg, prefix)
        log.debug(f'{prefix}#{msg.id} [image skipped — text-only mode]')
        return False
    return False


# ═══════════════════════════════════════════════════════════════
#  Auto-join helper
# ═══════════════════════════════════════════════════════════════

async def ensure_joined(client, channel: str) -> bool:
    """
    If AUTO_JOIN is enabled, check whether the account is already a member
    of `channel`.  If not, join it automatically (public channels only).

    Returns True  → channel is accessible (was already joined, or just joined now)
    Returns False → channel is private / inaccessible / join failed
    """
    if not AUTO_JOIN:
        return True

    try:
        entity = await client.get_entity(channel)
    except Exception as e:
        log.warning(f'[AutoJoin] Cannot resolve @{channel}: {e}')
        return False

    # Only broadcast/megagroup channels need joining; skip bots/users/chats
    if not isinstance(entity, Channel):
        return True

    # Check current participation status
    already_in = False
    try:
        await client(GetParticipantRequest(channel=entity, participant='me'))
        already_in = True
    except UserAlreadyParticipantError:
        already_in = True
    except Exception:
        already_in = False   # not a participant yet

    if already_in:
        log.debug(f'[AutoJoin] Already a member of @{channel}')
        return True

    # Not a member → try to join
    try:
        await client(JoinChannelRequest(entity))
        log.info(
            _c(Fore.GREEN if _COLOR else '', f'[AutoJoin] ✓ Joined @{channel}')
        )
        return True
    except ChannelPrivateError:
        log.warning(f'[AutoJoin] @{channel} is private — cannot join automatically')
        return False
    except InviteHashExpiredError:
        log.warning(f'[AutoJoin] @{channel} invite expired')
        return False
    except UserAlreadyParticipantError:
        return True   # race-condition: joined between the check and the request
    except Exception as e:
        log.error(f'[AutoJoin] Failed to join @{channel}: {e}')
        return False


# ═══════════════════════════════════════════════════════════════
#  Main
# ═══════════════════════════════════════════════════════════════

async def run():
    global _CHANNEL_NAMES
    acquire_lock()

    # ── Load channels from channels.txt ──────────────────────────
    channels = load_channels()

    proxy_info = f'{PROXY_HOST}:{PROXY_PORT} (auth={PROXY_AUTH})' if PROXY_ENABLED else 'disabled'
    H = _c(Fore.CYAN if _COLOR else '', '═' * 55)
    S = _c(Fore.CYAN if _COLOR else '', '━' * 55)

    log.info(H)
    log.info(_c(Fore.CYAN + Style.BRIGHT if _COLOR else '', 'Telegram → NodeBB Grabber v7.6'))
    log.info(f'  Mode     : {_c(Fore.YELLOW if _COLOR else "", GRAB_MODE)}')
    log.info(f'  Channels : {_c(Fore.YELLOW if _COLOR else "", str(len(channels)))}')
    log.info(f'  Proxy    : {proxy_info}')
    log.info(f'  NodeBB   : {NODEBB_URL}  topic={NODEBB_TOPIC_ID}')
    nodebb_via = (f'via SOCKS5 {PROXY_HOST}:{PROXY_PORT}'
                  if NODEBB_VIA_PROXY else 'direct (no proxy)')
    log.info(f'  NodeBB↑  : {nodebb_via}')
    log.info(f'  Poll     : every {POLL_INTERVAL}s')
    log.info(H)

    since_utc = get_window_start()
    log.info(f'Window start: {utc_to_tehran(since_utc)} Tehran')

    client = build_tg_client()
    try:
        # Manually connect — never call client.start() here so the session file
        # from install.py is always reused without any interactive login prompt.
        await client.connect()

        try:
            me = await client.get_me()
            if me is None:
                raise Exception('no user returned')
        except Exception:
            log.error(
                _c(Fore.RED + Style.BRIGHT if _COLOR else '',
                   'NOT LOGGED IN — run  install.py  first to authenticate, then run the grabber.')
            )
            return

        name = me.username or me.first_name or '?'
        log.info(
            f'Signed in as: {_c(Fore.GREEN + Style.BRIGHT if _COLOR else "", "@" + name)}'
            f'  {_c(Fore.WHITE + Style.DIM if _COLOR else "", "(session reused)")}'
        )

        # ── Sync channel display names (fetch new, prune removed) ─
        cached           = load_name_cache()
        _CHANNEL_NAMES   = await sync_channel_names(client, channels, cached)

        # ── Auto-join any channels the account hasn't joined yet ──
        if AUTO_JOIN:
            log.info(_c(Fore.CYAN if _COLOR else '', '[AutoJoin] Checking membership for all channels…'))
            reachable = []
            for ch in channels:
                ok_join = await ensure_joined(client, ch)
                if ok_join:
                    reachable.append(ch)
                else:
                    log.warning(f'[AutoJoin] Skipping @{ch} — not accessible')
            if len(reachable) < len(channels):
                log.warning(f'[AutoJoin] {len(channels)-len(reachable)} channel(s) skipped (private or unreachable)')
            channels = reachable

        async with build_http_session() as http:

            # ── Phase 1: seed ─────────────────────────────────────
            log.info(S)
            log.info(_c(Fore.CYAN if _COLOR else '', '[Phase 1] Seeding — last message per channel'))
            last_ids = {}

            for channel in channels:
                log.info(f'  ▶ {_ch(channel)}')
                last_id, found = 0, False

                async for msg in client.iter_messages(channel, limit=20):
                    if msg.id > last_id:
                        last_id = msg.id
                    msg_utc = msg.date.replace(tzinfo=timezone.utc) if msg.date else None
                    if msg_utc and msg_utc < since_utc:
                        break
                    ok = await process_message(client, http, channel, msg, '    ')
                    if ok:
                        found = True
                        break

                if last_id == 0:
                    try:
                        latest = await client.get_messages(channel, limit=1)
                        if latest:
                            last_id = latest[0].id
                    except Exception:
                        pass

                last_ids[channel] = last_id
                sym = (_c(Fore.GREEN if _COLOR else '', '✓')
                       if found else _c(Fore.WHITE + Style.DIM if _COLOR else '', '○'))
                log.info(f'  {sym}  |  {bw.summary_line()}')

            # ── Phase 2: live monitoring ──────────────────────────
            log.info(S)
            log.info(_c(Fore.CYAN if _COLOR else '',
                        f'[Phase 2] Live monitoring every {POLL_INTERVAL}s  (Ctrl+C to stop)'))

            while True:
                await asyncio.sleep(POLL_INTERVAL)
                ts         = datetime.now(TEHRAN_TZ).strftime('%H:%M:%S')
                window_utc = get_window_start()

                for channel in channels:
                    min_id = last_ids.get(channel, 0)
                    async for msg in client.iter_messages(channel, min_id=min_id, limit=10):
                        if msg.id <= min_id:
                            continue
                        if msg.id > last_ids.get(channel, 0):
                            last_ids[channel] = msg.id
                        msg_utc = msg.date.replace(tzinfo=timezone.utc) if msg.date else None
                        if msg_utc and msg_utc < window_utc:
                            continue
                        prefix = f'[{ts}] 🆕 {_ch(channel)} '
                        await process_message(client, http, channel, msg, prefix)
                        break

    except KeyboardInterrupt:
        log.info('Stopped by user.')
    except Exception as e:
        log.error(f'Fatal: {e}', exc_info=True)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
        bw.save_report()
        release_lock()
        log.info('Bye! 👋')


if __name__ == '__main__':
    setup_logging()
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run())