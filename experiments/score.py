"""Score archived predictions against the subsequent synthetic visits (no model calls)."""
import json
from pathlib import Path
from statistics import median
from experiments.intent_replay import corpus, challenge


def score(outputs, visits, lease_seconds=45):
    next_hits = ready = actions = 0
    for item in outputs:
        index = item["visit_id"]-1
        target = item["result"]["target"]
        assert item["next_observed"] == visits[index+1][2]
        if not target:
            continue
        actions += 1
        next_hits += int(target == item["next_observed"])
        # Time starts at observation. The hypothetical lease begins at reply.
        # Exclude replies arriving after the first observed return to the target.
        delay = next((row[0]-visits[index][0] for row in visits[index+1:] if row[2] == target), None)
        if item["result"]["action"] == "retain" and delay is not None:
            ready += int(item["elapsed_s"] < delay <= item["elapsed_s"]+lease_seconds)
    return len(outputs), actions, next_hits, ready, round(median(o["elapsed_s"] for o in outputs), 2)


if __name__ == "__main__":
    print("case | visits | actions | next target hits | returns during possible lease | median seconds")
    for name in ("baseline", "prompt_only", "with_rules", "revised", "challenge_without", "challenge_with",
                 "challenge_without_2", "challenge_with_2", "challenge_without_3", "challenge_with_3"):
        path = Path(__file__).parent/"results"/(name+".json")
        rows = challenge()[0] if name.startswith("challenge") else corpus()[1]
        print(name, *score(json.loads(path.read_text(encoding="utf-8")), rows), sep=" | ")
