"""MindTrace-Agent 本地 Web 服务（仅标准库，无第三方依赖）。

启动：python server.py  → http://127.0.0.1:8765
接口：
  GET  /                     演示页面
  GET  /api/problems         题库列表
  POST /api/run              执行一次诊断
  GET  /api/reviews          教师复核队列
  POST /api/reviews/decide   教师通过/驳回
  GET  /api/tasks/<id>       任务事件日志
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from agent import run_task, store
from agent.tools import load_problems

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
HOST = os.environ.get("MINDTRACE_HOST", "127.0.0.1")
PORT = int(os.environ.get("MINDTRACE_PORT", "8765"))


class Handler(BaseHTTPRequestHandler):
    server_version = "MindTrace/1.0"

    def log_message(self, fmt, *args):  # 精简访问日志，避免污染运行窗口
        print("  [http]", fmt % args)

    # ---------------- 工具方法 ----------------
    def _send(self, status: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 100_000:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    # ---------------- 路由 ----------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            html = (WEB_DIR / "index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8")
        elif path == "/api/problems":
            items = [
                {"id": p["id"], "title": p["title"], "steps": p["student_steps"]}
                for p in load_problems().values()
            ]
            self._json(200, {"items": items})
        elif path == "/api/reviews":
            self._json(200, {"items": store.list_reviews()})
        elif path.startswith("/api/tasks/"):
            task_id = path.rsplit("/", 1)[-1]
            events = store.load_events(task_id)
            self._json(200 if events else 404, {"task_id": task_id, "events": events})
        else:
            self._json(404, {"error": "NOT_FOUND"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/run":
            payload = self._read_json()
            strict = payload.get("strict", True)
            result = run_task(payload, strict=bool(strict))
            status = 200 if result["status"] in ("COMPLETED", "REVIEW_PENDING") else 422
            self._json(status, result)
        elif path == "/api/reviews/decide":
            payload = self._read_json()
            try:
                item = store.decide_review(
                    payload.get("review_id", ""),
                    payload.get("action", "approve"),
                    payload.get("teacher", ""),
                    payload.get("comment", ""),
                )
                self._json(200, item)
            except FileNotFoundError:
                self._json(404, {"error": "REVIEW_NOT_FOUND"})
        else:
            self._json(404, {"error": "NOT_FOUND"})


def main():
    store.ensure_dirs()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"MindTrace-Agent 已启动: http://{HOST}:{PORT}")
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
