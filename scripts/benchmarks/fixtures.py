"""External experiment inputs, isolated pgvector snapshots and offline model replay."""

import http.client
import json
import math
from collections import Counter
from http.server import BaseHTTPRequestHandler

import cases
from metrics import read_rows

COLLECTIONS = {"FIN": "db_finance", "LAW": "db_law", "MED": "db_medical"}


def fixed_questions(data):
    if (data / "inputs.json").exists():
        return json.loads((data / "inputs.json").read_text())
    questions = {r["id"]: r for r in read_rows(data / "dragonball-questions.jsonl")}
    queries = []
    for row in json.loads((data / "raw-s8r.json").read_text())["results"]:
        run = row["runs"][0]
        subs = run.get("subIntents") or []
        if len(subs) < 2:
            continue
        item = questions[row["id"]]
        queries.append(
            {
                "id": row["id"],
                "subs": subs,
                "leaves": run["intentLeafIds"],
                "refs": item["ref"],
                "unanswerable": item["type"] == "没答案",
            }
        )
    if len({questions[q["id"]]["question"] for q in queries}) != 298:
        raise ValueError("Expected 298 distinct question texts")
    return queries


def load(tasks, data):
    samples = {}
    if "retrieval" in tasks or "transaction" in tasks:
        if data:
            rows = read_rows(data / "corpus.jsonl")
            counts = Counter(row["doc"] for row in rows)
            if (
                len(rows) != 337
                or len(counts) != 108
                or set(counts.values()) != set(range(1, 8))
                or len({(r["doc"], r["index"]) for r in rows}) != 337
                or any(not r["content"].strip() or r["doc"][:3] not in COLLECTIONS for r in rows)
            ):
                raise ValueError("Expected 337 chunks across 108 DragonBall documents")
        else:
            rows = [
                {"doc": code, "index": i, "content": f"fixture {code} {i}"}
                for code, size in zip(COLLECTIONS, [1, 2, 5])
                for i in range(size)
            ]
        samples["corpus"] = rows
    if "retrieval" in tasks:
        if data:
            queries = fixed_questions(data)
            if (
                Counter(len(q["subs"]) for q in queries) != {2: 269, 3: 5, 4: 24}
                or len({q["id"] for q in queries}) != 298
                or sum(q["unanswerable"] for q in queries) != 10
            ):
                raise ValueError("Expected original 298 fixed compound questions")
            for q in queries:
                if (
                    len(q["subs"]) != len(q["leaves"])
                    or len(q["subs"]) != len(set(q["subs"]))
                    or any(not s.strip() for s in q["subs"])
                    or any(leaf not in (None, "DB_FIN", "DB_LAW", "DB_MED") for leaf in q["leaves"])
                    or (not q["unanswerable"] and (not q["refs"] or not set(q["refs"]) <= counts.keys()))
                ):
                    raise ValueError("Invalid subquestions or sources: " + q["id"])
        else:
            queries = [
                {
                    "id": str(n),
                    "subs": list(COLLECTIONS)[:n],
                    "leaves": ["DB_FIN", "DB_MED", None][:n],
                    "refs": ["FIN"],
                    "unanswerable": False,
                }
                for n in (2, 3)
            ]
        samples["questions"] = queries
    if "agent" in tasks:
        if data:
            docs = json.loads((data / "docs.json").read_text())
            intents = (
                json.loads((data / "intents.json").read_text())
                if (data / "intents.json").exists()
                else cases.literal(data / "setup.py", "INTENTS")
            )
            questions, facts, followups = cases.load(data)
            if (
                len(docs) != 15
                or len({d["source"] for d in docs}) != 9
                or len(intents) != 10
                or len({d["collection_name"] for d in docs}) != 4
                or not all(set(questions[i]["ref"]) <= {d["source"] for d in docs} for i in facts)
            ):
                raise ValueError("Expected original 4 collections, 9 documents, 15 chunks and 10 intents")
        else:
            docs = [
                {
                    "id": "1",
                    "doc_id": "1",
                    "source": "fixture",
                    "collection_name": "bench",
                    "chunk_index": 0,
                    "content": "bench-ok",
                    "embedding_text": "bench-ok",
                }
            ]
            intents = []
            questions = {1: {"question": "Find the fixture value", "ref": ["fixture"]}}
            facts = {1: "bench-ok"}
            followups = [("fixture context", "What was the fixture value?", 1)]
        nodes = [
            {
                "id": str(i + 1),
                "code": c,
                "name": n,
                "level": l,
                "parent": p,
                "collections": [k] if k else [],
                "description": d,
                "examples": json.dumps(e, ensure_ascii=False),
            }
            for i, (c, n, l, p, k, d, e) in enumerate(intents)
        ]
        samples["agent"] = (docs, nodes, questions, facts, followups)
    return samples


