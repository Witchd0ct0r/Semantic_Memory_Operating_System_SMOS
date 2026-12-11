"""Real-server check of rich blocks and the 0.5.0 -> schema 6 upgrade (docs/rich-blocks-verification.md).

    SP=<scratch folder outside the repo> python docs/runbooks/scripts/e2e_rich_blocks.py

Extracts the 0.5.0 `smos/` from git, seeds a store with it (one plain document), copies the store and migrates the copy,
starts `python -m smos.api.main` on the seeded store, runs the HTTP checks and always stops the server.
Uses the bundled embedding model, no network. Needs the tag v0.5.0 in the local repository.
"""
import io, json, os, shutil, subprocess, sys, tarfile, time, urllib.error, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
SP = Path(os.environ["SP"])
OLD, DATA = SP / "old", SP / "data"
PORT = 18766
BASE = f"http://127.0.0.1:{PORT}/api/v1"
MODEL = str(REPO / "models" / "all-MiniLM-L6-v2")
os.environ.update(SMOS_EMBEDDING_MODEL_DIR=MODEL, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)


# 1. seed a 0.5.0 store with the old code
for path in (OLD, DATA, SP / "data-copy"):
    shutil.rmtree(path, ignore_errors=True)
OLD.mkdir(parents=True)
archive = subprocess.run(["git", "archive", "v0.5.0", "smos"], cwd=REPO, check=True, capture_output=True).stdout
tarfile.open(fileobj=io.BytesIO(archive)).extractall(OLD)
seed = """
import sys
sys.path.insert(0, r'%s')
import smos
assert smos.__file__.startswith(r'%s'), smos.__file__
from pathlib import Path
from smos.ingest.contract import ContentBlock, ExternalHandle, IngestionPayload
from smos.memory.vector_store import VectorStore
from smos.tools.ingest_tools import do_ingest_document_schema
store = VectorStore(persist_path=Path(r'%s'))
do_ingest_document_schema(IngestionPayload(external_handle=ExternalHandle(system='norms', native_id='OLD-1'),
    blocks=[ContentBlock(block_type='paragraph', text='The old document predates rich blocks and has plain paragraphs only.\\n')]), store)
store._save_index()
print('seeded at schema', store._db.execute('SELECT MAX(version) FROM schema_version').fetchone()[0]); store.close()
""" % (OLD, OLD, DATA)
seeded = subprocess.run([sys.executable, "-c", seed], cwd=str(SP), check=True, capture_output=True, text=True).stdout
check("seed store was written by the 0.5.0 code at schema 5", "seeded at schema 5" in seeded, seeded.strip())

# 2. migrate a copy of the 0.5.0 store with the new code
shutil.copytree(DATA, SP / "data-copy")
from smos.memory.vector_store import VectorStore

t0 = time.perf_counter()
s = VectorStore(persist_path=SP / "data-copy")
dt = time.perf_counter() - t0
version = s._db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
cols = [r[1] for r in s._db.execute("PRAGMA table_info(document_blocks)")]
s.close()
check("0.5.0 store migrates to schema 6", version == 6, f"version={version}, {dt:.2f}s")
check("rich columns exist after migration", {"clause", "heading_path", "role", "quality", "derived", "details"} <= set(cols))
check("backup copy written before migrating", any(p.name.startswith("metadata.db.bak") for p in (SP / "data-copy").iterdir()),
      sorted(p.name for p in (SP / "data-copy").iterdir() if ".bak" in p.name))

# 3. tokens and server on the seeded (still 0.5.0) store
from smos.api.app import create_app
from smos.admin import tokens

app = create_app(DATA, admin_user="admin", admin_password="correct-horse-1", start_sampler=False)
_, rw = tokens.create_token(app.state.admin_db, "rw-token", scope="rw")
app.state.close()
HEAD = {"Authorization": f"Bearer {rw}", "Content-Type": "application/json"}


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, headers=HEAD,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


env = {**os.environ, "SMOS_DATA_DIR": str(DATA), "SMOS_ADMIN_USER": "admin", "SMOS_ADMIN_PASSWORD": "correct-horse-1",
       "SMOS_HOST": "127.0.0.1", "SMOS_PORT": str(PORT), "PYTHONPATH": str(REPO)}
