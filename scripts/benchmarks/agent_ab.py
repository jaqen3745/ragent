import hashlib
import http.client
import json
import queue
import re
import secrets
import subprocess
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

import fixtures
from cases import SINGLE, matches
from metrics import write_json
from runtime import jdk, server

CLI = urllib.request.build_opener(urllib.request.ProxyHandler({}))
AUTH = secrets.token_urlsafe(32)
PATHS = {
    "/compatible-mode/v1/chat/completions",
    "/compatible-mode/v1/embeddings",
    "/api/v1/services/rerank/text-rerank/text-rerank",
}


def usage(record, obj):
    u = obj.get("usage") or {}
    if u:
        record.update(
            tokens=u.get("total_tokens"),
            prompt=u.get("prompt_tokens"),
            output=u.get("completion_tokens"),
            cached=(u.get("prompt_tokens_details") or {}).get("cached_tokens"),
        )
    if obj.get("model"):
        record["response_model"] = obj["model"]


class Meter(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except ConnectionResetError:
            pass  # Idle keep-alive closed by the JVM.

    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path not in PATHS or self.headers.get("Authorization") != "Bearer " + AUTH:
            self.send_error(403)
            return
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        body = json.loads(raw)
        if body.get("model") not in self.models.values():
            self.send_error(400)
            return
        stream = body.get("stream", False)
        messages = body.get("messages", [])
        text = "\n".join(str(m.get("content", "")) for m in messages)
        tooltext = str(messages[-1].get("content", "")) if messages and messages[-1]["role"] == "tool" else ""
        if stream:
            kind = "main"
            body.setdefault("stream_options", {})["include_usage"] = True
            raw = json.dumps(body, ensure_ascii=False).encode()
        elif self.path.endswith("embeddings"):
            kind = "embed"
        elif self.path.endswith("text-rerank"):
            kind = "rerank"
        elif "<documents>" in text:
            kind = "synthesis"
        else:
            kind = "aux"
        record = {"kind": kind, "model": body["model"], "code": None, "tokens": None}
        if kind in ("main", "synthesis"):
            evidence = tooltext if stream else text
            record["sources"] = sorted(set(re.findall(r"<doc_name>([^<>\n]+)</doc_name>", evidence)))
            if stream:
                record["history_hash"] = hashlib.sha256(
                    json.dumps(messages, sort_keys=True, ensure_ascii=False).encode()
                ).hexdigest()
                record["messages"] = len(messages)
                record["reasoning"] = body.get("reasoning_effort", body.get("enable_thinking", "default"))
        self.calls.append(record)
        try:
            conn = self.connections.get_nowait()
        except queue.Empty:
            conn = fixtures.connection(self.box)
        start = time.perf_counter()
        try:
            conn.request(
                "POST",
                self.path,
                raw,
                {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + self.box.key,
                    "Accept-Encoding": "identity",
                },
            )
            response = conn.getresponse()
            record["code"] = response.status
            self.send_response(response.status)
            self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
            if stream and response.status == 200:
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                while line := response.readline():
                    if line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
                        try:
                            usage(record, json.loads(line[5:]))
                        except ValueError:
                            record["invalid_frame"] = True
                    self.wfile.write((f"{len(line):x}\r\n").encode() + line + b"\r\n")
                self.wfile.write(b"0\r\n\r\n")
            else:
                payload = response.read()
                if response.status == 200:
                    obj = json.loads(payload)
                    usage(record, obj)
                    if kind == "embed":
                        record["dimensions"] = len(obj["data"][0]["embedding"])
                    if kind == "rerank":
                        record["hits"] = len(obj["output"]["results"])
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            if conn.sock:
                self.connections.put(conn)
        except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError) as e:
            conn.close()
            record["exception"] = type(e).__name__
            if record["code"] is None:
                self.send_error(502)
            self.close_connection = True
        finally:
            record["ms"] = round((time.perf_counter() - start) * 1000, 3)