def documents(rows):
    ids = {name: str(i) for i, name in enumerate(sorted({r["doc"] for r in rows}), 1)}
    result = []
    for row in sorted(rows, key=lambda r: (r["doc"], r["index"])):
        name = row["doc"]
        result.append(
            {
                "id": str(len(result) + 1),
                "doc_id": ids[name],
                "source": name,
                "collection_name": COLLECTIONS[name[:3]],
                "chunk_index": row["index"],
                "content": row["content"],
                "embedding_text": row["content"],
            }
        )
    return result


def connection(box):
    if box.live:
        return http.client.HTTPSConnection("dashscope.aliyuncs.com", timeout=120)
    return http.client.HTTPConnection("127.0.0.1", box.mock, timeout=10)


def embed(box, rows, model):
    conn = connection(box)
    try:
        for pos in range(0, len(rows), 8):
            batch = rows[pos : pos + 8]
            body = {
                "input": [r["embedding_text"] for r in batch],
                "model": model,
                "dimensions": 1024,
                "encoding_format": "float",
            }
            conn.request(
                "POST",
                "/compatible-mode/v1/embeddings",
                json.dumps(body),
                {"Content-Type": "application/json", "Authorization": "Bearer " + box.key},
            )
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Embedding HTTP {response.status}")
            vectors = sorted(json.load(response)["data"], key=lambda v: v["index"])
            for i, (r, v) in enumerate(zip(batch, vectors, strict=True)):
                if (
                    v["index"] != i
                    or len(v["embedding"]) != 1024
                    or not all(map(math.isfinite, v["embedding"]))
                ):
                    raise ValueError("Invalid embedding")
                r["vec"] = json.dumps(v["embedding"])
    finally:
        conn.close()


def quote(text):
    if "$fixture$" in text:
        raise ValueError("Reserved SQL delimiter in fixture")
    return "$fixture$" + text + "$fixture$"


def seed(box, db, rows, nodes=None, persona=None):
    extra = ""
    if nodes is not None:
        extra = f"""
            INSERT INTO t_intent_node(id,intent_code,name,level,parent_code,collection_names,description,examples)
            SELECT id,code,name,level,parent,collections,description,examples FROM json_to_recordset({quote(json.dumps(nodes))}::json)
              AS n(id text,code text,name text,level int,parent text,collections jsonb,description text,examples text);
            UPDATE t_agent_prompt SET content={quote(persona)} WHERE slot_key='AGENT_MAIN';
        """
    order = "id::int" if nodes is None else "id"
    box.sql(
        db,
        f"""BEGIN;
        CREATE TEMP TABLE snap AS SELECT * FROM json_to_recordset({quote(json.dumps(rows))}::json)
          AS r(id text,doc_id text,source text,collection_name text,chunk_index int,content text,embedding_text text,vec text);
        INSERT INTO t_knowledge_base(id,name,embedding_model,collection_name,created_by)
        SELECT DISTINCT collection_name,collection_name,'eval-embedding',collection_name,'bench' FROM snap;
        INSERT INTO t_knowledge_document(id,kb_id,doc_name,chunk_count,file_url,file_type,status,created_by)
        SELECT doc_id,collection_name,source,count(*),'fixture','md','success','bench' FROM snap GROUP BY 1,2,3;
        INSERT INTO t_knowledge_chunk(id,kb_id,doc_id,chunk_index,content,embedding_text,created_by)
        SELECT id,collection_name,doc_id,chunk_index,content,embedding_text,'bench' FROM snap;
        INSERT INTO t_knowledge_vector(id,collection_name,content,metadata,embedding)
        SELECT id,collection_name,content,jsonb_build_object('doc_id',doc_id,'chunk_index',chunk_index),vec::vector FROM snap ORDER BY {order};
        {extra}
        COMMIT;
        ANALYZE;""",
    )
    digest = box.sql(
        db,
        """select count(*),min(vector_dims(embedding)),md5(string_agg(id||collection_name||content||embedding::text,'' order by id)) from t_knowledge_vector;
        select count(*) from t_intent_node;
        select md5(string_agg(slot_key||content,'' order by slot_key)) from t_agent_prompt where slot_key<>'KNOWLEDGE_TOOL_DESCRIPTION';""",
    )
    if not digest.startswith(f"{len(rows)}|1024|") or int(digest.splitlines()[1]) != len(nodes or []):
        raise ValueError("Snapshot import failed")
    print(db, digest, flush=True)
    return digest


