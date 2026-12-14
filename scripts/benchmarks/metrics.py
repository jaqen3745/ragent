"""Recompute metrics using only the recorded observations. Never call a model here."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from math import ceil, isfinite
from statistics import mean


def read_rows(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def write_json(path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def stats(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return {"n": 0}
    if any(not isfinite(v) or v < 0 for v in values):
        raise ValueError("Invalid observation")
    n = len(values)
    return {"n": n, "mean": mean(values), "p50": values[ceil(0.5 * n) - 1], "p95": values[ceil(0.95 * n) - 1]}


def reduction(a, b):
    return {k: 100 * (1 - b[k] / a[k]) for k in ("mean", "p50", "p95") if a.get(k) and b.get(k) is not None}


def paired(rows, field):
    pairs = defaultdict(dict)
    for row in rows:
        key = (row[field], row.get("round", 0))
        arm = row["arm"]
        if arm not in ("A", "B") or arm in pairs[key]:
            raise ValueError(f"Duplicate or invalid arm for {key}")
        pairs[key][arm] = row
    if not pairs:
        raise ValueError("No measured observations")
    for key, arms in pairs.items():
        if len(arms) != 2:
            raise ValueError(f"Incomplete pair {key}")
        a, b = arms["A"], arms["B"]
        if (field == "doc" or "round" in a) and {a["order"], b["order"]} != {1, 2}:
            raise ValueError(f"Invalid order for {key}")
        for attr in ("count", "blocks", "kind", "number", "answerable"):
            if a.get(attr) != b.get(attr):
                raise ValueError(f"Different {attr} in pair {key}")
    return [(arms["A"], arms["B"]) for arms in pairs.values()]


def measured(rows, key, repeats):
    if any(row["phase"] not in ("measured", "warmup", "pilot") for row in rows):
        raise ValueError("Unknown phase")
    pairs = paired([r for r in rows if r["phase"] == "measured"], key)
    order = defaultdict(dict)
    for a, b in pairs:
        order[a[key]][a["round"]] = a["order"]
    for label, rounds in order.items():
        if set(rounds) != set(range(repeats)) or any(rounds[i] == rounds[i - 1] for i in range(1, repeats)):
            raise ValueError(f"Missing round or repeated order for {label}")
    return pairs


def retrieval(rows, out, smoke):
    pairs = measured(rows, "id", 1 if smoke else 5)
    warm = Counter((r["arm"], min(r["count"], 3)) for r in rows if r["phase"] == "warmup")
    if warm and warm != {(arm, n): 1 if smoke else 20 for arm in "AB" for n in (2, 3)}:
        raise ValueError("Incomplete retrieval warmup")
    if not smoke and Counter(a["count"] for a, b in pairs) != {2: 1345, 3: 25, 4: 120}:
        raise ValueError("Expected 298 questions x 5 pairs")

    def arm(items):
        times = stats(r["nanos"] / 1e6 for r in items)
        sequences = defaultdict(set)
        for r in items:
            sequences[r["id"]].add(tuple(r["chunks"]))
        counts = (
            "embeddings",
            "queries",
            "reranks",
            "answerable",
            "allRefs",
            "timeout",
            "failure",
            "degraded",
            "gateEmpty",
            "empty",
            "embedHTTP",
            "rankHTTP",
            "httpErrors",
        )
        return dict(
            n=len(items),
            p50_ms=times["p50"],
            p95_ms=times["p95"],
            miss_ids=sorted({r["id"] for r in items if r["answerable"] and not r["allRefs"]}),
            degraded_empty=sum(r["degraded"] and r["empty"] for r in items),
            unanswerable_nonempty=sum(not r["answerable"] and not r["empty"] for r in items),
            within_arm_changed=sum(len(s) > 1 for s in sequences.values()),
            **{k: sum(r[k] for r in items) for k in counts},
        )

    def compare(group):
        left, right = map(arm, zip(*group))
        full = [(a, b) for a, b in group if len(a["chunks"]) == len(b["chunks"]) == 10 * a["count"]]
        return dict(
            questions=len({a["id"] for a, b in group}),
            A=left,
            B=right,
            AB=sum(a["order"] == 1 for a, b in group),
            top1_comparable=len(full),
            top1_differences=sum(a["chunks"][::10] != b["chunks"][::10] for a, b in full),
            ordered_differences=sum(a["chunks"] != b["chunks"] for a, b in group),
            set_differences=sum(set(a["chunks"]) != set(b["chunks"]) for a, b in group),
            hit_differences=sum(a["allRefs"] != b["allRefs"] for a, b in group),
            **{
                key + "_reduction_pct": round(100 * (1 - right[key] / left[key]), 4)
                for key in ("p50_ms", "p95_ms")
            },
        )

    with (out / "differences.jsonl").open("x", encoding="utf-8") as f:
        for a, b in pairs:
            if a["chunks"] != b["chunks"] or a["allRefs"] != b["allRefs"]:
                print(
                    json.dumps(
                        {
                            "id": a["id"],
                            "round": a["round"],
                            "ordered": a["chunks"] != b["chunks"],
                            "set_diff": set(a["chunks"]) != set(b["chunks"]),
                            "coverage_diff": a["allRefs"] != b["allRefs"],
                            "top1_diff": (a["chunks"][::10] != b["chunks"][::10])
                            if len(a["chunks"]) == len(b["chunks"]) == 10 * a["count"]
                            else None,
                        }
                    ),
                    file=f,
                )
    return {
        "all": compare(pairs),
        "two": compare([p for p in pairs if p[0]["count"] == 2]),
        "three_plus": compare([p for p in pairs if p[0]["count"] >= 3]),
    }


def transactions(rows, smoke):
    pairs = measured(rows, "doc", 2)
    if not smoke and len(pairs) != 216:
        raise ValueError("Expected 108 documents x 2 pairs")
    if any(not 1 <= a["blocks"] <= 7 for a, b in pairs):
        raise ValueError("Invalid chunk count")
    warm = Counter(
        (r["arm"], 1 if r["blocks"] == 1 else 2 if r["blocks"] <= 4 else 5)
        for r in rows
        if r["phase"] == "warmup"
    )
    if warm and warm != {(arm, n): 1 if smoke else 5 for arm in "AB" for n in (1, 2, 5)}:
        raise ValueError("Incomplete transaction warmup")
    xids = [r["xid"] for r in rows if r["xid"]]
    if len(set(xids)) != len(xids):
        raise ValueError("Duplicate physical transaction id")

    def arm(items):
        valid = [
            r
            for r in items
            if not r["error"]
            and r["sameTransaction"]
            and r["heldMs"] > 0
            and r["xid"]
            and r["digest"]
            and r["contentDigest"]
            and r["blocks"] == r["relational"] == r["vectors"] == r["retired"]
        ]
        return dict(
            attempts=len(items),
            valid=len(valid),
            errors=len(items) - len(valid),
            rows_per_table=sum(r["blocks"] for r in valid),
            **{k: sum(r[k] for r in items) for k in ("requests", "timeouts", "httpErrors")},
            **{k: stats(r[k] for r in valid) for k in ("heldMs", "totalMs")},
        )

    def compare(group):
        a, b = map(arm, zip(*group))
        return {
            "docs": len({r["doc"] for r, s in group}),
            "pairs": len(group),
            "A": a,
            "B": b,
            "mismatches": sum(r["digest"] != s["digest"] for r, s in group),
            "content_mismatches": sum(r["contentDigest"] != s["contentDigest"] for r, s in group),
            "reductionPct": {k: reduction(a[k], b[k]) for k in ("heldMs", "totalMs")},
        }

    return {
        "all": compare(pairs),
        "1": compare([p for p in pairs if p[0]["blocks"] == 1]),
        "2-4": compare([p for p in pairs if 2 <= p[0]["blocks"] <= 4]),
        "5-7": compare([p for p in pairs if 5 <= p[0]["blocks"] <= 7]),
    }


def agent_arm(rows):
    calls = [c for r in rows for c in r["calls"]]
    kinds = Counter(c["kind"] for c in calls)
    result = dict(
        n=len(rows),
        calls=kinds,
        models=Counter(c["model"] for c in calls),
        http_non200=sum(c["code"] != 200 for c in calls),
        missing_usage=sum(c["tokens"] is None for c in calls),
        retrieved=sum(bool(r["tool_done_ms"]) for r in rows),
        source=sum(r["expected_source"] for r in rows),
        facts=sum(r["fact_match"] for r in rows),
        missed_fact=[r["id"] for r in rows if not r["fact_match"]],
        missed_source=[r["id"] for r in rows if not r["expected_source"]],
        **{k: sum(r[k] for r in rows) for k in ("failed", "timeout", "degraded", "opening")},
    )
    for key in ("visible_ms", "first_ms", "total_ms"):
        result[key] = stats(r[key] for r in rows if not r["failed"])
    for key, types in [("main", {"main"}), ("llm", {"main", "aux", "synthesis"}), ("all", set(kinds))]:
        batches = [[c for c in r["calls"] if c["kind"] in types] for r in rows]
        result[key + "_calls"] = sum(map(len, batches))
        for field in ("tokens", "prompt", "output"):
            if key == "all" and field == "output":
                continue
            values = [
                sum(c[field] for c in batch)
                for batch in batches
                if batch and all(c.get(field) is not None for c in batch)
            ]
            result[key + "_" + field] = {**stats(values), "sum": sum(values)}
    return result


def agent(rows, smoke, answers, facts):
    from cases import FOLLOWUPS, SINGLE, matches

    pairs = paired([r for r in rows if not r["id"].startswith("W")], "id")
    expected = {f"Q{i:03}": i for i in SINGLE} | {f"M{i:02}": v for i, v in enumerate(FOLLOWUPS, 1)}
    if not smoke and {a["id"]: a["number"] for a, b in pairs} != expected:
        raise ValueError("Expected the original 40 single and 8 follow-up case IDs")
    for a, b in pairs:
        if (a["version"], b["version"]) != ("03c0d160", "6a485f4a"):
            raise ValueError("Unexpected Agent revisions")
        for r in (a, b):
            if r["kind"] != ("followup" if r["id"].startswith("M") else "single"):
                raise ValueError("Unexpected Agent group")
            for c in r["calls"]:
                if c.get("dimensions", 1024) != 1024 or c["model"] != c.get("response_model", c["model"]):
                    raise ValueError("Unexpected model or dimensions")
            if answers is not None:
                answer = answers[r["id"], r["arm"]]
                if hashlib.sha256(answer.encode()).hexdigest() != r["answer_hash"]:
                    raise ValueError("Answer checksum mismatch: " + r["id"])
                if facts and matches(answer, facts[r["number"]]) != r["fact_match"]:
                    raise ValueError("Fact flag mismatch: " + r["id"])

    def compare(group):
        left = agent_arm([p[0] for p in group])
        right = agent_arm([p[1] for p in group])
        keys = ("visible_ms", "first_ms", "total_ms", "main_tokens", "llm_tokens", "all_tokens")

        def history(r):
            return next((c.get("history_hash") for c in r["calls"] if c["kind"] == "main"), None)

        return {
            "A": left,
            "B": right,
            "decrease_pct": {k: reduction(left[k], right[k]) for k in keys},
            "initial_history_differences": [
                a["id"] for a, b in group if not history(a) or history(a) != history(b)
            ],
            "B_faster": sum(
                b["first_ms"] < a["first_ms"] for a, b in group if a["first_ms"] and b["first_ms"]
            ),
        }

    report = {}
    for name in ("single", "followup"):
        group = [p for p in pairs if p[0]["kind"] == name]
        report[name] = compare(group)
        report[name + "_both_hit"] = compare(
            [
                p
                for p in group
                if all(
                    r["expected_source"] and not r["degraded"] and not r["failed"] and r["tool_done_ms"]
                    for r in p
                )
            ]
        )
    return report


def legacy(records):
    report = {}
    for name, field, variant in [
        ("ttft", "case", "version"),
        ("retrieval", "q", "optimized"),
        ("directed", "q", "optimized"),
        ("transactions", "doc", "outside"),
    ]:
        path = records / (name + ".csv")
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as stream:
            rows = [r for r in csv.DictReader(stream) if int(r["round"]) >= 0]
        arms = {"03c0d160": "A", "6a485f4a": "B"} if name == "ttft" else {"false": "A", "true": "B"}
        groups = defaultdict(dict)
        for r in rows:
            group = groups[r[field], r["round"]]
            arm = arms[r[variant]]
            if arm in group:
                raise ValueError("Duplicate replay row")
            group[arm] = r
        if not groups or not all(len(g) == 2 for g in groups.values()):
            raise ValueError("Incomplete replay")
        result = {"cases": len({r[field] for r in rows}), "pairs": len(groups)}
        for metric in ("held", "total") if name == "transactions" else ("ms",):
            a, b = [stats(float(g[k][metric]) for g in groups.values()) for k in "AB"]
            result[metric] = {"A": a, "B": b, "decrease_pct": reduction(a, b)}
        if field == "q":
            result["hits"] = {arm: sum(g[arm]["hit"] == "true" for g in groups.values()) for arm in "AB"}
            result["ordered_differences"] = sum(
                any(g["A"][k] != g["B"][k] for k in ("left", "right")) for g in groups.values()
            )
        report[name] = result
    if not report:
        raise ValueError("No historical CSV records")
    return report


def summarize(task, records, out, smoke=False):
    if task == "retrieval":
        result = retrieval(read_rows(records / "measurements.jsonl"), out, smoke)
        target = "summary.json"
    elif task == "transaction":
        result = transactions(read_rows(records / "tx-measurements.jsonl"), smoke)
        target = "tx-summary.json"
    elif task == "agent":
        path = records / "answers-measured.jsonl"
        answers = {(r["id"], r["arm"]): r["answer"] for r in read_rows(path)} if path.exists() else None
        facts = None
        if answers and (records / "cases.py").exists():
            from cases import literal

            facts = literal(records / "cases.py", "facts")
        result = agent(read_rows(records / "agent-measured.jsonl"), smoke, answers, facts)
        target = "agent-summary.json"
    else:
        result = legacy(records)
        target = "simulation-summary.json"
    write_json(out / target, result)
    print(out / target, flush=True)
    return result