def config(box, db, index, ports, models):
    def candidate(name, model, **options):
        return dict(id="eval-" + name, provider="bailian", model=models[model], **options)

    chat = {
        "candidates": [
            candidate("rewrite", "intent"),
            candidate("intent", "intent", **{"supports-json-schema": True}),
            candidate("answer", "answer", **{"supports-thinking": True}),
        ],
        "default-tier": "standard",
        "deep-thinking-tier": "deep",
        "tiers": {
            "fast": {"candidates": ["eval-rewrite"], "timeout-ms": 5000},
            "standard": {"candidates": ["eval-intent"], "timeout-ms": 120000},
            "deep": {"candidates": ["eval-answer"], "timeout-ms": 180000},
        },
    }
    return {
        "server": {"address": "127.0.0.1", "port": 0},
        "unique-name": "-bench" + str(index),
        "spring": {
            "datasource": {
                "url": f"jdbc:postgresql://127.0.0.1:{box.port}/{db}",
                "username": "postgres",
                "password": box.password,
            },
            "data": {
                "redis": {
                    "host": "127.0.0.1",
                    "port": ports["redis"],
                    "password": box.password,
                    "database": index,
                }
            },
        },
        "rocketmq": {"name-server": f"127.0.0.1:{ports['mq']}"},
        "ragent": {"engine": {"type": "agent"}},
        "agent": {
            "chat": {"provider": "bailian", "model": models["answer"], "reasoning-effort": ""},
            "mcp": {"servers": []},
            "memory": {"long-term-enabled": False, "summary-enabled": False},
        },
        "rag": {
            "default": {"dimension": 1024},
            "query-rewrite": {"enabled": box.live},
            "storage": {
                "s3": {
                    "endpoint": f"http://127.0.0.1:{ports['s3']}",
                    "access-key": "benchmark",
                    "secret-key": box.password,
                },
                "kb-bucket": "bench-docs-" + str(index),
                "asset-bucket": "bench-assets-" + str(index),
            },
        },
        "ai": {
            "providers": {"bailian": {"url": f"http://127.0.0.1:{ports['meter']}", "api-key": AUTH}},
            "chat": chat,
            "embedding": {
                "default-model": "eval-embedding",
                "candidates": [candidate("embedding", "embedding", dimension=1024)],
            },
            "rerank": {"default-model": "eval-rerank", "candidates": [candidate("rerank", "rerank")]},
        },
    }


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def launch(box, rev, jar, app):
    log = box.out / (rev[:8] + ".log")
    with log.open("x") as out:
        proc = subprocess.Popen(
            [jdk("java"), "-Xmx650m", "-Duser.home=" + str(box.work / rev), "-jar", jar],
            env=dict(box.env, SPRING_APPLICATION_JSON=json.dumps(app)),
            cwd=box.work / rev,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    box.stack.callback(stop, proc)
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError(f"Server startup failed, see {log}")
        match = re.search(r"Tomcat started on port (\d+)", log.read_text(errors="replace"))
        if match:
            return rev[:8], int(match[1]), log
        time.sleep(1)
    raise TimeoutError(f"Server startup, see {log}")


def login(port, model):
    base = f"http://127.0.0.1:{port}/api/ragent"
    req = urllib.request.Request(
        base + "/auth/login",
        data=b'{"username":"admin","password":"admin"}',
        headers={"Content-Type": "application/json"},
    )
    for _ in range(55):
        try:
            with CLI.open(req, timeout=5) as r:
                token = json.load(r)["data"]["token"]
            meta = urllib.request.Request(base + "/agent/v1/meta", headers={"Authorization": token})
            with CLI.open(meta, timeout=4) as r:
                if json.load(r)["data"]["model"] != model:
                    raise ValueError("Unexpected main model")
            return token
        except OSError:
            time.sleep(1)
    raise TimeoutError("login")


def ask(spec, index, question, token, session=None):
    Meter.calls = calls = []
    version, port, log = spec
    params = {"question": question}
    if session:
        params["conversationId"] = session
    url = f"http://127.0.0.1:{port}/api/ragent/agent/v1/chat?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": token, "Accept": "text/event-stream"})
    offset = log.stat().st_size
    events = []
    tools = []
    event = status = error = cid = None
    done = False
    start = time.perf_counter_ns()
    try:
        with CLI.open(req, timeout=160) as r:
            if r.headers.get_content_type() != "text/event-stream":
                raise ValueError("unexpected format")
            for line in r:
                ms = (time.perf_counter_ns() - start) / 1e6
                if line.startswith(b"event:"):
                    event = line[6:].strip().decode()
                    if event == "done":
                        done = True
                if not line.startswith(b"data:") or event not in (
                    "message",
                    "block",
                    "finish",
                    "meta",
                    "cancel",
                    "confirm",
                ):
                    continue
                item = json.loads(line[5:])
                if event == "meta":
                    cid = item["conversationId"]
                if event == "block" and item.get("kind") == "tool" and item.get("name") == "search_knowledge":
                    tools.append((ms, item.get("status")))
                if event == "message" and item.get("type") == "answer" and item.get("delta"):
                    events.append((ms, item["delta"]))
                if event == "message" and item.get("type") == "error":
                    error = "message_error"
                if event == "finish":
                    status = item["messageStatus"]
                if event in ("cancel", "confirm"):
                    error = event
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as e:
        error = type(e).__name__
    total = (time.perf_counter_ns() - start) / 1e6
    with log.open("rb") as f:
        f.seek(offset)
        notices = f.read().decode(errors="replace")
    warn = [l for l in notices.splitlines() if (" WARN " in l or " ERROR " in l)]
    degraded = any(re.search("降级|失败|超时|回退|异常|空转|错误|fallback|failed| ERROR ", l) for l in warn)
    timed_out = error == "TimeoutError" or any("超时" in l or "timeout" in l.lower() for l in warn)
    finish_tool = max((ms for ms, state in tools if state == "done"), default=0)
    visible = [ms for ms, delta in events if delta.strip()]
    first = next((t for t in visible if t > finish_tool), None)
    answer = "".join(t for ms, t in events if ms > finish_tool)
    sources = sorted({source for call in calls for source in call.get("sources", [])})
    record = {
        "arm": "AB"[index],
        "version": version,
        "first_ms": first,
        "visible_ms": visible[0] if visible else None,
        "opening": bool(tools and visible and visible[0] < tools[0][0]),
        "total_ms": total,
        "tool_done_ms": finish_tool,
        "status": status,
        "done": done,
        "error": error,
        "timeout": timed_out,
        "tools": tools,
        "source": sources,
        "calls": calls,
        "degraded": degraded or any(c.get("code") != 200 or c.get("exception") for c in calls),
        "failed": bool(error or not done or status != "NORMAL" or not answer.strip()),
        "warn_count": len(warn),
        "answer_hash": hashlib.sha256(answer.encode()).hexdigest(),
    }
    return record, answer, cid


