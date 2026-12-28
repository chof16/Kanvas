import json
import os
import shutil
import subprocess
import sys

from kanvas_board.server import qr_codes
from kanvas_board.errors import KanvasError


TAILSCALE_PATHS = (
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe"),
)


def tailscale_self():
    """This computer on Tailscale: (IPv4 address, DNS name or "", whether MagicDNS gives names)."""
    exe = shutil.which("tailscale") or next((p for p in TAILSCALE_PATHS if os.path.isfile(p)), None)
    if not exe:
        raise KanvasError("Tailscale is not installed here. Get it from https://tailscale.com/download, "
                          "sign in on this computer and on your phone, then run this again.")
    try:
        proc = subprocess.run([exe, "status", "--json"], capture_output=True, timeout=15)
        status = json.loads(proc.stdout.decode("utf-8", "replace"))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise KanvasError("Tailscale did not say this computer's address. Is it running? Try `tailscale status`.")
    if status.get("BackendState") != "Running":
        raise KanvasError(f"Tailscale is not connected ({status.get('BackendState') or 'unknown state'}). "
                          "Connect it (`tailscale up`, or the Tailscale app), then run this again.")
    me = status.get("Self") or {}
    ips = [ip for ip in me.get("TailscaleIPs") or [] if "." in ip]
    if not ips:
        raise KanvasError("Tailscale gave this computer no IPv4 address; check `tailscale status`.")
    name = (me.get("DNSName") or "").rstrip(".").lower()
    magic = bool((status.get("CurrentTailnet") or {}).get("MagicDNSEnabled")) and bool(name)
    return ips[0], name, magic


def tailscale_names(ip, name):
    """What a phone may type to reach this computer: its address, full name and short name."""
    return {n for n in (ip, name, name.split(".")[0]) if n}


def phone_line(urls):
    return f"On your phone (Tailscale): {urls[0]}" + (f"  or  {urls[1]}" if len(urls) > 1 else "")


def print_phone(urls):
    print(phone_line(urls))
    if sys.stdout.isatty():
        print("Scan it with your phone's camera:")
        print(qr_codes.qr_text(urls[0]))
    print("Anyone on your Tailscale network can open and edit your boards.")
