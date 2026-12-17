"""One command for everything.

    python run.py              fetch the latest data, build, open the site in your browser
    python run.py --offline    skip fetching: rebuild from data/raw and open the site
    python run.py --backfill 30   also spend up to 30 minutes per source filling in 2015 onwards
    python run.py --no-serve   fetch and build only (what the GitHub Action does)

Missing Python packages are installed on first run.
"""
import argparse
import http.server
import importlib.util
import subprocess
import sys
import threading
import webbrowser
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable


def ensure_packages():
    need = {"duckdb": "duckdb", "pyarrow": "pyarrow", "requests": "requests", "bs4": "beautifulsoup4", "lxml": "lxml"}
    missing = [m for m in need if importlib.util.find_spec(m) is None]
    if missing:
        print("首次运行，安装需要的套件…")
        subprocess.run([PY, "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")], check=True)


def step(label, *args):
    print(f"\n▶ {label}")
    r = subprocess.run([PY, *args], cwd=ROOT / "pipeline")
    if r.returncode != 0:
        print(f"  （{label} 出错，继续下一步；已有的数据不受影响）")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(port):
    handler = partial(QuietHandler, directory=str(ROOT / "site"))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://localhost:{port}"
    print(f"\n✔ 网站已开启：{url}   （按 Ctrl+C 结束）")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已结束。")


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows consoles may not default to UTF-8
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Attention Flow: fetch, build, view")
    ap.add_argument("--offline", action="store_true", help="不抓新数据，只用已有的数据重建")
    ap.add_argument("--backfill", type=float, default=0, metavar="MIN", help="每个来源额外花多少分钟回补 2015 年以来的数据")
    ap.add_argument("--no-serve", action="store_true", help="只抓取和重建，不开网站")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()

    ensure_packages()
    if not a.offline:
        since = ["--since", "2015-07-01", "--max-minutes", str(a.backfill)] if a.backfill else []
        step("Google 热搜快照", "fetch_trends.py")
        step("维基百科每日热榜", "fetch_top.py", *(since + ["--newest-first"] if since else []))
        step("当天发生的事（Current events）", "fetch_events.py", *since)
        step("故事条目浏览量", "fetch_story_views.py", "--max-minutes", str(a.backfill or 5))
    step("建立网站数据", "build.py")
    if not a.no_serve:
        serve(a.port)


if __name__ == "__main__":
    main()
