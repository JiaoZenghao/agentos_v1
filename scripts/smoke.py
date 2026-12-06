#!/usr/bin/env python3
"""Exercise knowledge, vouchers and project collaboration through the running demo."""

import argparse
import re
import time
import uuid

import httpx


def wait_for(read, predicate):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        result = read()
        if predicate(result):
            return result
        if isinstance(result, dict) and result.get("status") == "failed":
            raise RuntimeError(result.get("error") or "job failed")
        time.sleep(0.4)
    raise TimeoutError(f"Timed out. Last response: {result}")


def smoke(client):
    def call(method, route, identity="alice", expected=200, headers=None, **kwargs):
        response = client.request(
            method,
            route,
            headers={"Authorization": f"Bearer dev-{identity}", **(headers or {})},
            **kwargs,
        )
        if response.status_code != expected:
            raise RuntimeError(
                f"{method} {route}: expected {expected}, got {response.status_code}: {response.text[:300]}"
            )
        return response

    case = uuid.uuid4().hex[:12]
    assert call("GET", "me").json()["user_id"] == "alice"
    content = f"采购条款 {case} 的签收期限为七个工作日。".encode()
    lib = call(
        "POST", "libraries", expected=201, json={"title": f"验收 {case}", "visibility": "private"}
    ).json()["id"]
    doc_id = call(
        "POST",
        "documents",
        expected=201,
        data={"knowledge_id": lib},
        files={"file": ("采购条款.txt", content, "text/plain")},
    ).json()["id"]

    def document():
        return next(
            x for x in call("GET", "documents", params={"knowledge_id": lib}).json() if x["id"] == doc_id
        )

    wait_for(document, lambda x: x["version"] == 1)
    original = f"documents/{doc_id}/versions/1/download"
    assert call("GET", original).content == content
    call("GET", original, "reviewer", expected=404)
    call("GET", original, "bob", expected=404)
    question = call(
        "POST",
        "questions",
        expected=202,
        json={"question": f"采购条款 {case} 的签收期限是多少？", "knowledge_id": lib},
    ).json()["id"]
    route = f"questions/{question}"
    result = wait_for(lambda: call("GET", route).json(), lambda x: x["status"] == "completed")
    assert "七个工作日" in result["answer"] and result["citations"], result
    call("GET", route, "bob", expected=404)
    stream = call("GET", route + "/events").text
    ids = [int(i) for i in re.findall(r"^id: (\d+)$", stream, re.M)]
    assert len(ids) >= 2 and ids == sorted(set(ids)) and "event: done" in stream, stream
    replay = call("GET", route + "/events", headers={"Last-Event-ID": str(ids[-2])}).text
    assert [int(i) for i in re.findall(r"^id: (\d+)$", replay, re.M)] == ids[-1:]
    print("PASS  私有知识库、原件授权、带引用回答、SSE 游标重连")

    fields = {
        "number": "INV-123",
        "supplier": "云端测试公司",
        "date": "2026-10-15",
        "amount": "120.00",
        "currency": "CNY",
    }
    text = "\n".join(f"{k}: {v}" for k, v in fields.items())
    upload = {
        "files": {"file": ("验收单据.txt", text.encode(), "text/plain")},
        "headers": {"Idempotency-Key": case},
    }
    item = call("POST", "vouchers", expected=202, **upload).json()["id"]
    assert call("POST", "vouchers", expected=202, **upload).json()["id"] == item
    route = f"vouchers/{item}"
    parsed = wait_for(lambda: call("GET", route).json(), lambda x: x["status"] == "review")
    assert parsed["fields"]["number"] == fields["number"], parsed
    call("GET", route, "bob", expected=404)
    fields["amount"] = "123.45"
    review = {"json": {"fields": fields}}
    call("POST", route + "/approve", expected=403, **review)
    for _ in range(2):
        assert call("POST", route + "/approve", "reviewer", **review).json()["status"] == "approved"
    assert call("GET", route + "/export").json()["fields"] == fields
    records = call("GET", "admin/audit", "admin").json()
    assert sum(row["action"] == "voucher.approve" and row["resource"] == item for row in records) == 1
    print("PASS  后台抽取、跨部门隔离、人工纠错、重复确认、导出与审计")

    project = call(
        "POST",
        "projects",
        expected=201,
        headers={"Idempotency-Key": case},
        json={"name": f"试点协作 {case}", "description": "核对验收记录"},
    ).json()
    project_route = f"projects/{project['id']}"
    task_args = {
        "headers": {"Idempotency-Key": case},
        "expected": 201,
        "json": {"title": "复核单据", "description": "确认审批和导出"},
    }
    task = call("POST", project_route + "/tasks", **task_args).json()
    assert call("POST", project_route + "/tasks", **task_args).json()["id"] == task["id"]
    assert call("GET", project_route, "reviewer").json()["tasks"][0]["id"] == task["id"]
    call("GET", project_route, "bob", expected=404)
    task_route = project_route + "/tasks/" + task["id"]
    claimed = call(
        "PATCH",
        task_route,
        "reviewer",
        json={"assignment": "claim", "status": "in_progress", "revision": task["revision"]},
    ).json()
    call("PATCH", task_route, expected=409, json={"assignment": "claim", "revision": task["revision"]})
    call("PATCH", task_route, expected=403, json={"status": "done", "revision": claimed["revision"]})
    done = call(
        "PATCH", task_route, "reviewer", json={"status": "done", "revision": claimed["revision"]}
    ).json()
    assert done["status"] == "done"
    assert call("GET", project_route).json()["tasks"][0]["assignee_id"] == "reviewer"
    print("PASS  项目与任务协作、重复提交、部门隔离、认领与状态更新")

    report = call(
        "POST", "experiments/analyze",
        files={"file": ("trial.csv", b"trial,voltage\na,2\nb,4\n", "text/csv")},
    )
    assert report.json()["columns"][1]["mean"] == 3
    publish = {
        "data": {"name": f"实验报告 {case}", "version": "1.0"},
        "files": {"file": ("report.json", report.content, "application/json")},
    }
    release = call("POST", "marketplace", "admin", expected=201, **publish).json()
    assert call("POST", "marketplace", "admin", **publish).json()["id"] == release["id"]
    call(
        "POST", "marketplace", "admin", expected=409, data=publish["data"],
        files={"file": ("report.json", b"changed", "application/json")},
    )
    path = f"marketplace/{release['id']}/download"
    assert call("GET", path).content == report.content
    call("GET", path, "bob", expected=404)
    movie = call("POST", "storyboards/render", json={"scenes": ["远景：列车进站", "近景：站牌"], "seconds_per_scene": 1})
    assert movie.headers["content-type"] == "video/mp4" and movie.content[4:8] == b"ftyp"
    print("PASS  实验分析、工作区发布与下载、跨租户隔离、分镜视频生成")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000/api/", help="demo API base URL")
    with httpx.Client(base_url=parser.parse_args().url, timeout=130, trust_env=False) as client:
        smoke(client)
