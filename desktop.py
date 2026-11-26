"""Optional Windows desktop shell; the existing authenticated loopback API stays local."""
import os
import sys
import threading
import traceback
from pathlib import Path


def main():
    if os.name != 'nt':
        raise SystemExit('Desktop mode requires Windows. Use python app.py on this platform.')
    import ctypes
    import app
    # Windowed builds may have no stdout or stderr. Save diagnostics in the data root.
    log = (app.ROOT / 'desktop.log').open('a', encoding='utf8', buffering=1)
    if sys.stdout is None: sys.stdout = log
    if sys.stderr is None: sys.stderr = log
    server = None
    try:
        import webview
        webview.settings['ALLOW_DOWNLOADS'] = True
        webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = True
        server = app.ThreadingHTTPServer((app.ADDRESS, app.PORT), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=app.monitor, daemon=True).start()
        window = webview.create_window('Takeout Manager V'+app.VERSION,
            f'http://{app.ADDRESS}:{app.PORT}', width=1280, height=840,
            min_size=(360, 560), background_color='#121212')
        def closing():
            if app.S.busy or app.INSTALL_LOCK.locked():
                # Do not terminate an in-progress write or installation.
                ctypes.windll.user32.MessageBoxW(None,'A local operation is active. Use Stop safely in the application and wait for it to finish before closing.', 'Takeout Manager', 0x30)
                return False
            return True
        window.events.closing += closing
        webview.start(gui='edgechromium', private_mode=False,
                      storage_path=str(app.ROOT/'webview_profile'), debug=False)
    except Exception as exc:
        traceback.print_exc(file=log)
        ctypes.windll.user32.MessageBoxW(None, 'Could not start Takeout Manager. Check whether another instance is open, whether WebView2 is installed, and desktop.log.\n\n'+str(exc), 'Takeout Manager', 0x10)
    finally:
        if server is not None:
            app.S.stop.set(); app.S.pause.clear()
            server.shutdown(); server.server_close()
        log.flush()

if __name__ == '__main__':
    main()
