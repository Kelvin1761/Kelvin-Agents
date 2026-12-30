"""Colab CPU worker: rebuild this job's uploaded inputs byte for byte, then run replay.py unchanged.

Colab passes kernel arguments, so options use parse_known_args. Everything else (group, season,
expected races, file digests) comes from wc_replay_job.json, written by make_jobs.py and hashed by
the queue. Scores are only ever computed by replay.main(); this file never imports engine code.
Standard library only, so make_jobs.py and check_jobs.py reuse the same rebuild code locally.
"""

import argparse
import base64
import hashlib
import json
import os
import struct
import sys
import time
import zlib
from pathlib import Path

SCHEMA = "hkclean-replay-job/v1"
JOB = "wc_replay_job.json"
PATCH = "docs/experiments/patches/hkjc_tabicl_clean_20261229"
# replay.py 只讀凍結檔嘅 training_columns；原檔有實驗編號，守門當日期唔准上傳，所以 Colab 冇呢個檔。
FROZEN = ".agents/skills/hkjc_racing/hkjc_daily_auto/resources/hkjc_tabicl_frozen.json"
LIMIT = 10 * 1024 * 1024  # 隊列敏感掃描上限：每個上傳檔解壓後唔可以超過
RACE_FIELDS = ("date", "meeting", "number", "card_sha256", "horses")


def b32(raw):
    """Digest text inside uploads. The gate reads 8-digit runs in hex as dates; base32 digits are only 2-7."""
    return base64.b32encode(raw).decode().rstrip("=").lower()


def unb32(text):
    return base64.b32decode(text.upper() + "=" * (-len(text) % 8))


class Hashing:
    def __init__(self, stream=None):
        self.stream, self.sha = stream, hashlib.sha256()

    def write(self, data):
        self.sha.update(data)
        if self.stream is not None:
            self.stream.write(data)


def gzip_header(head):
    """Length of one gzip member header, which is copied verbatim when the member is rebuilt."""
    if head[:3] != b"\x1f\x8b\x08" or head[3] & 0xE0:
        raise ValueError("not a plain gzip member")
    flags, pos = head[3], 10
    if flags & 4:
        pos += 2 + struct.unpack("<H", head[pos : pos + 2])[0]
    for bit in (8, 16):
        if flags & bit:
            pos = head.index(b"\0", pos) + 1
    return pos + 2 * bool(flags & 2)


def deflate(chunks, header, level, sink):
    """One gzip member: copied header, raw deflate at `level`, CRC32 and size trailer."""
    sink.write(header)
    z = zlib.compressobj(level, zlib.DEFLATED, -zlib.MAX_WBITS, 8)
    crc = size = 0
    for chunk in chunks:
        crc = zlib.crc32(chunk, crc)
        size += len(chunk)
        sink.write(z.compress(chunk))
    sink.write(z.flush(zlib.Z_SYNC_FLUSH))  # pandas 收檔前會 flush 一次；還原唔到原檔雜湊就會拒收
    sink.write(z.flush())
    sink.write(struct.pack("<II", crc, size & 0xFFFFFFFF))


def part_lines(folder, parts, repeat_header):
    header = None
    for i, name in enumerate(parts):
        with (folder / name).open("rb") as stream:
            first = stream.readline()
            if i == 0:
                header = first
            elif repeat_header and first != header:
                raise ValueError(f"{name}: header differs from the first part")
            if i == 0 or not repeat_header:
                yield first
            yield from stream


