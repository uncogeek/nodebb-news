#!/usr/bin/env python3
"""
Telegram → NodeBB Grabber — Installer & First-Run Setup
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Run this once before starting the grabber:
    python install.py
"""

import subprocess
import sys
import os
import configparser
import asyncio

# ── ANSI colors (no external deps required here) ──────────────
if sys.platform == 'win32':
    os.system('color')   # enable ANSI on Windows cmd/powershell

R   = '\033[1;31m'   # bold red
G   = '\033[1;32m'   # bold green
Y   = '\033[1;33m'   # bold yellow
B   = '\033[1;34m'   # bold blue
M   = '\033[1;35m'   # bold magenta
C   = '\033[1;36m'   # bold cyan
W   = '\033[1;37m'   # bold white
DIM = '\033[2m'      # dim
RST = '\033[0m'      # reset all


# ── Helpers ───────────────────────────────────────────────────
def p(msg=''):      print(msg)
def ok(msg):        print(f'  {G}✓  {RST}{msg}')
def fail(msg):      print(f'  {R}✗  {RST}{msg}')
def warn(msg):      print(f'  {Y}⚠  {RST}{msg}')
def info(msg):      print(f'  {B}ℹ  {RST}{msg}')
def ask(msg):       return input(f'  {W}{msg}{RST} ').strip()
def step(title):    print(f'\n{C}━━━  {W}{title}{RST}\n')


def banner():
    p()
    p(f'{C}╔══════════════════════════════════════════════════════════╗{RST}')
    p(f'{C}║  {W}📡  Telegram → NodeBB Grabber  —  Installer & Setup    {C}║{RST}')
    p(f'{C}╚══════════════════════════════════════════════════════════╝{RST}')
    p()


# ── Package list ──────────────────────────────────────────────
# (pip_name, import_name_to_check)
PACKAGES = [
    ('telethon',      'telethon'),
    ('aiohttp',       'aiohttp'),
    ('aiohttp-socks', 'aiohttp_socks'),
    ('pytz',          'pytz'),
    ('jdatetime',     'jdatetime'),
    ('Pillow',        'PIL'),
    ('colorama',      'colorama'),
]

# Iran-accessible PyPI mirrors (tried in order)
MIRRORS = [
    ('Runflare', 'https://mirror-pypi.runflare.com/simple'),
    ('Liara',    'https://docs.liara.ir/mirrors/pypi/'),
]


# ── Installation logic ────────────────────────────────────────
def is_installed(import_name: str) -> bool:
    try:
        __import__(import_name)
        return True
    except ImportError:
        return False


def pip_install(pkg: str, index_url: str = None, proxy: str = None) -> tuple[bool, str]:
    cmd = [sys.executable, '-m', 'pip', 'install', '--quiet', pkg]
    if index_url:
        cmd += ['-i', index_url]
    if proxy:
        cmd += ['--proxy', proxy]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return r.returncode == 0, r.stderr.strip()
    except subprocess.TimeoutExpired:
        return False, 'Timed out after 120s'
    except Exception as e:
        return False, str(e)


def try_install_package(pkg: str, imp: str) -> bool:
    """Try each Iran mirror in order. Returns True if installed."""
    for mirror_name, mirror_url in MIRRORS:
        label = f'{C}{pkg}{RST}  {DIM}← {mirror_name}{RST}'
        print(f'    {Y}↓{RST}  {label}', end='', flush=True)
        success, err_out = pip_install(pkg, index_url=mirror_url)
        if success and is_installed(imp):
            print(f'\r    {G}✓{RST}  {label}          ')
            return True
        else:
            print(f'\r    {Y}·{RST}  {label}  {DIM}failed{RST}      ')
    return False


def install_all() -> list:
    """Install all packages. Returns list of (pkg, imp) that failed."""
    step('Installing required packages')
    failed = []

    for pkg, imp in PACKAGES:
        if is_installed(imp):
            ok(f'{C}{pkg}{RST}  {DIM}(already installed){RST}')
            continue

        if not try_install_package(pkg, imp):
            failed.append((pkg, imp))
            fail(f'{R}{pkg}{RST}  could not be installed from Iran mirrors')

    return failed


