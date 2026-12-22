"""Poland Power Pulse - translate_backlog.py v2.0 (18 Dec 2026)
On-demand job: translates EVERY Polish headline and summary in data/signals.json that has no verified English translation.
Uses translator.py (Azure -> Google -> MyMemory -> Lingva; every answer is checked to be English, so Polish text can never be
stored as a "translation"). Polish originals are kept in title_pl / summary_pl. Safe to re-run; progress is saved every batch."""
import json, os, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import translator as tr
from scope import looks_polish

DATA = Path(__file__).resolve().parent.parent / "data" / "signals.json"
BUDGET = float(os.environ.get("PPP_TRANSLATE_MINUTES") or "40") * 60
T0 = time.time()


def save(doc):
    tmp = DATA.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(DATA)


def main():
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    sigs = doc.get("signals", [])
    if not tr.name():
        print("No translation provider available"); return
    print("Translators:", tr.name())
    todo = [s for s in sigs if s.get("lang") == "pl" and (not s.get("translated") or looks_polish(s.get("summary", "")))]
    todo.sort(key=lambda s: s.get("date", ""), reverse=True)
    print(f"{len(todo)} Polish items to translate")
    done = 0
    for i in range(0, len(todo), 30):
        if time.time() - T0 > BUDGET:
            break
        chunk = todo[i:i + 30]
        heads = tr.translate([x.get("title_pl") or x.get("title", "") for x in chunk])
        if not heads:
            print("Translation unavailable - stopping"); break
        for x, h in zip(chunk, heads):
            if h and not x.get("translated"):
                x["title_pl"] = x.get("title_pl") or x.get("title", "")
                x["title"], x["translated"] = h, True
                x.pop("tr_pending", None)
                done += 1
        sums = [(x.get("summary_pl") or (x.get("summary") if looks_polish(x.get("summary", "")) else "")) for x in chunk]
        if any(sums):
            res = tr.translate(sums)
            for x, s_pl, r in zip(chunk, sums, res or [None] * len(chunk)):
                if s_pl and r:
                    x["summary_pl"], x["summary"] = s_pl, r
                elif s_pl and looks_polish(x.get("summary", "")):
                    x["summary"] = ""              # never leave Polish in the English field
        save(doc)
        print(f"  {min(i + 30, len(todo))}/{len(todo)} · translated so far {done}")
    left = sum(1 for s in sigs if s.get("lang") == "pl" and not s.get("translated"))
    print(f"Done: {done} translated · {left} Polish items still waiting · stats {tr.stats()}")


if __name__ == "__main__":
    main()
