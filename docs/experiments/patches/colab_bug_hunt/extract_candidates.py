"""由 git 歷史抽候選：細 diff 嘅修正 commit（修正前函數）＋近 90 日冇改過嘅乾淨函數。"""
import ast, json, random, re, subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
def git(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, errors="replace").stdout
def funcs(src):
    try: tree = ast.parse(src)
    except (SyntaxError, ValueError): return []
    return [(n.name, min([n.lineno] + [d.lineno for d in n.decorator_list]), n.end_lineno)
            for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
def clean(text):
    out = []
    for l in text.split("\n"):
        l = re.sub(r"(^|\s)#.*$", "", l) if "#" in l and "'" not in l and '"' not in l else l
        l = re.sub(r"/Users/\w+|/Volumes/[^/\"']+", "<ROOT>", l).replace("WongChoiData", "<DATA>")
        out.append(l)
    return "\n".join(out)
def ok(path): return path.endswith(".py") and not re.search(r"test|docs/|scratch|archive|patches", path)
bugs, seen = [], set()
for sha in git("log", "origin/main", "--no-merges", "--since=2026-08-01", "--format=%H", "-i", "--grep=^fix").split():
    files = [l.split("\t") for l in git("diff-tree", "-r", "--no-commit-id", "--numstat", sha).splitlines()]
    py = [f for f in files if len(f) == 3 and ok(f[2]) and f[0] != "-" and int(f[1]) and int(f[0]) + int(f[1]) <= 24]
    for add, rem, path in py[:2]:
        diff = git("show", "--format=", "-U0", sha, "--", path)
        old = git("show", f"{sha}^:{path}")
        hits = [int(m.group(1)) for m in re.finditer(r"^@@ -(\d+)", diff, re.M)]
        fs = funcs(old)
        for h in hits:
            inside = [f for f in fs if f[1] <= h <= f[2] and 8 <= f[2] - f[1] <= 150]
            if inside:
                n, a, b = max(inside, key=lambda f: f[1])
                if (path, n) in seen: break
                seen.add((path, n))
                bugs.append(dict(sha=sha[:10], path=path, func=n, title=git("show", "-s", "--format=%s", sha).strip(),
                                 diff=diff[:3500], code=clean("\n".join(old.split("\n")[a - 1:b]))))
                break
rng = random.Random(20261222)
cutoff = time.time() - 90 * 86400
clean_c = []
paths = [p for p in git("ls-files").splitlines() if ok(p)]; rng.shuffle(paths)
lens = [b["code"].count("\n") for b in bugs]
for p in paths:
    if len(clean_c) >= 60: break
    src = (ROOT / p).read_text(errors="replace")
    fs = [f for f in funcs(src) if min(lens) <= f[2] - f[1] <= max(lens)]
    if not fs: continue
    times = [int(l.split()[1]) for l in git("blame", "--line-porcelain", p).splitlines() if l.startswith("committer-time ")]
    fs = [f for f in fs if max(times[f[1] - 1:f[2]] or [9e12]) < cutoff]
    if fs:
        n, a, b = rng.choice(fs)
        clean_c.append(dict(path=p, func=n, code=clean("\n".join(src.split("\n")[a - 1:b]))))
Path(sys.argv[1]).write_text(json.dumps(dict(bugs=bugs, clean=clean_c), ensure_ascii=False, indent=1))
print(len(bugs), "bug 候選", len(clean_c), "乾淨候選")
