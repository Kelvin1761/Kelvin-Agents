"""Deterministic source-position mutations; no files are modified here."""
import ast
import hashlib
import io
import random
import tokenize
from pathlib import Path

ENGINE = Path('.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine')
MODULES = ('scoring.py', '_leaves.py', 'run_style.py', 'draw_style.py', 'starts.py', 'market_history.py', 'performance_figure.py')


def generate(source, path):
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    def pos(line, byte_col):
        try:
            return starts[line - 1] + len(lines[line - 1].encode()[:byte_col].decode())
        except UnicodeDecodeError:
            return None
    tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    def token_pos(t):
        return starts[t.start[0]-1] + t.start[1]
    found = []
    def add(a, b, replacement, kind):
        if a is None or b is None:
            return
        before = source[a:b]
        if before == replacement:
            return
        identity = f'{path}:{a}:{b}:{kind}:{before}:{replacement}'
        found.append(dict(id=hashlib.sha256(identity.encode()).hexdigest()[:20], file=str(path), line=source.count('\n', 0, a)+1, start=a, end=b, original=before, replacement=replacement, kind=kind, source_sha256=hashlib.sha256(source.encode()).hexdigest()))
    def op_between(left, right, symbols, kind):
        lo, hi = pos(left.end_lineno, left.end_col_offset), pos(right.lineno, right.col_offset)
        if lo is None or hi is None:
            return
        for t in tokens:
            p = token_pos(t)
            if lo <= p < hi and t.string in symbols:
                add(p, p + len(t.string), symbols[t.string], kind)
                return
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare):
            operands = [n.left] + n.comparators
            for i, op in enumerate(n.ops):
                if isinstance(op, (ast.Lt, ast.LtE)):
                    text = ast.get_source_segment(source, n) or ''
                    kind = 'date_compare' if 'date' in text.lower() and isinstance(op, ast.Lt) else 'compare'
                    op_between(operands[i], operands[i+1], {'<':'<=', '<=':'<'}, kind)
        elif isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
            op_between(n.left, n.right, {'+':'-', '-':'+'}, 'arithmetic')
        elif isinstance(n, ast.BoolOp):
            for left, right in zip(n.values, n.values[1:]):
                op_between(left, right, {'and':'or', 'or':'and'}, 'boolean')
        elif isinstance(n, ast.Constant) and type(n.value) in (int, float) and n.value != 0:
            a, b = pos(n.lineno, n.col_offset), pos(n.end_lineno, n.end_col_offset)
            if a is not None and b is not None:
                add(a, b, f'({source[a:b]} * 1.1)', 'constant')
        elif isinstance(n, ast.Return) and n.value is not None:
            add(pos(n.value.lineno, n.value.col_offset), pos(n.value.end_lineno, n.value.end_col_offset), '60', 'return_60')
    result = []
    for m in found:
        try:
            ast.parse(apply(source, m))
        except SyntaxError:
            continue
        result.append(m)
    return sorted(result, key=lambda m: (m['start'], m['kind'], m['id']))


def apply(source, mutant):
    if hashlib.sha256(source.encode()).hexdigest() != mutant['source_sha256']:
        raise ValueError('source changed since mutant generation')
    a, b = mutant['start'], mutant['end']
    if source[a:b] != mutant['original']:
        raise ValueError('source position mismatch')
    return source[:a] + mutant['replacement'] + source[b:]


def sample(root, seed=20261222, limit=40):
    all_mutants = []
    for name in MODULES:
        path = ENGINE / name
        mutants = generate((root / path).read_text(), path)
        rng = random.Random(f'{seed}:{name}')
        all_mutants.extend(sorted(rng.sample(mutants, min(limit, len(mutants))), key=lambda m: m['id']))
    return all_mutants
