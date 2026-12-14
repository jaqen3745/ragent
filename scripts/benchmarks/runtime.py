"""Build pinned revisions and own every database and process used in one run."""

import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import fixtures
from metrics import summarize, write_json

HERE = Path(__file__).resolve().parent
ENGINE = "a8d70b8c8c33e719835171dd095edbc07a07a415"
AGENTS = ("03c0d160ab526844a1c35cef87f781990f7949f3", "6a485f4a8afe0b8d1517fff2668711502edc6b2d")
MODELS = {
    "embedding": "qwen3.7-text-embedding-flash",
    "rerank": "qwen3.7-text-rerank",
    "answer": "qwen4-35b-a3b",
    "intent": "qwen3.7-flash-2026-07-15",
}


def jdk(name):
    if os.environ.get("JAVA_HOME"):
        return str(Path(os.environ["JAVA_HOME"]) / "bin" / name)
    return name


def build(rev, work, out, offline, java_env):
    print("Building", rev[:12], flush=True)
    tree = work / rev
    tree.mkdir()
    with subprocess.Popen(["git", "archive", rev], cwd=HERE.parents[1], stdout=subprocess.PIPE) as archive:
        subprocess.run(["tar", "-xf", "-", "-C", tree], stdin=archive.stdout, check=True)
        if archive.wait():
            raise RuntimeError("Missing git history: " + rev)
    cmd = [
        "mvn",
        "-B",
        "-ntp",
        "-pl",
        "bootstrap",
        "-am",
        "package",
        "-Dmaven.test.skip=true",
        "-Dspotless.skip=true",
    ]
    if offline:
        cmd.append("-o")
    with (out / f"build-{rev[:8]}.log").open("x") as log:
        subprocess.run(cmd, cwd=tree, stdout=log, stderr=subprocess.STDOUT, check=True)
    jar = tree / "bootstrap/target/bootstrap-0.0.1-SNAPSHOT.jar"
    if not jar.is_file():
        raise FileNotFoundError(jar)
    if rev == ENGINE:
        with ZipFile(jar) as boot:
            for member in boot.namelist():
                if member.startswith("BOOT-INF/lib/") and member.endswith(".jar"):
                    boot.extract(member, tree)
        subprocess.run(
            [
                jdk("javac"),
                "-encoding",
                "UTF-8",
                "-proc:none",
                "-cp",
                str(tree / "BOOT-INF/lib/*"),
                "-d",
                tree,
                *sorted(HERE.glob("*.java")),
            ],
            env=java_env,
            check=True,
        )
    return jar


