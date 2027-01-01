import json
from datetime import UTC

from flask import Flask, Response, abort, jsonify, request

from . import models, report, watch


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
            if op == "connect":
                channel = data.get("channel")
                if (
                    channel not in ("feishu", "wechat")
                    or not data.get(channel)
                    or data.get(channel) == "-"
                ):
                    return jsonify(error="请先粘贴接收地址或个人微信令牌"), 400
                if engine.settings.get("wecom"):
                    return jsonify(
                        error="已配置企业微信，请通过接入设置分别确认收件人"
                    ), 400
                values = {channel: data[channel], "auto": True}
                if channel == "feishu":
                    values["secret"] = data.get("secret") or "-"
                engine.configure(values)
                result = engine.send(True, only={channel})
                if not result:
                    return jsonify(message="已保存。当前有推送进行中，请稍后查看状态。")
                if not result[channel]["ok"]:
                    return jsonify(
                        error="已保存，但提交失败。请检查地址、签名、权限或实名认证。"
                    ), 400
                return jsonify(message="平台已接收首份简报。请在对应应用确认收件。")
            if op == "model":
                engine.configure_model(data)
                return jsonify(message="模型配置已保存")
            if op == "probe":
                cfg = engine.model
                if not cfg.get("provider"):
                    return jsonify(error="请先保存模型配置"), 400
                try:
                    models.review(
                        cfg,
                        dict(
                            title="模拟事件：市场休市一天",
                            category="接口测试",
                            market="模拟",
                        ),
                    )
                except Exception:
                    return jsonify(
                        error="测试未通过，请检查地址、密钥、模型名称及返回格式"
                    ), 400
                return jsonify(message="模型连通，已收到有效结构化回复")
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
                and op in ("watch", "save", "sync", "model", "connect")
                and not str(e).isascii()
                else "请检查代码和填写格式"
            )
            return jsonify(error=msg), 400

    return app
