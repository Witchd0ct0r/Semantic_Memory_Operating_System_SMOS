"""Real-server check of the segmenter guard, force, block reads, query options and /verify
(docs/retrieval-verify-verification.md).

    SP=<scratch folder outside the repo> python docs/runbooks/scripts/e2e_retrieval_verify.py

Starts `python -m smos.api.main` on a fresh store with two tokens, runs the HTTP checks and always stops the server.
Uses the bundled embedding model, no network.
"""
import json, os, shutil, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
SP = Path(os.environ["SP"])
DATA = SP / "data-rv"
PORT = 18767
BASE = f"http://127.0.0.1:{PORT}/api/v1"
os.environ.update(SMOS_EMBEDDING_MODEL_DIR=str(REPO / "models" / "all-MiniLM-L6-v2"),
                  HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)


shutil.rmtree(DATA, ignore_errors=True)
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
log = open(SP / "server-rv.log", "w")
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
    check("server starts", bool(health), health)

    # 1. segmenter guard and force
    # Topic changes give the segmenter sentence-aligned chunks. Text with no topic change falls back to fixed 700-character windows,
    # which can cut anywhere (see docs/retrieval-verify-verification.md); that fallback is outside the abbreviation guard.
    def english(o):
        return " ".join(f"Step {i}: use a fixture, e. g. a clamp, for the brake caliper bolt torque calibration of the rig." for i in range(o, o + 6))

    def german(o):
        return " ".join(f"Schritt {i}: die Klimakammer, z. B. mit Feuchtesensor, wird vor dem Prüfzyklus gespült und protokolliert." for i in range(o, o + 6))

    para = english(0) + " " + german(0) + " " + english(6) + " " + german(6) + "\n"
    para3 = german(20) + " " + english(20) + " " + german(26) + " " + english(26) + "\n"
    body = {"external_handle": {"system": "norms", "native_id": "RV-1"}, "doc_type": "standard", "summary": "s",
            "blocks": [{"block_type": "heading", "text": "5.1 Fixture\n", "heading_level": 2, "clause": "5.1"},
                       {"block_type": "paragraph", "text": para, "clause": "5.1.1"},
                       {"block_type": "paragraph", "text": "Der Wert beträgt 5 N,\nd. h. höchstens 5 N.\n", "clause": "5.1.2"},
                       {"block_type": "figure", "text": "Figure 1 Fixture. Photo of the clamp on the rig.\n", "clause": "Figure 1",
                        "figure": {"source_ref": {"location": "file:std.pdf", "page": 3}, "caption": "Figure 1 Fixture",
                                   "description": "Photo of the clamp on the rig."}},
                       {"block_type": "paragraph", "text": para3}]}
    c, first = call("POST", "/documents", body)
    doc_id = first["doc_id"]
    check("document ingests", c == 200 and first["status"] == "success", first.get("status"))
    c, q = call("POST", "/query", {"query": "fixture clamp brake caliper bolt torque calibration", "k": 40, "tags": []})
    mine = [x for x in q["results"] if x["metadata"].get("doc_id") == doc_id]
    bad = [x["content"][-12:] for x in mine if x["content"].rstrip().endswith(("e. g.", "z. B.", "e.", "z."))]
    check("no segment ends on an abbreviation", mine and not bad, f"{len(mine)} segments checked, bad={bad}")
    c, again = call("POST", "/documents", body)
    check("identical re-send keeps segments", again["segments_kept"] is True and again["segment_ids"] == first["segment_ids"])
    c, forced = call("POST", "/documents", body, params={"force": "true"})
    check("force=true re-cuts the document", forced["segments_kept"] is False
          and not set(forced["segment_ids"]) & set(first["segment_ids"]) and forced["status"] == "success")

    # 2. block reads
    c, blocks = call("GET", f"/nodes/{doc_id}/blocks", who="ro", params={"ordinals": "1,2"})
    check("ordinals read returns exact text", c == 200 and blocks["blocks"][0]["text"] == para
          and blocks["blocks"][1]["text"].startswith("Der Wert") and blocks["complete"] is True)
    c, around = call("GET", f"/nodes/{doc_id}/blocks", params={"around": 2, "radius": 1})
    check("around=2 radius=1 gives blocks 1..3", [b["ordinal"] for b in around["blocks"]] == [1, 2, 3])
    c, toc = call("GET", f"/nodes/{doc_id}/blocks", params={"text": "false"})
    check("text=false is the table of contents", [b["clause"] for b in toc["blocks"]] == ["5.1", "5.1.1", "5.1.2", "Figure 1", None]
          and all("text" not in b and b["length"] > 0 for b in toc["blocks"]))
    c, _ = call("GET", f"/nodes/{doc_id}/blocks")
    check("text read without a selector is 400", c == 400)
    c, _ = call("GET", f"/nodes/{doc_id}/blocks", who="none", params={"ordinals": "1"})
    check("no token is 401", c == 401)

    # 3. query options
    Q = {"query": "fixture clamp brake caliper bolt torque calibration", "k": 6}
    c, plain = call("POST", "/query", Q)
    c, dedup = call("POST", "/query", {**Q, "dedupe_blocks": True})
    pairs = [(x["metadata"]["doc_id"], x["metadata"]["block_ordinal"]) for x in dedup["results"]]
    check("dedupe_blocks gives distinct blocks", len(pairs) == len(set(pairs)) and len(pairs) >= 2, pairs)
    check("without it a block repeats", len({(x["metadata"]["doc_id"], x["metadata"]["block_ordinal"]) for x in plain["results"]}) < len(plain["results"]))
    c, comp = call("POST", "/query", {**Q, "compact": True})
    check("compact drops the repeated summary and bookkeeping",
          plain["results"][0]["document_summary"] and comp["results"][0]["document_summary"] is None
          and "tier" not in comp["results"][0]["metadata"] and comp["results"][0]["metadata"]["block_ordinal"] is not None)
    c, bt = call("POST", "/query", {**Q, "block_text": True})
    hit = bt["results"][0]["metadata"]
    check("block_text is the whole block", hit["block_text"] and hit["block_text"] in (para, para3) or hit["block_text"].startswith("Der Wert"),
          len(hit["block_text"] or ""))
    c, note = call("POST", "/memories", {"type": "doc", "content": "Plain note about " + Q["query"]})
    c, seg = call("POST", "/query", {**Q, "k": 30, "segments_only": True})
    check("segments_only drops the plain note", note["id"] not in [x["id"] for x in seg["results"]]
          and all(x["metadata"].get("doc_id") for x in seg["results"]))
    c, rc = call("POST", "/requirement-context", {"text": "A fixture shall clamp the brake caliper bolt.", "dedupe_blocks": True})
    check("requirement-context accepts dedupe_blocks", c == 200, c)

    # 4. verify
    quote = "Der Wert beträgt 5 N,\nd. h. höchstens 5 N."
    ok = {"doc_id": doc_id, "ordinal": 2}
    c, v = call("POST", "/verify", {"checks": [
        {**ok, "quote": quote},
        {**ok, "quote": "Der Wert beträgt 5 N, d. h. höchstens 5 N."},
        {**ok, "quote": "Der Wert beträgt 9 N"},
        {"doc_id": doc_id, "ordinal": 3, "quote": "Photo of the clamp"},
        {"doc_id": doc_id, "ordinal": 99, "quote": "x"},
        {"doc_id": "nope", "ordinal": 0, "quote": "x"}]}, who="ro")
    s = [r["status"] for r in v["results"]]
    check("verify statuses", s == ["exact", "whitespace_normalized", "not_found", "derived", "unknown_block", "unknown_block"], s)
    r0, r1 = v["results"][0], v["results"][1]
    text2 = "Der Wert beträgt 5 N,\nd. h. höchstens 5 N.\n"
    check("verify ranges point at the quote", text2[r0["char_start"]:r0["char_end"]] == quote
          and text2[r1["char_start"]:r1["char_end"]] == quote)
    c, v2 = call("POST", "/verify", {"checks": [{"doc_id": doc_id, "ordinal": 1, "quote": "Use a fixture"}]}, who="none")
    check("verify without a token is 401", c == 401)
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
