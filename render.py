"""Shared helpers for the image posts: find Chrome and turn an HTML page into a PNG."""
import os
import shutil
import subprocess
import tempfile

FONT_LINK = '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=block" rel="stylesheet">'

# Shared look: dark frame, Inter font, purple/blue glow at the top.
BASE_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body { background: #0b1020; color: #eef1f6;
  font-family: Inter, "Helvetica Neue", Arial, "Liberation Sans", "DejaVu Sans", sans-serif; -webkit-font-smoothing: antialiased; }
.wrap { background:
  radial-gradient(1000px 320px at 0% 0%, rgba(124,92,255,.22), transparent 70%),
  radial-gradient(800px 280px at 100% 0%, rgba(56,189,248,.14), transparent 70%); }
.kicker { font-size: 14px; font-weight: 700; letter-spacing: .18em; text-transform: uppercase; color: #a78bfa; }
.title { font-size: 40px; font-weight: 800; letter-spacing: -.02em; margin-top: 4px; }
.foot { display: flex; justify-content: space-between; align-items: flex-end; font-size: 13px; color: #6f788b; font-weight: 500; }
.up { color: #16a34a; } .down { color: #dc2626; } .flat { color: #6b7280; }
"""


def find_chrome():
    for p in (os.environ.get("CHROME_PATH"),
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"),
              shutil.which("chromium"), shutil.which("chromium-browser")):
        if p and os.path.exists(p):
            return p
    return None


def html_to_png(page, width, height, out_path):
    """Screenshot an HTML page at 2x. Returns True if a real PNG was made."""
    chrome = find_chrome()
    if not chrome:
        print("! Chrome not found, can't draw the image.")
        return False
    with tempfile.TemporaryDirectory() as tmp:
        page_path = os.path.join(tmp, "page.html")
        with open(page_path, "w") as f:
            f.write(page)
        cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               "--force-device-scale-factor=2", f"--window-size={width},{height}",
               "--virtual-time-budget=8000", f"--screenshot={os.path.abspath(out_path)}", f"file://{page_path}"]
        if os.environ.get("CI"):
            cmd.insert(1, "--no-sandbox")
        try:
            subprocess.run(cmd, check=True, timeout=90, capture_output=True)
        except (subprocess.SubprocessError, OSError) as e:
            print(f"! Chrome failed to draw the image: {e}")
            return False
    return os.path.exists(out_path) and os.path.getsize(out_path) > 10_000
