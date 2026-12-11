"""Real-server check of block references, missing documents and obligations, and of the schema 6 -> 7 upgrade
(docs/refs-missing-obligations-verification.md).

    SP=<scratch folder outside the repo> python docs/runbooks/scripts/e2e_refs_missing_obligations.py

Seeds a store with the current code, turns it into a schema-6 store (drops block_refs, resets the version), migrates a copy, starts
`python -m smos.api.main` on the schema-6 store with two tokens, runs the HTTP checks and always stops the server.
Uses the bundled embedding model, no network.
"""
import json, os, shutil, sqlite3, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
SP = Path(os.environ["SP"])
DATA, COPY = SP / "data-rmo", SP / "data-rmo-copy"
PORT = 18768
BASE = f"http://127.0.0.1:{PORT}/api/v1"
os.environ.update(SMOS_EMBEDDING_MODEL_DIR=str(REPO / "models" / "all-MiniLM-L6-v2"),
                  HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)


# 1. a schema-6 store: seed with the current code, then take block_refs away and reset the version
for path in (DATA, COPY):
    shutil.rmtree(path, ignore_errors=True)
from smos.ingest.contract import ContentBlock, ExternalHandle, IngestionPayload
from smos.memory.vector_store import VectorStore
from smos.tools.ingest_tools import do_ingest_document_schema

store = VectorStore(persist_path=DATA)
do_ingest_document_schema(IngestionPayload(
    external_handle=ExternalHandle(system="norms", native_id="OLD-1"),
    blocks=[ContentBlock(block_type="paragraph", text="The old document predates references and says nothing special.\n", clause="1")]), store)
store._save_index()
store.close()
conn = sqlite3.connect(str(DATA / "metadata.db"))
conn.executescript("DROP TABLE block_refs; DELETE FROM schema_version; INSERT INTO schema_version (version) VALUES (6);")
conn.commit()
conn.close()
shutil.copytree(DATA, COPY)
t0 = time.perf_counter()
migrated = VectorStore(persist_path=COPY)
seconds = time.perf_counter() - t0
version = migrated._db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
cols = [r[1] for r in migrated._db.execute("PRAGMA table_info(block_refs)")]
migrated.close()
check("schema 6 store migrates to 7", version == 7, f"version={version}, {seconds:.2f}s")
check("block_refs table exists after migrating", cols == ["id", "doc_id", "ordinal", "seq", "label", "target_clause", "status", "target_ordinal"])
check("backup copy written before migrating", (COPY / "metadata.db.bak-v6").exists(), sorted(p.name for p in COPY.iterdir() if ".bak" in p.name))

# 2. tokens and server on the schema-6 store
from smos.api.app import create_app
from smos.admin import tokens

app = create_app(DATA, admin_user="admin", admin_password="correct-horse-1", start_sampler=False)
_, rw = tokens.create_token(app.state.admin_db, "rw-token", scope="rw")
_, ro = tokens.create_token(app.state.admin_db, "ro-token", scope="read")
app.state.close()
H = {"rw": {"Authorization": f"Bearer {rw}"}, "ro": {"Authorization": f"Bearer {ro}"}, "none": {}}


