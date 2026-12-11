#!/usr/bin/env python3
"""Live WhatsApp linking QR viewer for the Briar whatsmeow bridge.

The bridge writes the current pairing payload to ``store/qr-latest.txt`` every
time WhatsApp rotates it (~20s). This window re-renders on every rotation so
the phone never sees an expired code, and closes once the device is paired.
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import sys
import time

# Mandatory trusted private profile; no public pairing identity/host defaults.
from briar_whatsapp_site import QR_BRIDGE_DIR as BRIDGE_DIR, QR_FILE, QR_DEVICE_DB as DEVICE_DB, QR_BOT_NUMBER as BOT_NUMBER, QR_PAUSE_FLAG as PAUSE_FLAG, QR_INTERPRETERS
import briar_whatsapp_site as _site






def _refuse_if_paused() -> None:
    """Same guard the systemd drop-in applies: no pairing while WA is blocked."""
    if not os.path.exists(PAUSE_FLAG):
        return
    sys.stderr.write(
        "briar link: refused — WhatsApp pairing is paused.\n"
        f"  Flag: {PAUSE_FLAG}\n"
        f"  Why:  see {PAUSE_FLAG}.status.md\n"
        "  Only Alex clears the block; do not delete the flag to work around it.\n"
    )
    sys.exit(3)


_refuse_if_paused()


def _reexec_environment() -> dict[str, str]:
    """Pass only the named display/locale and QR bridge settings to Python."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "BRIAR_QR_REEXEC": "1",
           "PYTHONDONTWRITEBYTECODE": "1"}
    for name in (
        "HOME", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
        "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
        "LANG", "LC_ALL", "LC_CTYPE", "BRIAR_BRIDGE_DIR",
    ):
        value = os.environ.get(name)
        if value is not None:
            env[name] = value
    return env


def _reexec_with_deps() -> None:
    """Re-exec under an interpreter that has qrcode/PIL/tkinter, if needed."""
    try:
        import qrcode  # noqa: F401
        import tkinter  # noqa: F401
        from PIL import ImageTk  # noqa: F401

        return
    except ImportError:
        pass

    if os.environ.get("BRIAR_QR_REEXEC"):
        sys.exit(
            "briar link: needs python packages qrcode, pillow and tkinter.\n"
            "Install with: pip install qrcode pillow"
        )

    for candidate in QR_INTERPRETERS:
        if candidate == sys.executable or not os.path.exists(candidate):
            continue
        env = _reexec_environment()
        # A shared viewer cannot rediscover an external private profile merely
        # from its own script directory. Restart the explicitly trusted private
        # bootstrap instead;never inherit ambient Python import/startup settings.
        entrypoint = Path(getattr(_site, "QR_REEXEC_BOOTSTRAP", os.path.abspath(__file__)))
        if not entrypoint.is_absolute() or not entrypoint.is_file():
            sys.exit("briar link: trusted QR restart entrypoint is unavailable.")
        os.execve(candidate, [candidate, str(entrypoint), *sys.argv[1:]], env)

    sys.exit("briar link: no interpreter with qrcode/pillow/tkinter found.")


_reexec_with_deps()

import tkinter as tk  # noqa: E402
from tkinter import font as tkfont  # noqa: E402

import qrcode  # noqa: E402
from PIL import ImageTk  # noqa: E402


def device_is_paired() -> bool:
    if not os.path.exists(DEVICE_DB):
        return False
    try:
        uri = f"file:{DEVICE_DB}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=1.0) as conn:
            row = conn.execute(
                "SELECT count(*) FROM whatsmeow_device WHERE jid IS NOT NULL AND jid != ''"
            ).fetchone()
        return bool(row and row[0])
    except sqlite3.Error:
        return False


class LinkWindow:
    POLL_MS = 500
    STALE_AFTER_S = 25

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Briar — link WhatsApp (bot SIM)")
        self.root.configure(bg="white")
        self.root.attributes("-topmost", True)

        heading = tkfont.Font(family="sans-serif", size=13, weight="bold")
        body = tkfont.Font(family="sans-serif", size=10)

        tk.Label(
            self.root,
            text=f"Bot SIM {BOT_NUMBER}  ·  WhatsApp → Settings → Linked devices",
            font=heading,
            bg="white",
        ).pack(padx=16, pady=(14, 2))
        tk.Label(
            self.root,
            text="Scan whatever is on screen — it refreshes itself every ~20 seconds.",
            font=body,
            bg="white",
            fg="#444444",
        ).pack(padx=16, pady=(0, 10))

        self.image_label = tk.Label(self.root, bg="white")
        self.image_label.pack(padx=16)

        self.status = tk.Label(self.root, text="Waiting for the bridge…", font=body, bg="white")
        self.status.pack(padx=16, pady=(10, 16))

        self.current_code: str | None = None
        self.code_seen_at = 0.0
        self.photo: ImageTk.PhotoImage | None = None
        self.root.after(self.POLL_MS, self.tick)

    def read_code(self) -> str | None:
        try:
            with open(QR_FILE, "r", encoding="utf-8") as handle:
                code = handle.read().strip()
        except OSError:
            return None
        return code or None

    def render(self, code: str) -> None:
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=8, border=2)
        qr.add_data(code)
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        self.photo = ImageTk.PhotoImage(image)
        self.image_label.configure(image=self.photo)

    def tick(self) -> None:
        if device_is_paired():
            self.status.configure(text="Linked. You can close this window.", fg="#1a7f37")
            self.root.after(2500, self.root.destroy)
            return

        code = self.read_code()
        if code and code != self.current_code:
            self.current_code = code
            self.code_seen_at = time.monotonic()
            self.render(code)

        if self.current_code is None:
            self.status.configure(text="Waiting for the bridge to emit a code…", fg="#a15c00")
        else:
            age = int(time.monotonic() - self.code_seen_at)
            if code is None:
                self.status.configure(
                    text="Code window closed — restart the bridge to get a fresh QR.",
                    fg="#a15c00",
                )
            elif age > self.STALE_AFTER_S:
                self.status.configure(
                    text=f"Code is {age}s old, a fresh one is due any moment.", fg="#a15c00"
                )
            else:
                self.status.configure(text=f"Live code · {age}s old · scan now", fg="#1a7f37")

        self.root.after(self.POLL_MS, self.tick)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    LinkWindow().run()