def install_via_proxy(failed: list) -> list:
    """Ask user for SOCKS5 proxy and retry failed packages. Returns still-failed list."""
    step('Retry via SOCKS5 proxy')
    p(f'  {Y}Enter your SOCKS5 proxy (same one used in config.ini):{RST}')

    host = ask('Proxy IP   (e.g. 127.0.0.1):') or '127.0.0.1'
    port = ask('Proxy port (e.g. 10818):') or '10818'
    proxy_url = f'socks5h://{host}:{port}'
    info(f'Using  {proxy_url}')
    p()

    still_failed = []
    for pkg, imp in failed:
        label = f'{C}{pkg}{RST}  {DIM}← proxy {host}:{port}{RST}'
        print(f'    {Y}↓{RST}  {label}', end='', flush=True)
        success, _ = pip_install(pkg, proxy=proxy_url)
        if success and is_installed(imp):
            print(f'\r    {G}✓{RST}  {label}          ')
        else:
            print(f'\r    {R}✗{RST}  {label}  {DIM}still failed{RST}  ')
            still_failed.append((pkg, imp))

    return still_failed


# ── Telegram login ────────────────────────────────────────────
def _build_proxy_dict(cfg):
    try:
        if not cfg.getboolean('proxy', 'enabled', fallback=False):
            return None
        proxy = {
            'proxy_type': 'socks5',
            'addr':       cfg.get('proxy', 'host', fallback='127.0.0.1'),
            'port':       cfg.getint('proxy', 'port', fallback=10818),
            'rdns':       True,
        }
        if cfg.getboolean('proxy', 'auth', fallback=False):
            proxy['username'] = cfg.get('proxy', 'user', fallback='')
            proxy['password'] = cfg.get('proxy', 'pass', fallback='')
        return proxy
    except Exception:
        return None


def telegram_login() -> bool:
    step('Telegram Login')

    if not os.path.exists('config.ini'):
        fail('config.ini not found!')
        return False

    cfg = configparser.ConfigParser()
    cfg.read('config.ini', encoding='utf-8')

    try:
        api_id   = cfg['telegram']['api_id'].strip()
        api_hash = cfg['telegram']['api_hash'].strip()
        phone    = cfg['telegram']['phone'].strip()
    except KeyError as e:
        fail(f'Missing key in config.ini: {e}')
        return False

    if not api_id or not api_hash or not phone:
        fail('api_id, api_hash, or phone is empty in config.ini.')
        return False

    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    import builtins
    import logging as _logging
    from telethon import TelegramClient
    from telethon.network.connection import ConnectionTcpFull
    _logging.getLogger('telethon').setLevel(_logging.ERROR)

    proxy = _build_proxy_dict(cfg)
    if proxy:
        info(f'Proxy: socks5://{proxy["addr"]}:{proxy["port"]}')

    kwargs = dict(connection=ConnectionTcpFull, connection_retries=5,
                  timeout=30, retry_delay=5, use_ipv6=False)
    if proxy:
        kwargs['proxy'] = proxy

    # ── Check if already logged in ────────────────────────────
    async def check_existing():
        if not os.path.exists('session.session'):
            return None
        client = TelegramClient('session', int(api_id), api_hash, **kwargs)
        try:
            await client.connect()
            me = await client.get_me()
            return me
        except Exception:
            return None
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    existing = asyncio.run(check_existing())
    if existing:
        uname = f' (@{existing.username})' if existing.username else ''
        ok(f'Already logged in as:  {W}{existing.first_name}{uname}{RST}')
        info('Session is valid — no login needed.')
        return True

    # ── Need to log in fresh ──────────────────────────────────
    info(f'Logging in as  {W}{phone}{RST}')
    info('Telegram will send a one-time code via SMS or the Telegram app.')
    p()

    _real_print = builtins.print
    def _filtered_print(*args, **kw):
        text = ' '.join(str(a) for a in args)
        if 'Signed in successfully' in text or 'remember to not break' in text:
            return
        _real_print(*args, **kw)

    async def do_login():
        builtins.print = _filtered_print
        try:
            client = TelegramClient('session', int(api_id), api_hash, **kwargs)
            await client.connect()
            await client.start(
                phone=lambda: phone,
                code_callback=lambda: input(
                    f'  {W}Enter the code Telegram sent to your phone:{RST} '
                ),
                password=lambda: input(
                    f'  {W}Enter your Telegram 2FA password'
                    f' {DIM}(Settings → Privacy → Two-Step Verification):{RST} '
                ),
            )
            me = await client.get_me()
            await client.disconnect()
            return me
        finally:
            builtins.print = _real_print

    try:
        me = asyncio.run(do_login())
        p()
        uname = f' (@{me.username})' if me.username else ''
        ok(f'Signed in as:  {W}{me.first_name}{uname}{RST}')
        info('Session saved to  session.session')
        return True
    except Exception as e:
        fail(f'Telegram login failed: {e}')
        return False