@contextmanager
def server(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield http.server_port
        finally:
            http.shutdown()
            thread.join()


class Sandbox:
    def __init__(self, stack, work, out, live):
        self.stack, self.work, self.out, self.live = stack, work, out, live
        self.marker = secrets.token_hex(16)
        self.password = secrets.token_hex(16)
        self.key = os.environ.pop("BAILIAN_API_KEY") if live else self.marker
        self.mock = None if live else stack.enter_context(server(fixtures.Replay))
        self.env = {"PATH": os.environ["PATH"], "LANG": "en_US.UTF-8", "HOME": str(work)}

    def container(self, image, port, *args, env=None, options=()):
        env = env or {}
        cmd = [
            "docker",
            "run",
            "-d",
            "--rm",
            "--label",
            "ragent.benchmark=" + self.marker,
            "-p",
            f"127.0.0.1::{port}",
            *options,
        ]
        for key in env:
            cmd.extend(["-e", key])
        cid = subprocess.check_output([*cmd, image, *args], env={**os.environ, **env}, text=True).strip()
        self.stack.callback(
            subprocess.run, ["docker", "rm", "-fv", cid], stdout=subprocess.DEVNULL, check=True
        )
        addr = subprocess.check_output(["docker", "port", cid, f"{port}/tcp"], text=True).strip()
        if not addr.startswith("127.0.0.1:"):
            raise RuntimeError("Unexpected Docker binding")
        return cid, int(addr.split(":")[1])

    def postgres(self):
        endpoint = (
            os.environ.get("DOCKER_HOST")
            or subprocess.check_output(
                ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True
            ).strip()
        )
        if not endpoint.startswith("unix://"):
            raise ValueError("A local Docker Unix socket is required")
        self.pg, self.port = self.container(
            "pgvector/pgvector:pg16",
            5432,
            "-c",
            "track_commit_timestamp=on",
            options=["--tmpfs", "/var/lib/postgresql/data:rw,size=768m"],
            env={"POSTGRES_PASSWORD": self.password},
        )
        for _ in range(60):
            if not subprocess.run(
                ["docker", "exec", self.pg, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"],
                check=False,
                stdout=subprocess.DEVNULL,
            ).returncode:
                return
            time.sleep(1)
        raise TimeoutError("Postgres startup")

    def sql(self, db, command):
        return subprocess.check_output(
            [
                "docker",
                "exec",
                "-i",
                self.pg,
                "psql",
                "-XqAt",
                "-U",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
                "-d",
                db,
            ],
            input=command,
            text=True,
        ).rstrip("\n")

    def database(self, db, rev=ENGINE):
        subprocess.run(["docker", "exec", self.pg, "createdb", "-U", "postgres", db], check=True)
        directory = self.work / rev / "resources/database"
        schema = (directory / "schema_pg.sql").read_text().replace("vector(1536)", "vector(1024)")
        self.sql(db, schema)
        self.sql(db, f"CREATE TABLE bench_run(marker text); INSERT INTO bench_run VALUES ('{self.marker}');")
        if rev in AGENTS:
            self.sql(db, (directory / "init_data_pg.sql").read_text())

    def java(self, name, phase):
        tree = self.work / ENGINE
        cp = os.pathsep.join([str(tree), str(tree / "BOOT-INF/lib/*")])
        env = dict(
            self.env,
            BENCH_PG_PORT=str(self.port),
            BENCH_PASSWORD=self.password,
            BENCH_RUN=self.marker,
            BENCH_MODE="live" if self.live else "simulation",
            RAGENT_EMBEDDING_DIMENSION="1024",
            RAGENT_EMBEDDING_MODEL=MODELS["embedding"],
            RAGENT_RERANK_MODEL=MODELS["rerank"],
        )
        if self.live:
            env["BAILIAN_API_KEY"] = self.key
        else:
            env["BENCH_MOCK_PORT"] = str(self.mock)
        subprocess.run(
            [jdk("java"), "-ea", "-Duser.home=" + str(self.work), "-cp", cp, name, phase],
            cwd=self.work,
            env=env,
            check=True,
        )


def run(tasks, out, data, offline):
    live = data is not None
    samples = fixtures.load(tasks, data)
    with TemporaryDirectory(prefix="ragent-build-") as tmp, ExitStack() as stack:
        box = Sandbox(stack, Path(tmp), out, live)
        revisions = ([ENGINE] if set(tasks) - {"agent"} else []) + (list(AGENTS) if "agent" in tasks else [])
        write_json(
            out / "run.json",
            {
                "mode": "bailian" if live else "simulation",
                "tasks": tasks,
                "revisions": revisions,
                "models": MODELS,
                "dimension": 1024,
                "container_label": "ragent.benchmark=" + box.marker,
            },
        )
        jars = {rev: build(rev, box.work, out, offline, box.env) for rev in revisions}
        box.postgres()
        for task in tasks:
            print("Running", task, flush=True)
            if task == "agent":
                import agent_ab

                agent_ab.execute(box, AGENTS, jars, MODELS, samples["agent"])
            else:
                if task == "retrieval":
                    box.database("schedule_ab")
                    write_json(box.work / "inputs.json", samples["questions"])
                    rows = fixtures.documents(
                        samples["corpus"] if live else [r for r in samples["corpus"] if r["index"] == 0]
                    )
                    fixtures.embed(box, rows, MODELS["embedding"])
                    digest = fixtures.seed(box, "schedule_ab", rows)
                    write_json(out / "retrieval-snapshot.json", {"vectors": digest.splitlines()[0]})
                else:
                    with (box.work / "corpus.jsonl").open("x") as f:
                        for row in samples["corpus"]:
                            print(json.dumps(row), file=f)
                for phase in ("pilot", "measured"):
                    if task == "transaction":
                        box.database("tx_pilot" if phase == "pilot" else "tx_ab")
                    name = "ScheduleAB" if task == "retrieval" else "TxAB"
                    try:
                        box.java(name, phase)
                    finally:
                        for path in box.work.glob(
                            "*" + ("pilot" if phase == "pilot" else "measurements") + ".jsonl"
                        ):
                            shutil.move(path, out / path.name)
            report = summarize(task, out, out, smoke=not live)
            if not live:
                fixtures.verify(task, report)