def copy_history(sql, source, target, session):
    if not re.fullmatch(r"[0-9]{10,20}", session):
        raise ValueError("Invalid session")
    tables = {
        "t_agent_conversation": "conversation_id",
        "t_agent_message": "conversation_id",
        "t_agent_state": "session_id",
    }
    script = ["BEGIN;"]
    for table, col in tables.items():
        data = sql(source, f"COPY (SELECT * FROM {table} WHERE {col}='{session}') TO STDOUT;")
        if not data:
            raise ValueError("Missing history in " + table)
        script.extend([f"COPY {table} FROM STDIN;", data, r"\."])
    sql(target, "\n".join(script + ["COMMIT;"]))
    query = f"select md5(payload::text) from t_agent_state where session_id='{session}' order by state_key;"
    if sql(source, query) != sql(target, query):
        raise ValueError("Different session state")


def run(box, servers, databases, tokens, mode, questions, facts, followups):
    path = box.out / ("agent-" + mode + ".jsonl")
    jobs = [(f"Q{n:03}", None, questions[n]["question"], n) for n in SINGLE if n in facts]
    jobs += [(f"M{i:02}", *item) for i, item in enumerate(followups, 1)]
    if mode == "pilot" and box.live:
        jobs = [jobs[0], jobs[33], jobs[40]]
    if mode == "measured" and box.live:
        jobs = [("W1", None, questions[8]["question"], 8), ("W2", None, questions[83]["question"], 83)] + jobs
    with path.open("x") as out:
        for i, (label, history, question, number) in enumerate(jobs):
            cid = None
            if history:
                seed = i % 2
                prep, _, cid = ask(
                    servers[seed], seed, history + " 请只回复“好的”，先不用查询。", tokens[seed]
                )
                if prep["failed"] or not cid:
                    raise RuntimeError("history setup failed " + label)
                copy_history(box.sql, databases[seed], databases[1 - seed], cid)
            for idx in [i % 2, 1 - i % 2]:
                r, answer, _ = ask(servers[idx], idx, question, tokens[idx], cid)
                r.update(
                    id=label,
                    number=number,
                    kind="followup" if history else "single",
                    expected_source=all(ref in r["source"] for ref in questions[number]["ref"]),
                    fact_match=matches(answer, facts[number]),
                )
                print(json.dumps(r, ensure_ascii=False), file=out, flush=True)
                print(
                    label,
                    r["arm"],
                    r["status"],
                    r["first_ms"],
                    r["total_ms"],
                    r["expected_source"],
                    r["fact_match"],
                    [(c["kind"], c.get("code"), c.get("tokens")) for c in r["calls"]],
                    flush=True,
                )
                if any(c["code"] in (401, 403) for c in r["calls"]):
                    raise RuntimeError("auth error")
                if mode == "pilot" and (
                    r["failed"]
                    or r["degraded"]
                    or not r["expected_source"]
                    or not r["tool_done_ms"]
                    or not all(c["tokens"] is not None for c in r["calls"])
                ):
                    raise RuntimeError("pilot error")