log = open(SP / "server-rich.log", "w")
srv = subprocess.Popen([sys.executable, "-m", "smos.api.main"], env=env, cwd=str(REPO), stdout=log, stderr=log)
try:
    health = None
    for _ in range(120):
        try:
            with urllib.request.urlopen(f"{BASE}/health", timeout=2) as r:
                health = json.loads(r.read())
                break
        except Exception:
            time.sleep(1)
    if health is None:
        raise SystemExit("server did not start")
    check("server starts on the migrated store", bool(health), health)

    blocks = [
        {"block_type": "heading", "text": "D.1 Limits\n", "heading_level": 2, "clause": "D.1", "heading_path": ["D", "D.1"]},
        {"block_type": "table", "text": "| Test | Limit |\n| A | 1 |\n| B | 2 |\n", "clause": "Table 43", "role": "normative",
         "table": {"header_rows": 1, "rows": [["Test", "Limit"], ["A", "1"], ["B", "2"]]}},
        {"block_type": "equation", "text": "The damage sum D equals the sum of n over N for each load level.\n",
         "equation": {"format": "latex", "source": "D = \\sum_i \\frac{n_i}{N_i} ≤ 1"}},
        {"block_type": "figure", "text": "Figure 3 Wöhler curve. Line chart, x cycles to failure on a log axis, y stress amplitude in MPa.\n",
         "clause": "Figure 3", "quality": ["ocr"],
         "figure": {"source_ref": {"location": "file:standard.pdf", "page": 12, "region": [10, 20, 300, 240]},
                    "caption": "Figure 3 Wöhler curve",
                    "description": "Line chart, x cycles to failure on a log axis, y stress amplitude in MPa."}},
    ]
    c, r = call("POST", "/documents", {"external_handle": {"system": "norms", "native_id": "RICH-1"}, "blocks": blocks})
    check("rich document ingests", c == 200 and r.get("status") == "success", r.get("status"))
    doc_id = r["doc_id"]
    c, t = call("GET", f"/nodes/{doc_id}/text?include=blocks")
    b = t["blocks"]
    check("blocks tile the text", "".join(t["text"][x["char_start"]:x["char_end"]] for x in b) == t["text"])
    check("table grid round-trips", b[1]["details"]["rows"] == blocks[1]["table"]["rows"] and b[1]["role"] == "normative")
    check("equation source round-trips (backslash and unicode)", b[2]["details"]["source"] == blocks[2]["equation"]["source"])
    check("figure is derived and keeps its pointer", b[3]["derived"] is True and b[3]["details"]["source_ref"]["page"] == 12
          and b[3]["details"]["source_ref"]["region"] == [10, 20, 300, 240])
    check("clause and heading path round-trip", b[0]["clause"] == "D.1" and b[0]["heading_path"] == ["D", "D.1"])

    c, q = call("POST", "/query", {"query": "Woehler curve stress amplitude cycles to failure", "k": 5})
    figure_hit = next((x["metadata"] for x in q["results"] if x["metadata"].get("block_type") == "figure"), None)
    check("a query finds the figure by its description", figure_hit is not None)
    if figure_hit:
        check("hit carries clause, derived and quality but no details",
              figure_hit["block_clause"] == "Figure 3" and figure_hit["block_derived"] is True
              and figure_hit["block_quality"] == ["ocr"] and "details" not in figure_hit)

    c, bad = call("POST", "/documents", {"external_handle": {"system": "norms", "native_id": "BAD-1"},
                                         "blocks": [{"block_type": "table", "text": "x\n", "table": {"rows": [["a", "b"], ["c"]]}}]})
    check("ragged table is quarantined with the block index", bad.get("status") == "quarantined"
          and any(e.startswith("blocks[0]:") for e in bad.get("errors", [])), bad.get("errors"))

    # the old document, still on the pre-rich rows
    c, d = call("GET", "/documents?limit=50")
    old = next(x for x in d["documents"] if x["external_handle"]["native_id"] == "OLD-1")
    c, ot = call("GET", f"/nodes/{old['id']}/text?include=blocks")
    check("old document reads null rich fields without error",
          c == 200 and all(x["clause"] is None and x["details"] is None and x["derived"] is None for x in ot["blocks"]), ot["blocks"])
finally:
    srv.terminate()
    try:
        srv.wait(timeout=20)
    except subprocess.TimeoutExpired:
        srv.kill()
    log.close()

failed = [n for n, ok, _ in checks if not ok]
print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
sys.exit(1 if failed else 0)