def call(method, path, body=None, who="rw", params=None):
    url = BASE + path + (("?" + urllib.parse.urlencode(params, doseq=True)) if params else "")
    req = urllib.request.Request(url, method=method, headers={**H[who], "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


env = {**os.environ, "SMOS_DATA_DIR": str(DATA), "SMOS_ADMIN_USER": "admin", "SMOS_ADMIN_PASSWORD": "correct-horse-1",
       "SMOS_HOST": "127.0.0.1", "SMOS_PORT": str(PORT), "PYTHONPATH": str(REPO)}
log = open(SP / "server-rmo.log", "w")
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
    check("server starts on the schema-6 store and migrates it", bool(health), health)

    texts = {
        0: "5 Limits\n",
        1: "The limits are given in 5.2 and Annex D, see also Table 9. The rig must be calibrated, e. g. before each run.\n",
        2: "The load shall not exceed 5 N. Notes follow.\n",
        3: "Annex D first. Der Wert darf nicht überschritten werden.\n",
        4: "Annex D again. Der Prüfling muss kalibriert werden.\n",
        5: "Figure 1 Curve. The curve shall rise.\n",
    }
    blocks = [
        {"block_type": "heading", "text": texts[0], "heading_level": 1, "clause": "5"},
        {"block_type": "paragraph", "text": texts[1], "clause": "5.1", "role": "normative",
         "refs": [{"label": "5.2", "target_clause": "5.2"}, {"label": "Annex D", "target_clause": "D"},
                  {"label": "Table 9", "target_clause": "Table 9"}]},
        {"block_type": "paragraph", "text": texts[2], "clause": "5.2", "role": "normative"},
        {"block_type": "paragraph", "text": texts[3], "clause": "D", "role": "normative"},
        {"block_type": "paragraph", "text": texts[4], "clause": "d.", "role": "example"},
        {"block_type": "figure", "text": texts[5], "clause": "Figure 1",
         "figure": {"source_ref": {"location": "file:std.pdf", "page": 3}, "caption": "Figure 1 Curve", "description": "The curve shall rise."}},
    ]
    links = [{"target_native_id": "ISO-1", "edge_type": "cites", "metadata": {"clause": "4"}},
             {"target_native_id": "ISO-2", "edge_type": "cites"}]
    c, first = call("POST", "/documents", {"external_handle": {"system": "norms", "native_id": "RF-1"}, "domain_tags": ["norm:RF"],
                                           "doc_name": "RF-1", "blocks": blocks, "source_links": links})
    check("document with references ingests", c == 200 and first["status"] == "success", first.get("status"))
    doc_id = first["doc_id"]
    c, other = call("POST", "/documents", {"external_handle": {"system": "norms", "native_id": "RF-2"}, "domain_tags": ["norm:OTHER"],
                                           "blocks": [{"block_type": "paragraph", "text": "Another document that cites a norm.\n"}],
                                           "source_links": [{"target_native_id": "ISO-1", "edge_type": "cites"}]})

    # references
    c, rd = call("GET", f"/nodes/{doc_id}/blocks", who="ro", params={"ordinals": "1,2,3,4"})
    refs = {r["label"]: r for r in rd["blocks"][0]["refs"]}
    check("reference to 5.2 resolves to block 2", refs["5.2"]["status"] == "resolved" and refs["5.2"]["targets"] == [2])
    check("Annex D is ambiguous (clauses D and d.)", refs["Annex D"]["status"] == "ambiguous" and refs["Annex D"]["targets"] == [3, 4])
    check("Table 9 is unresolved", refs["Table 9"]["status"] == "unresolved" and refs["Table 9"]["targets"] == [])
    check("referenced_by on the targets", rd["blocks"][1]["referenced_by"] == [{"ordinal": 1, "label": "5.2"}]
          and rd["blocks"][2]["referenced_by"] == [{"ordinal": 1, "label": "Annex D"}])

    # obligations
    c, ob = call("GET", f"/nodes/{doc_id}/obligations", who="ro")
    found = [(o["ordinal"], o["modal"]) for o in ob["obligations"]]
    check("obligations in English and German, none from the figure", found == [
        (1, "must"), (2, "shall"), (3, "darf nicht"), (4, "muss")], found)
    c, full = call("GET", f"/nodes/{doc_id}/blocks", params={"ordinals": "1,2,3,4"})
    block_text = {b["ordinal"]: b["text"] for b in full["blocks"]}
    check("sentence offsets slice the block text exactly",
          all(block_text[o["ordinal"]][o["char_start"]:o["char_end"]] == o["sentence"] for o in ob["obligations"]))
    check("the sentence with 'e. g.' is not cut", ob["obligations"][0]["sentence"] == "The rig must be calibrated, e. g. before each run.")
    c, normative = call("GET", f"/nodes/{doc_id}/obligations", params={"role": "normative"})
    check("role=normative leaves out the example block", {o["ordinal"] for o in normative["obligations"]} == {1, 2, 3})
    c, paged = call("GET", f"/nodes/{doc_id}/obligations", params={"limit": 2, "offset": 1})
    check("paging keeps the total", paged["total"] == 4 and len(paged["obligations"]) == 2)

    # missing documents
    c, miss = call("GET", "/missing-documents", who="ro")
    rows = {d["external_handle"]["native_id"]: d for d in miss["documents"]}
    check("ISO-1 and ISO-2 are missing, ISO-1 cited twice", set(rows) == {"ISO-1", "ISO-2"} and rows["ISO-1"]["cite_count"] == 2
          and miss["documents"][0]["external_handle"]["native_id"] == "ISO-1")
    check("the clause of the link is reported", any(e["clause"] == "4" for e in rows["ISO-1"]["cited_by"]))
    c, scoped = call("GET", "/missing-documents", params={"tag": "norm:RF"})
    check("tag scopes the citing documents", {d["external_handle"]["native_id"]: d["cite_count"] for d in scoped["documents"]} == {"ISO-1": 1, "ISO-2": 1})
    call("POST", "/documents", {"external_handle": {"system": "norms", "native_id": "ISO-1"},
                                "blocks": [{"block_type": "paragraph", "text": "ISO one is now ingested.\n"}]})
    c, after = call("GET", "/missing-documents")
    check("an ingested document stops being missing", [d["external_handle"]["native_id"] for d in after["documents"]] == ["ISO-2"])

    # re-send with the references removed, text unchanged
    plain = [{k: v for k, v in b.items() if k != "refs"} for b in blocks]
    c, again = call("POST", "/documents", {"external_handle": {"system": "norms", "native_id": "RF-1"}, "domain_tags": ["norm:RF"],
                                           "doc_name": "RF-1", "blocks": plain, "source_links": links})
    check("unchanged-text re-send keeps segments", again.get("segments_kept") is True)
    c, rd2 = call("GET", f"/nodes/{doc_id}/blocks", params={"text": "false"})
    check("the re-send replaced the references", all(b["refs"] == [] and b["referenced_by"] == [] for b in rd2["blocks"]))

    # the old document, ingested before references existed
    c, docs = call("GET", "/documents", params={"limit": 50})
    old = next(d for d in docs["documents"] if d["external_handle"]["native_id"] == "OLD-1")
    c, ot = call("GET", f"/nodes/{old['id']}/blocks", params={"text": "false"})
    check("old document reads empty references without error", c == 200 and ot["blocks"][0]["refs"] == [])

    c, _ = call("GET", "/missing-documents", who="none")
    c2, _ = call("GET", f"/nodes/{doc_id}/obligations", who="none")
    check("no token is 401 on both new routes", c == 401 and c2 == 401)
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
