"""EXP-20261220-45. Reproducible paired race-day block intervals.

Input is a fixed list of 352 anonymous days. Each comparison has
(opportunities, alternative total returns, control total returns).
No code, labels, paths or per-runner records are accepted as input.
"""

import math
import json

SEED = 2026122045
SIZES = (1, 8)
DRAWS = 524288
TAILS = (0.025 / 8, 0.025, 0.5, 0.975, 1 - 0.025 / 8)


def validate(matrix):
    if type(matrix) is not list or len(matrix) != 352:
        raise ValueError("unexpected development dates")
    totals = [0] * 8
    for row in matrix:
        if type(row) is not list or len(row) != 24:
            raise ValueError("invalid daily summary")
        for k in range(8):
            n, x, y = row[3 * k : 3 * k + 3]
            if (
                type(n) is not int
                or not 0 <= n <= (1 if k >= 6 else 14)
                or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 or v > 100000 * n for v in (x, y))
            ):
                raise ValueError("invalid measure")
            if 3 <= k <= 5 and any(v > u + 1e-9 for v, u in zip((n, x, y), row[3 * k - 9 : 3 * k - 6])):
                raise ValueError("invalid subset")
            totals[k] += n
        if row[18] != row[21] or row[22] not in (0, 1) or not 0 <= row[23] <= 1:
            raise ValueError("invalid daily unit comparison")
        if bool(row[19]) != bool(row[22]) or bool(row[20]) != bool(row[23]):
            raise ValueError("daily win and return disagree")
    if totals[0] != 2633 or totals[2] != 2633 or not 0 < totals[1] <= 2633:
        raise ValueError("wrong sample size")
    if any(n <= 0 for n in totals):
        raise ValueError("empty comparison")
    return totals


def interval(matrix, device="cuda", draws=DRAWS):
    validate(matrix)
    import torch

    data = torch.tensor(matrix, dtype=torch.float64, device=device)
    totals = data.view(len(matrix), 8, 3).sum(dim=0)
    gen = torch.Generator(device=device).manual_seed(SEED)
    levels = torch.tensor(TAILS, device=device, dtype=torch.float64)
    output = {"seed": SEED, "draws": draws, "device": str(device), "totals": totals.tolist()}
    for size in SIZES:
        # 352 is divisible by both block sizes. One draw chooses full paired
        # blocks, then expands the same chosen blocks across all eight columns.
        if len(matrix) % size:
            raise ValueError("non-integral block count")
        grouped = sum(data.roll(-i, 0) for i in range(size))
        n_blocks = len(matrix) // size
        batches = []
        for start in range(0, draws, 4096):
            batch = min(4096, draws - start)
            selected = torch.randint(len(matrix), (batch, n_blocks), device=device, generator=gen)
            sums = grouped[selected].sum(1).reshape(batch, 8, 3)
            pairs = (sums[:, :, 1] - sums[:, :, 2]) / sums[:, :, 0]
            batches.append(pairs)
        results = []
        for sample in torch.cat(batches).unbind(1):
            good = sample[torch.isfinite(sample)]
            results.append(
                {"empty": draws - len(good), "q": torch.quantile(good, levels).tolist() if len(good) else None}
            )
        output[str(size)] = results
    return output


if __name__ == "__main__":
    matrix = None
    if matrix is None:
        raise SystemExit("use approved anonymous development aggregates only")
    print("WC_PAIRS " + json.dumps(interval(matrix), allow_nan=False), flush=True)