def execute(box, revisions, jars, models, sample):
    docs, nodes, questions, facts, followups = sample
    databases = ["beforettft", "afterttft"]
    for rev, db in zip(revisions, databases):
        box.database(db, rev)
    persona = box.sql(
        "afterttft", "select content from t_agent_prompt where slot_key='AGENT_MAIN' and deleted=0 limit 1;"
    )
    if not persona:
        raise ValueError("Empty Agent prompt")
    fixtures.embed(box, docs, models["embedding"])
    hashes = [fixtures.seed(box, db, docs, nodes, persona) for db in databases]
    if hashes[0] != hashes[1]:
        raise ValueError("Mismatched Agent snapshots")
    write_json(box.out / "agent-snapshots.json", dict(zip(databases, hashes)))
    Meter.box = box
    Meter.models = models
    Meter.connections = queue.LifoQueue()
    Meter.calls = []
    ports = {"meter": box.stack.enter_context(server(Meter))}
    _, ports["redis"] = box.container("redis:7-alpine", 6379, "redis-server", "--requirepass", box.password)
    _, ports["s3"] = box.container(
        "rustfs/rustfs:latest",
        9000,
        env={"RUSTFS_ACCESS_KEY": "benchmark", "RUSTFS_SECRET_KEY": box.password},
    )
    _, ports["mq"] = box.container(
        "apache/rocketmq:5.2.0",
        9876,
        "sh",
        "mqnamesrv",
        options=["--platform", "linux/amd64"],
        env={"JAVA_OPT_EXT": "-Xms128m -Xmx256m -Xmn64m"},
    )
    servers = [
        launch(box, rev, jars[rev], config(box, db, i, ports, models))
        for i, (rev, db) in enumerate(zip(revisions, databases), 1)
    ]
    tokens = [login(port, models["answer"]) for _, port, _ in servers]
    if box.live:
        run(box, servers, databases, tokens, "pilot", questions, facts, followups)
    run(box, servers, databases, tokens, "measured", questions, facts, followups)