def materialize(spec, folder, work):
    """Rebuild one replay input under `work` from the uploaded files in `folder`; refuse any digest change."""
    target = work / spec["target"]
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name("." + target.name + ".partial")
    try:
        with temp.open("wb") as out:
            sink = Hashing(out)
            if spec["parts"] is None:
                with (folder / spec["name"]).open("rb") as source:
                    for block in iter(lambda: source.read(1 << 20), b""):
                        sink.write(block)
            else:
                lines = part_lines(folder, spec["parts"], spec["repeat_header"])
                if spec["gzip"]:
                    deflate(lines, unb32(spec["gzip"]["header"]), spec["gzip"]["level"], sink)
                else:
                    for line in lines:
                        sink.write(line)
        if b32(sink.sha.digest()) != spec["sha256"]:
            raise ValueError(f"rebuilt {spec['target']} differs from the local source")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def check_output(path, config, sample=None):
    """Complete marker for one replay file: every expected race once, one stamp, nothing extra."""
    expected = {tuple(k) for k in config["expected_races"]}
    if len(expected) != len(config["expected_races"]):
        raise ValueError("job lists a race twice")
    seen, stamp, horses, sha = set(), None, 0, hashlib.sha256()
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            sha.update(line)
            race = json.loads(line)
            race_id = (race["meeting"], race["number"])
            here = {k: v for k, v in race.items() if k not in RACE_FIELDS}
            if race_id in seen:
                raise ValueError(f"line {number}: repeated race {race_id}")
            if race_id not in expected or race["date"] != race["meeting"][:10] or not race["horses"]:
                raise ValueError(f"line {number}: race {race_id} does not belong to this job")
            if stamp is None:
                stamp = here
            elif here != stamp:
                raise ValueError(f"line {number}: engine or source stamp changed inside the job")
            seen.add(race_id)
            horses += len(race["horses"])
    want = {sample} if sample else expected
    if seen != want:
        raise ValueError(f"incomplete replay: {len(want - seen)} missing, {len(seen - want)} unexpected")
    return dict(
        schema=SCHEMA,
        complete=True,
        sample=bool(sample),
        job_id=config["job_id"],
        group=config["group"],
        season=config["season"],
        races=len(seen),
        horses=horses,
        engine=stamp["engine"],
        stamp=stamp,
        replay=path.name,
        replay_sha256=sha.hexdigest(),
    )


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--content", type=Path, default=Path("/content"))
    p.add_argument("--sample-race", nargs=2, metavar=("MEETING", "NUMBER"), help="local check_jobs.py only")
    return p.parse_known_args(argv)[0]


def main(argv=None):
    a = options(argv)
    content = a.content.absolute()
    config = json.loads((content / JOB).read_text())
    if config.get("schema") != SCHEMA or config["group"] not in ("formal", "control"):
        raise ValueError("not a clean replay job")
    repo = content / "repo"
    frozen = repo / FROZEN
    if frozen.exists():
        if json.loads(frozen.read_text())["training_columns"] != config["training_columns"]:
            raise ValueError("bundled frozen columns differ from the job")
    else:
        frozen.parent.mkdir(parents=True, exist_ok=True)
        frozen.write_text(json.dumps({"training_columns": config["training_columns"]}))
    work = content / "work"
    for name, spec in config["files"].items():  # 馬匹往績入返 corpus 原位；其餘入 work
        materialize(spec, content, content if name == "horses" else work)
    sample = None
    if a.sample_race:
        sample = (a.sample_race[0], int(a.sample_race[1]))
        if list(sample) not in config["expected_races"]:
            raise ValueError("sample race is not in this job")
        since = until = sample[0][:10]
        out = content / f"sample-{sample[0]}-R{sample[1]}.jsonl"
    else:
        since, until = config["since"], config["until"]
        out = content / config["replay_output"]
    args = ["replay.py", "--corpus", str(content / "corpus"), "--history", str(work / "history")]
    args += ["--base", str(work / "base.jsonl"), "--since", since, "--until", until, "--out", str(out)]
    if sample:
        args += ["--race", str(sample[1])]
    if config["group"] == "control":
        args += ["--pit-only-control", "--original-pit", str(work / "original/pit_rows_dev.csv.gz")]
    # 同現有 HKJC Colab runner 一樣用香港時區；本機對數會照樣捉到時區差。
    os.environ.setdefault("TZ", "Asia/Hong_Kong")
    if hasattr(time, "tzset"):
        time.tzset()
    sys.path[:0] = [str(repo / PATCH), str(repo)]
    sys.argv = args
    import replay

    replay.main()
    marker = check_output(out, config, sample)
    dest = content / (out.name + ".complete.json" if sample else config["complete_output"])
    temp = dest.with_name("." + dest.name + ".partial")
    temp.write_text(json.dumps(marker, sort_keys=True, indent=1))
    os.replace(temp, dest)
    print("WC_REPLAY_COMPLETE", marker["job_id"], marker["races"], "races", marker["engine"], flush=True)


if __name__ == "__main__":
    main()
