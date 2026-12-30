"""Join a complete versioned engine replay by meeting, race and HKJC ID. No partial promotion."""

import argparse
import gzip
import hashlib
import json
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from rebuild import CLEAN_VERSION, FROZEN, ROOT, OUT, digest, dev, publish_dir
from engine_fingerprint import local

KEY = ["date", "race", "n"]


def verified(path, manifest):
    if digest(path) != manifest["sha256"][path.name]:
        raise ValueError(f"source digest mismatch: {path}")
    return pd.read_csv(path)


def replay_engine(proof):
    """Engine stamp the replay lines must carry. The upload sanitizer strips comment fields from three
    resources, so the Colab stamp differs from local(); it is accepted only with collect.py's proof."""
    here = local()
    if proof is None:
        return here, {}
    if proof["local"] != here:
        raise ValueError("local engine changed since the jobs were packed")
    if proof["sampled_races"] < 12 or proof["sample_differences"] != 0:
        raise ValueError("no matching local/Colab race samples for the uploaded engine")
    return proof["colab"], {"engine_proof": proof}


def assemble(path, control=False, proof=None):
    engine, provenance = replay_engine(proof)
    tables = OUT / "tables"
    manifest = json.loads((tables / "manifest.json").read_text())
    features = verified(tables / "gap_market.csv.gz", manifest)
    keys = verified(tables / "runner_keys.csv.gz", manifest)
    ids = features[KEY].merge(keys, validate="one_to_one").set_index(["meeting", "number", "n"])
    if len(ids) != len(features):
        raise ValueError("unpaired field")
    cards = OUT / "dev-cards.jsonl.gz"
    if digest(cards) != manifest["source_sha256"][str(cards)]:
        raise ValueError("card cache no longer matches the table")
    with gzip.open(cards, "rt") as stream:
        card_hashes = {
            (meeting, n): hashlib.sha256(text.encode()).hexdigest()
            for meeting, n, text in map(json.loads, stream)
        }
    market = digest(OUT / "history/market_complete.json")
    from rebuild import DATA, PACK

    pit = digest(DATA / "pit_rows_dev.csv.gz" if control else OUT / "history/pit_rows_dev.csv.gz")
    version = dict(
        engine=engine,
        feature_version=CLEAN_VERSION,
        market=market,
        run_style=digest(PACK / "HKJC_Sections/run_style.json" if control else OUT / "auxiliary/run_style_complete.json"),
        pit=pit,
        base=digest(ROOT / "results/base.jsonl"),
    )
    columns = json.loads(FROZEN.read_text())["training_columns"]
    projected = ["raw", "debut", *(c for c in columns if c.startswith(("m_", "f_")))]
    rows, races = [], set()
    with path.open() as stream:
        for line in stream:
            r = json.loads(line)
            day = dev(r["date"])
            key = (r["meeting"], r["number"])
            if any(r[k] != v for k, v in version.items()) or key in races:
                raise ValueError("duplicate race or wrong engine/PIT/version")
            if r.get("card_sha256") != card_hashes[key]:
                raise ValueError("replay used different racecard bytes")
            races.add(key)
            for h in r["horses"]:
                ref = ids.loc[(*key, h["n"])]
                if ref.id != h["id"] or ref.date != day:
                    raise ValueError(f"wrong horse/date {key} #{h['n']}")
                if not all(c[2:] in h["m"] for c in projected if c.startswith("m_")) or not isinstance(
                    h["debut"], bool
                ):
                    raise ValueError("incomplete replay engine fields")
                row = dict(
                    race=ref.race,
                    date=day,
                    n=h["n"],
                    pos=h["pos"],
                    raw=h["raw"],
                    debut=float(h["debut"]),
                    blend_raw=h["blend_raw"],
                )
                row.update({"m_" + k: v for k, v in h["m"].items()})
                row.update({"f_" + k: v for k, v in h["f"].items() if isinstance(v, (int, float))})
                rows.append(row)
    scored = pd.DataFrame(rows).reindex(columns=[*KEY, "pos", "blend_raw", *projected])
    fused = features.merge(
        scored, on=KEY, how="left", sort=False, indicator=True, validate="one_to_one", suffixes=("_old", "")
    )
    if (
        len(scored) != len(features)
        or races != set(zip(keys.meeting, keys.number))
        or not fused[KEY].equals(features[KEY])
        or not fused._merge.eq("both").all()
        or not fused.pos.eq(fused.pos_old).all()
        or not np.isfinite(fused[["raw", "blend_raw"]]).all().all()
    ):
        raise ValueError("replay coverage, positions or scores incomplete")
    name = "engine_pit_control" if control else "clean"
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        dest = Path(temp) / name
        dest.mkdir()
        opts = dict(index=False, compression={"method": "gzip", "mtime": 0})
        fused[columns].to_csv(dest / "features.csv.gz", **opts)
        fused[[*KEY, "blend_raw"]].to_csv(dest / "blend_raw.csv.gz", **opts)
        pieces = []
        for c in projected:
            old, new = fused[c + "_old"], fused[c]
            ix = ~(old.eq(new) | (old.isna() & new.isna()))
            pieces.append(fused.loc[ix, KEY].assign(field=c, old=old[ix], new=new[ix]))
        pd.concat(pieces).to_csv(dest / "engine_row_diff.csv.gz", **opts)
        version.update(
            **provenance,
            rows=len(fused),
            races=len(races),
            replay=digest(path),
            sha256={f.name: digest(f) for f in dest.iterdir()},
        )
        (dest / "manifest.json").write_text(json.dumps(version, sort_keys=True, indent=2))
        publish_dir(dest, OUT / name)
    print(name, len(fused), len(races))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("replay", type=Path)
    p.add_argument("--pit-only-control", action="store_true")
    a = p.parse_args()
    assemble(a.replay, a.pit_only_control)
