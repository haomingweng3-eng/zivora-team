"""Exercise the local shared API using two test clients. Never print credentials."""
import argparse
import json
import time
import uuid
from urllib.request import build_opener, ProxyHandler, Request

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--port", type=int, default=18876)
parser.add_argument("--send", action="store_true", help="Send two test turns using your configured model (may incur charges)")
args = parser.parse_args()
base = f"http://127.0.0.1:{args.port}/api/"
opener = build_opener(ProxyHandler({}))


def api(path, headers=None, data=None):
    body = None if data is None else json.dumps(data).encode()
    req = Request(base + path, body, {"Content-Type": "application/json", **(headers or {})})
    with opener.open(req, timeout=30) as reply:
        return json.load(reply)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def exchange(path, sender, receiver, text, **extra):
    payload = dict(text=text, client_message_id=str(uuid.uuid4()), **extra)
    receipt = api(path + "/messages", sender, payload)
    retry = api(path + "/messages", sender, payload)
    check(receipt["message_id"] == retry["message_id"], "Retry produced another message")
    for _ in range(90):
        state = api(path + "/status", receiver)
        if state["requests"]:
            raise RuntimeError("Unexpected interactive request")
        rows = api(path + "/messages", receiver)["messages"]
        positions = [i for i, m in enumerate(rows) if m["id"] == receipt["message_id"]]
        if state["activity"] == "idle" and len(positions) == 1:
            later = rows[positions[0]+1:]
            replies = [r["text"] for r in later if r["role"] == "assistant" and r.get("text")]
            if replies:
                print(payload["client_surface"], receipt["message_id"], replies[-1][:100])
                return replies[-1]
        time.sleep(1)
    raise RuntimeError("No synchronized answer within polling window")


def main():
    check(api("health")["ok"], "Backend unavailable")
    desk = {"Authorization": "Bearer " + api("auth/demo", data={})["token"]}
    phone = {}
    try:
        code = api("auth/handset-code", desk, {})["code"]
        token = api("auth/handset-claim", data={"code": code})["token"]
        phone.update({"Authorization": "Bearer " + token, "X-Zivora-Phone": uuid.uuid4().hex})
        chat = api("chats", desk, {"title": "双端联调 · " + uuid.uuid4().hex[:6]})
        path = "chats/" + chat["id"]
        task = api(path + "/phone", phone, {})["phone_task_id"]
        check(task and all(api(path + "/status", h)["phone_task_id"] == task for h in (desk, phone)),
              "Task identity mismatch")
        print("Shared chat and task OK", chat["id"], task)
        if args.send:
            exchange(path, phone, desk, "本次练习有七位参加者，每人18元。只回答总金额。",
                     client_surface="mobile", phone_task_id=task)
            answer = exchange(path, desk, phone, "人数改为五位，单价不变。只回答最新总额。",
                              client_surface="desktop")
            check("90" in answer or "九十" in answer, "Check context continuity")
    finally:
        for headers in (phone, desk):
            if headers:
                api("auth/logout", headers, {})


if __name__ == "__main__":
    main()
