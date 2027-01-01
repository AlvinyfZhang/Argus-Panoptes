import json
from datetime import UTC

from flask import Flask, Response, abort, jsonify, request

from . import report, watch


def create(engine):
    app = Flask(__name__, static_url_path="/static")
    app.config.update(
        MAX_CONTENT_LENGTH=512000, TRUSTED_HOSTS=["localhost", "127.0.0.1"]
    )
    app.json.ensure_ascii = False

    @app.before_request
    def guard():
        if request.method == "POST":
            if (
                not request.is_json
                or request.headers.get("X-Argus") != "local"
                or request.headers.get("Origin", request.host_url.rstrip("/"))
                != request.host_url.rstrip("/")
            ):
                abort(403)

    @app.after_request
    def headers(resp):
        resp.headers.update(
            {
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            }
        )
        return resp

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/state")
    def state():
        return jsonify(engine.state())

    @app.get("/brief.png")
    def image():
        return Response(
            report.png(engine.state()),
            mimetype="image/png",
            headers={"Content-Disposition": "inline; filename=argus.png"},
        )

    @app.get("/events.json")
    def events():
        from datetime import datetime

        items = engine.state()["events"]
        for item in items:
            item["publishedAt"] = datetime.fromtimestamp(item["ts"], UTC).isoformat()
            item["sourceUrl"] = item["url"]
            item["sourceName"] = item["source"]
        return Response(
            json.dumps(items, ensure_ascii=False, indent=2),
            mimetype="application/json",
            headers={"Content-Disposition": "attachment; filename=events.json"},
        )

    @app.post("/api/<op>")
    def action(op):
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400)
        origin = data.get("origin", "manual")
        try:
            if op == "save":
                engine.configure(data)
                return jsonify(message="已保存到本机")
            if op == "watch":
                items = watch.parse(origin, data.get("items", ""))
                engine.update(origin, items)
                return jsonify(message=f"已合并 {len(items)} 项")
            if op == "remove":
                with engine.lock:
                    s = watch.symbol(data["symbol"])
                    engine.update(
                        origin, [a for a in engine.lists[origin] if a != s], True
                    )
                return jsonify(message="已移除")
            if op == "sync":
                if origin not in watch.BROKERS or not engine.settings.get(
                    origin + "_url"
                ):
                    return jsonify(
                        error="尚未配置该渠道的只读自选接口，可先导入文件"
                    ), 400
                try:
                    items = watch.sync(origin, engine.settings)
                except Exception:
                    return jsonify(
                        error="同步失败，请检查只读桥、授权及返回格式。保留原列表。"
                    ), 400
                engine.update(origin, items, True)
                return jsonify(message=f"已同步 {len(items)} 个自选")
            if op == "send":
                results = engine.send(True)
                if not results:
                    return jsonify(error="尚未配置推送渠道或已有推送进行中"), 400
                return jsonify(
                    message=" · ".join(
                        k + (" 已提交" if v["ok"] else " 提交失败")
                        for k, v in results.items()
                    )
                )
            abort(404)
        except (ValueError, KeyError, TypeError) as e:
            msg = (
                str(e)
                if type(e) == ValueError
                and op in ("watch", "save", "sync")
                and not str(e).isascii()
                else "请检查代码和填写格式"
            )
            return jsonify(error=msg), 400

    return app