class Replay(BaseHTTPRequestHandler):
    """Synthetic responses exercise the original HTTP, SSE and knowledge tool protocols."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if self.path.endswith("/embeddings"):
            items = body["input"]
            size = len(items) if isinstance(items, list) else 1
            obj = {"data": [{"index": i, "embedding": [1.0] + [0.0] * 1023} for i in range(size)]}
        elif self.path.endswith("/text-rerank"):
            docs = body["input"]["documents"][: body["parameters"]["top_n"]]
            obj = {
                "output": {
                    "results": [
                        {"index": i, "relevance_score": 0.99, "document": {"text": d}}
                        for i, d in enumerate(docs)
                    ]
                }
            }
        elif body.get("stream"):
            messages = body["messages"]
            if messages[-1]["role"] == "tool" or "先不用查询" in str(messages[-1]["content"]):
                delta = {"role": "assistant", "content": "bench-ok"}
                finish = "stop"
            else:
                tool = {"name": "search_knowledge", "arguments": json.dumps({"query": "fixture"})}
                delta = {
                    "role": "assistant",
                    "tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": tool}],
                }
                finish = "tool_calls"
            frames = []
            for part, reason in [(delta, None), ({}, finish)]:
                frame = {
                    "id": "fixture",
                    "object": "chat.completion.chunk",
                    "model": body["model"],
                    "created": 1700000000,
                    "choices": [{"index": 0, "delta": part, "finish_reason": reason}],
                    "usage": usage,
                }
                frames.append("data: " + json.dumps(frame) + "\n\n")
            self.respond("text/event-stream", ("".join(frames) + "data: [DONE]\n\n").encode())
            return
        else:
            msg = {"role": "assistant", "content": "bench-ok"}
            obj = {
                "id": "answer",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
            }
        self.respond("application/json", json.dumps(dict(obj, usage=usage)).encode())

    def respond(self, kind, payload):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def verify(task, report):
    for arm in "AB":
        if task == "retrieval":
            r = report["all"][arm]
            good = (
                r["allRefs"] == 2
                and not r["failure"]
                and not r["degraded"]
                and r["embedHTTP"] == r["rankHTTP"] == 5
            )
        elif task == "transaction":
            r = report["all"]
            good = r[arm]["valid"] == 6 and not r["mismatches"] and not r["content_mismatches"]
        else:
            for group in ("single", "followup"):
                r = report[group][arm]
                if (
                    r["retrieved"] != 1
                    or r["source"] != 1
                    or r["facts"] != 1
                    or r["failed"]
                    or r["degraded"]
                    or r["calls"]["synthesis"] != int(arm == "A")
                    or r["main_calls"] != 2
                    or r["missing_usage"]
                    or report[group]["initial_history_differences"]
                ):
                    raise RuntimeError(f"Agent replay failed: {group} {arm}")
            continue
        if not good:
            raise RuntimeError(f"{task} replay failed: {arm}")
