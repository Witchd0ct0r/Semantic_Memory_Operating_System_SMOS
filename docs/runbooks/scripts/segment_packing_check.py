"""Before/after check of sentence packing (docs/segment-packing-verification.md).

    SP=<scratch folder outside the repo> [SEEDS=7,8,9,10] python docs/runbooks/scripts/segment_packing_check.py

Builds a generated corpus (no real text): long single-topic paragraphs with one unique "needle" sentence each, pipe-row tables and
unpunctuated lists. Ingests it twice into throwaway stores, once with the old fixed-window fallback patched in and once with the new
sentence/line packing, and compares segment boundaries, needle integrity, recall@5 and segment sizes.
Exit code 1 unless packing gives 100% sentence-intact and line-intact segments and recall@5 is not more than 0.02 below the old result.
Uses the bundled embedding model, no network.
"""
import os, random, shutil, statistics, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
SP = Path(os.environ["SP"])
os.environ.update(SMOS_EMBEDDING_MODEL_DIR=str(REPO / "models" / "all-MiniLM-L6-v2"),
                  HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")

from smos.ingest import segmenter
from smos.ingest.contract import ContentBlock, ExternalHandle, IngestionPayload
from smos.memory.vector_store import VectorStore
from smos.tools.ingest_tools import do_ingest_document_schema
from smos.tools.semantic_tools import semantic_query

N_PARAGRAPHS, N_TABLES, N_LISTS = 40, 10, 10
FILLER = [
    "Section {n} states that the brake caliper bolt torque shall be checked on rig number {m} before use.",
    "Section {n} states that the brake caliper bolt torque shall be checked on rig number {m} after each run.",
    "Section {n} states that the brake caliper bolt torque shall be recorded on rig number {m} in the log.",
    "Section {n} states that the brake caliper bolt torque shall be verified on rig number {m} by a technician.",
]


def corpus(rng: random.Random) -> list[dict]:
    docs = []
    for i in range(N_PARAGRAPHS):
        code = "zq" + "".join(rng.choice("bcdfghjklmnpqrstvwxz") for _ in range(6)) + str(i)
        cond = rng.randint(10, 99)
        needle = f"The tolerance of unit {code} shall not exceed {rng.randint(2, 9)} millimetres under test condition {cond}."
        sentences = [rng.choice(FILLER).format(n=rng.randint(2, 999), m=rng.randint(2, 99)) for _ in range(29)]
        sentences.insert(rng.randint(3, 25), needle)
        text = " ".join(sentences) + "\n"
        docs.append({"id": f"P{i}", "kind": "paragraph", "text": text, "needle": needle,
                     "query": f"tolerance of unit {code} millimetres test condition {cond}"})
    for i in range(N_TABLES):
        rows = "".join(f"| row {r} | item{i}-{r} | {rng.randint(1, 500)} |\n" for r in range(45))
        docs.append({"id": f"T{i}", "kind": "table", "text": "| name | code | value |\n" + rows})
    for i in range(N_LISTS):
        items = "".join(f"- check item {r} of list {i} on station {rng.randint(1, 99)}\n" for r in range(35))
        docs.append({"id": f"L{i}", "kind": "list", "text": items})
    return docs


def sentence_edge(text: str, pos: int, start: bool) -> bool:
    if start:
        return pos == 0 or (text[pos - 1].isspace() and text[:pos].rstrip()[-1:] in ".!?")
    return pos == len(text) or text[:pos].rstrip()[-1:] in ".!?"


def line_edge(text: str, pos: int, start: bool) -> bool:
    return pos == 0 or pos == len(text) or text[pos - 1] == "\n"


def run(mode: str, docs: list[dict]) -> dict:
    original = segmenter._pack_spans
    if mode == "old":
        segmenter._pack_spans = lambda text: segmenter._fixed_size_split(text)
    path = SP / f"pack-{mode}"
    shutil.rmtree(path, ignore_errors=True)
    store = VectorStore(persist_path=path)
    try:
        doc_ids = {}
        for d in docs:
            payload = IngestionPayload(
                external_handle=ExternalHandle(system="gen", native_id=d["id"]),
                blocks=[ContentBlock(block_type="table" if d["kind"] == "table" else "paragraph", text=d["text"])])
            result = do_ingest_document_schema(payload, store)
            assert result["status"] == "success", result
            doc_ids[d["id"]] = result["doc_id"]
        sent_ok = sent_total = line_ok = line_total = needle_whole = recall_doc = recall_whole = n_needles = 0
        lengths = []
        for d in docs:
            records = list(store.get_many(store.get_segment_ids_by_doc(doc_ids[d["id"]])).values())
            for r in records:
                s, e = r["metadata"]["char_start"], r["metadata"]["char_end"]
                lengths.append(e - s)
                if d["kind"] == "paragraph":
                    sent_total += 2
                    sent_ok += sentence_edge(d["text"], s, True) + sentence_edge(d["text"], e, False)
                else:
                    line_total += 2
                    line_ok += line_edge(d["text"], s, True) + line_edge(d["text"], e, False)
            if d["kind"] == "paragraph":
                n_needles += 1
                ns = d["text"].index(d["needle"])
                ne = ns + len(d["needle"])
                needle_whole += any(r["metadata"]["char_start"] <= ns and r["metadata"]["char_end"] >= ne for r in records)
                hits = [h for h in semantic_query(d["query"], 5, store)["results"] if h["metadata"].get("doc_id") == doc_ids[d["id"]]]
                recall_doc += bool(hits)
                recall_whole += any(h["metadata"]["char_start"] <= ns and h["metadata"]["char_end"] >= ne for h in hits)
        return {"segments": len(lengths), "median": statistics.median(lengths), "max": max(lengths),
                "sentence_intact": sent_ok / sent_total, "line_intact": line_ok / line_total,
                "needle_whole": needle_whole / n_needles, "recall5_doc": recall_doc / n_needles,
                "recall5_whole_needle": recall_whole / n_needles}
    finally:
        segmenter._pack_spans = original
        store.close()


# Several seeds are pooled: with 40 needles per seed one document is 0.025 of recall, more than the 0.02 tolerance, so a single seed
# cannot tell a real drop from one flipped document. Every seed has the same size, so the mean of the shares is the pooled share.
seeds = [int(x) for x in os.environ.get("SEEDS", "7,8,9,10").split(",")]
runs = []
for seed in seeds:
    docs = corpus(random.Random(seed))
    runs.append((run("old", docs), run("new", docs)))
    print(f"seed {seed}: recall@5 old {runs[-1][0]['recall5_doc']:.3f} new {runs[-1][1]['recall5_doc']:.3f}", flush=True)
old = {key: sum(o[key] for o, _ in runs) / len(runs) for key in runs[0][0]}
new = {key: sum(n[key] for _, n in runs) / len(runs) for key in runs[0][1]}
print(f"\nmean over {len(seeds)} seeds ({len(seeds) * N_PARAGRAPHS} needles)")
print(f"{'metric':24}{'old (fixed windows)':>22}{'new (packing)':>16}")
for key in old:
    print(f"{key:24}{old[key]:>22.3f}{new[key]:>16.3f}")

problems = []
if new["sentence_intact"] < 1.0:
    problems.append("sentence-intact share below 100%")
if new["line_intact"] < 1.0:
    problems.append("line-intact share below 100%")
if new["recall5_doc"] < old["recall5_doc"] - 0.02:
    problems.append("recall@5 dropped by more than 0.02")
print("\nACCEPTED" if not problems else "\nNOT ACCEPTED: " + "; ".join(problems))
sys.exit(1 if problems else 0)