# ── Main ──────────────────────────────────────────────────────
def main():
    banner()

    # Python version check
    if sys.version_info < (3, 8):
        fail(f'Python 3.8+ required. You have {sys.version}')
        sys.exit(1)
    ok(f'Python  {sys.version.split()[0]}')

    # Config check
    if not os.path.exists('config.ini'):
        warn('config.ini not found in this folder.')
        info('Make sure config.ini is in the same folder as install.py.')
        sys.exit(1)
    ok('config.ini found')

    # ── Step 1: Install packages ──────────────────────────────
    failed = install_all()

    if failed:
        p()
        warn(f'{len(failed)} package(s) could not be installed from Iran mirrors:')
        for pkg, _ in failed:
            p(f'      {R}•  {pkg}{RST}')
        p()
        ans = ask('Try installing them via SOCKS5 proxy? (y/n):').lower()
        if ans == 'y':
            failed = install_via_proxy(failed)

        if failed:
            p()
            fail('The following packages could NOT be installed:')
            for pkg, _ in failed:
                p(f'      {R}•  {pkg}{RST}')
            p()
            info('Please install them manually and re-run install.py.')
            sys.exit(1)

    p()
    p(f'  {G}All packages installed successfully!{RST}')

    # ── Step 2: Telegram login ────────────────────────────────
    p()
    ans = ask('Proceed to Telegram login now? (y/n):').lower()
    if ans != 'y':
        info('Skipping login. Run  install.py  again to log in.')
        sys.exit(0)

    login_ok = telegram_login()

    # ── Final message ─────────────────────────────────────────
    p()
    if login_ok:
        p(f'{G}╔══════════════════════════════════════════════════════════╗{RST}')
        p(f'{G}║                                                          ║{RST}')
        p(f'{G}║   ✅  Setup is complete!                                  ║{RST}')
        p(f'{G}║                                                          ║{RST}')
        p(f'{G}║   Start the grabber with:                                ║{RST}')
        p(f'{G}║                                                          ║{RST}')
        p(f'{G}║       {W}python grabber_nodebb.py{G}                           ║{RST}')
        p(f'{G}║                                                          ║{RST}')
        p(f'{G}╚══════════════════════════════════════════════════════════╝{RST}')
    else:
        p(f'{Y}╔══════════════════════════════════════════════════════════╗{RST}')
        p(f'{Y}║                                                          ║{RST}')
        p(f'{Y}║   ⚠  Login failed.                                       ║{RST}')
        p(f'{Y}║   Check your config.ini and run install.py again.        ║{RST}')
        p(f'{Y}║                                                          ║{RST}')
        p(f'{Y}╚══════════════════════════════════════════════════════════╝{RST}')
    p()


if __name__ == '__main__':
    main()