#!/usr/bin/env python3
"""Reproduce the ccore/Inkling-2-Mini-3D-Coder README demos via llama.cpp.

Conditions matched to the model card: temperature 0.9, the card's demo seeds,
64K-class outputs (max_tokens 45000 — the card's outputs run 19-38K tokens).
Outputs land in hf-console/data/samples/ (gitignored): full JSON + extracted
.html for direct browser opening + a JSONL manifest with token stats.
"""

import json
import time
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:8001/v1/chat/completions"
SYSTEM = (
    "Use only the Three.js core ES module from "
    "https://cdnjs.cloudflare.com/ajax/libs/three.js/0.160.0/three.module.min.js. "
    "Do not import addons or legacy examples/js paths; implement any camera "
    "controls directly inside the HTML."
)
OUT = Path("/trunk/ai/hf-console/data/samples")
OUT.mkdir(parents=True, exist_ok=True)
MANIFEST = OUT / "manifest.jsonl"

SAMPLES = [
    # (slug, seed, temperature, prompt) — seeds/temp per the model card demos
    ("01-voxel-red-panda", 67, 0.9, "A voxel red panda"),
    ("02-family-home-cutaway", 67, 0.9,
     "A cutaway view of a two-story family home with a central staircase, "
     "furnished rooms on both floors, and a small garden."),
    ("03-manhattan-diorama", 65, 0.9,
     "A Manhattan diorama with a street grid, Central Park, and the Brooklyn Bridge."),
    ("04-mars-cargo-landing", 66, 0.9,
     "A Mars cargo landing zone with cargo decks, loading cranes, a rover, "
     "and a central habitat dome."),
    ("05-ganges-temple-night", 64, 0.9,
     "Night scene on the stone ghats of the Ganges in a north Indian city. "
     "A Shiva temple on the bank: tiered stone shikhara with a brass finial, "
     "a columned open mandapa hall, and a nandi statue facing the sanctum. "
     "Wide stone stairs descend from the temple porch to the water. Rows of "
     "clay diya lamps and hanging brass lanterns line the stairs and ghats, "
     "their warm amber glow reflecting on the river. Full moon high and to the "
     "right casts cool blue moonlight and long shadows; stars in a deep blue "
     "sky. Dozens of small devotee figures: some climbing the stairs, some "
     "lighting diyas, a group around an aarti fire platform at the water's "
     "edge with rising smoke. Two wooden boats with lanterns float on gently "
     "rippling water in the foreground. Warm lamp glow contrasts the cool "
     "moonlight. Slow orbiting camera, interactive zoom."),
]


def generate(slug, seed, temperature, prompt):
    body = json.dumps({
        "model": "ccore/Inkling-2-Mini-3D-Coder",
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 45000,
        "temperature": temperature,
        "seed": seed,
    }).encode()
    req = urllib.request.Request(
        API, data=body, headers={"Content-Type": "application/json"}
    )
    started = time.time()
    with urllib.request.urlopen(req, timeout=3600) as r:
        data = json.loads(r.read())
    elapsed = time.time() - started
    msg = data["choices"][0]["message"]
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    usage = data.get("usage", {})
    stats = {
        "slug": slug,
        "seed": seed,
        "temperature": temperature,
        "finish": data["choices"][0].get("finish_reason"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_chars": len(reasoning),
        "content_chars": len(content),
        "html_valid": "<html" in content.lower() and "three.module.min.js" in content,
        "seconds": round(elapsed, 1),
        "tok_per_s": round((usage.get("completion_tokens") or 0) / elapsed, 1)
        if elapsed else None,
    }
    (OUT / f"{slug}.json").write_text(json.dumps(data, indent=1))
    (OUT / f"{slug}.html").write_text(content)
    with open(MANIFEST, "a") as f:
        f.write(json.dumps(stats) + "\n")
    return stats


if __name__ == "__main__":
    import sys

    only = set(sys.argv[1:])  # optional: rerun specific slugs
    for slug, seed, temp, prompt in SAMPLES:
        if only and slug not in only:
            continue
        print(f"→ {slug} (seed {seed}, temp {temp}) …", flush=True)
        try:
            stats = generate(slug, seed, temp, prompt)
            print("  ", json.dumps(stats), flush=True)
        except Exception as e:  # noqa: BLE001 — keep the batch running
            print(f"   FAILED: {e}", flush=True)
            with open(MANIFEST, "a") as f:
                f.write(json.dumps({"slug": slug, "error": str(e)[:300]}) + "\n")
    print("BATCH COMPLETE", flush=True)
