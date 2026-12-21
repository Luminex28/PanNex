"""Starts PanNex for the desktop app: the same Flask app, served by waitress on 127.0.0.1 only.

The Electron window launches this with the bundled Python and these environment variables:
PANNEX_DESKTOP=1, PORT, DB_PATH, PANNEX_CONFIG (JSON with the user's Gemini key), PANNEX_TOKEN (per-launch secret).
It exits when the window closes its stdin, so it never outlives the app.
"""
import os
import sys
import threading

APP_DIR = os.environ.get("PANNEX_APP_DIR") or os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)


def _exit_with_parent():
    try:
        while sys.stdin.read(1024):
            pass
    finally:
        os._exit(0)


def main():
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    from waitress import serve

    import app as pannex
    port = int(os.environ["PORT"])
    print(f"PANNEX_READY http://127.0.0.1:{port}", flush=True)
    serve(pannex.app, host="127.0.0.1", port=port, threads=6, ident="PanNex", _quiet=True)


if __name__ == "__main__":
    main()
