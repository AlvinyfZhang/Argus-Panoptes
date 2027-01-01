import argparse
import os
import threading
import webbrowser

from waitress import create_server

from .core import Engine
from .report import png
from .server import create


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description="Argus Panoptes · 只读金融情报")
    p.add_argument("--port", type=int, default=17865)
    p.add_argument("--once", action="store_true", help="采集一次并生成本地简报，不推送")
    p.add_argument("--open", action="store_true", help="打开浏览器")
    opts = p.parse_args()
    engine = Engine()
    if opts.once:
        engine.loop(once=True)
        state = engine.state()
        dest = engine.path / "brief.png"
        dest.write_bytes(png(state))
        print(
            dest,
            "· 事件",
            len(state["events"]),
            "· 报价",
            len(state["quotes"]),
            "· 失败源",
            [k for k, d in state["status"].items() if not d["ok"]],
        )
        return
    url = f"http://127.0.0.1:{opts.port}/"
    server = create_server(create(engine), host="127.0.0.1", port=opts.port, threads=6)
    t = threading.Thread(target=engine.loop, daemon=True)
    t.start()
    print("Argus Panoptes  " + url, flush=True)
    if opts.open:
        webbrowser.open(url)
    try:
        server.run()
    finally:
        engine.stop.set()
        t.join(5)


if __name__ == "__main__":
    main()
