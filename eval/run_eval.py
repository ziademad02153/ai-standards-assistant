"""Measure PhotonX quality on a fixed question set.

  python eval/run_eval.py --retrieval-only --no-rewrite --no-rerank   # fast: search only
  python eval/run_eval.py --retrieval-only                            # + rewrite/rerank
  python eval/run_eval.py --model qwen3.5:35b-a3b                     # full answers

Reports (1) recall: did an expected clause reach the LLM context, and
(2) answer check: do the required facts (numbers/terms) appear in the answer.
Negative questions (NEG-*) must be answered with "not in the standard".
Use --chroma <dir> --collection <name> to test against another index.
"""
import argparse, json, re, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

NOT_FOUND = re.compile(r"not (specified|contain|covered|provided|mentioned|address|found|include)|does not (contain|specify|address|cover)|no (specific )?(requirement|information)|لا (يوجد|توجد|يتضمن|يحدد)|غير (موجود|مذكور|متوفر)|السياق.{0,25}لا", re.I)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model"); ap.add_argument("--retrieval-only", action="store_true")
    ap.add_argument("--no-rewrite", action="store_true"); ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--chroma"); ap.add_argument("--collection", default="photonx_clauses")
    ap.add_argument("--only", help="comma-separated question ids"); ap.add_argument("--out")
    a = ap.parse_args()

    from backend import config, ollama_client, qa, rag, vector_store as vs
    if a.chroma:
        import chromadb
        vs._collection = chromadb.PersistentClient(path=a.chroma).get_or_create_collection(
            a.collection, metadata={"hnsw:space": "cosine"})
    if a.model: config.CHAT_MODEL = a.model
    if a.no_rewrite: config.QUERY_REWRITE = False
    if a.no_rerank: config.RERANK_ENABLED = False
    config.ENABLE_THINKING = config.CHAT_MODEL.startswith("gpt-oss")

    qs = json.load(open(ROOT / "eval" / "questions.json", encoding="utf-8"))
    if a.only: qs = [q for q in qs if q["id"] in a.only.split(",")]
    rows = []
    for q in qs:
        r = {"id": q["id"], "question": q["question"]}
        t = time.time(); hits = rag.retrieve(q["question"], {}, []); r["t_retrieve"] = round(time.time() - t, 1)
        nums = [vs.base_number(h["number"]) for h in hits]
        r["clauses"] = nums
        # cross-reference completeness: for the 5 best clauses, are the clauses they refer to also in the context?
        have = {vs.base_number(n).casefold() for n in nums}
        need = set()
        for h in hits[:5]:
            for ref in (h.get("references") or []):
                if vs.get_by_number([ref], {}):
                    need.add(vs.base_number(ref).casefold())
        r["xref_needed"] = len(need); r["xref_present"] = len(need & have)
        exp = q["expected_clauses"]
        if exp:
            pos = [i for i, n in enumerate(nums) if any(n == e or n.startswith(e + ".") for e in exp)]
            r["recall"] = bool(pos); r["rank"] = (pos[0] + 1) if pos else None
        if not a.retrieval_only:
            t = time.time()
            msgs = rag.build_messages(q["question"], hits, [], None)
            evidence, ans = rag.split_evidence("".join(ollama_client.chat_stream(msgs))); r["t_answer"] = round(time.time() - t, 1); r["answer"] = ans
            first = qa.verify_answer(q["question"], ans, hits)          # same silent check + corrections as the app
            r["first_check"] = {"score": first["score"], "issues": first["issues"], "gaps": first.get("gaps", [])}
            ans, v = qa.check_and_fix(q["question"], ans, hits, evidence=evidence)
            if v.get("revised"):
                r["revised"] = True; r["revised_check"] = {"score": v["score"], "issues": v["issues"], "gaps": v.get("gaps", [])}
            r["answer"] = ans
            if q["negative"]: r["answer_ok"] = bool(NOT_FOUND.search(ans))
            else: r["answer_ok"] = all(re.search(p, ans, re.I) for p in q["must_have"])
        rows.append(r)
        print(f"{r['id']:<22} recall={r.get('recall')!s:<5} rank={r.get('rank')!s:<4} ans={r.get('answer_ok')!s:<5} t={r['t_retrieve']}s", flush=True)
    pos = [r for r in rows if "recall" in r]; neg = [r for r in rows if "recall" not in r]
    s = {"recall_at_k": f"{sum(r['recall'] for r in pos)}/{len(pos)}",
         "avg_retrieve_s": round(sum(r["t_retrieve"] for r in rows) / len(rows), 1)}
    nd = sum(r["xref_needed"] for r in rows)
    s["xref_coverage"] = f"{sum(r['xref_present'] for r in rows)}/{nd}"
    if not a.retrieval_only:
        s["answers_ok"] = f"{sum(1 for r in rows if r['answer_ok'] and 'recall' in r)}/{len(pos)}"
        s["negatives_ok"] = f"{sum(1 for r in neg if r['answer_ok'])}/{len(neg)}"
        s["flagged_first"] = sum(1 for r in rows if r.get("first_check", {}).get("issues"))
        s["revised"] = sum(1 for r in rows if r.get("revised"))
        s["still_flagged_after"] = sum(1 for r in rows if (r.get("revised_check") or r.get("first_check", {})).get("issues"))
        s["avg_answer_s"] = round(sum(r["t_answer"] for r in rows) / len(rows), 1)
    print("\nSUMMARY", json.dumps(s, ensure_ascii=False))
    out = a.out or str(ROOT / "eval" / f"results_{(a.model or config.CHAT_MODEL).replace(':','_').replace('/','_')}.json")
    json.dump({"summary": s, "rows": rows}, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
