"""持久化层：任务事件日志、复核队列。

设计原则
  * 每个任务一个 JSONL，逐阶段追加，崩溃后仍可追溯；
  * 复核项单独落盘，教师操作留下 reviewer 与时间戳；
  * 不记录任何账号、Token 或真实姓名（学生字段仅接受匿名编号）。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 测试时通过环境变量隔离数据目录，避免污染演示数据
DATA_DIR = Path(os.environ.get("MINDTRACE_DATA_DIR", ROOT / "data"))
RUNS_DIR = DATA_DIR / "runs"
REVIEWS_DIR = DATA_DIR / "reviews"


def ensure_dirs() -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    REVIEWS_DIR.mkdir(parents=True, exist_ok=True)


def new_task_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


def append_event(task_id: str, event: dict) -> None:
    ensure_dirs()
    event = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), **event}
    with (RUNS_DIR / f"{task_id}.jsonl").open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(event, ensure_ascii=False) + "\n")


def load_events(task_id: str) -> list:
    path = RUNS_DIR / f"{task_id}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save_review(item: dict) -> str:
    ensure_dirs()
    review_id = item.get("review_id") or "RV-" + uuid.uuid4().hex[:8]
    item["review_id"] = review_id
    item.setdefault("status", "pending")
    (REVIEWS_DIR / f"{review_id}.json").write_text(
        json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return review_id


def list_reviews(status: str | None = None) -> list:
    ensure_dirs()
    items = []
    for path in sorted(REVIEWS_DIR.glob("RV-*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        if status is None or item.get("status") == status:
            items.append(item)
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return items


def decide_review(review_id: str, action: str, teacher: str, comment: str = "") -> dict:
    path = REVIEWS_DIR / f"{review_id}.json"
    if not path.exists():
        raise FileNotFoundError(review_id)
    item = json.loads(path.read_text(encoding="utf-8"))
    item["status"] = "approved" if action == "approve" else "rejected"
    item["reviewer"] = teacher or "未署名教师"
    item["review_comment"] = comment
    item["reviewed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    path.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    append_event(item["task_id"], {"stage": "REVIEW_DECIDED", "detail": {"action": action, "reviewer": item["reviewer"]}})
    return item
