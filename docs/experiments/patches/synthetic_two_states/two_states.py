"""Synthetic two-state categorical rankings. No external inputs, files or network."""
import json
import torch


def pairs(p, i, j):
    a, b = p[:, i], p[:, j]
    return (a * b) * (1 / (1 - a) + 1 / (1 - b))


@torch.inference_mode()
def experiment(device, size=262144, batch=8192):
    assert size % batch == 0
    torch.manual_seed(21081)
    results = {}
    for n in (6, 10, 14):
        ix, jx = torch.triu_indices(n, n, offset=1, device=device)
        rows = torch.zeros((4, 5, 8), device=device, dtype=torch.float64)
        invariant = torch.zeros((), device=device, dtype=torch.float64)
        for _ in range(size // batch):
            base = torch.randn((batch, n), dtype=torch.float64, device=device)
            p = torch.softmax(base, dim=1).sort(dim=1, descending=True).values
            labels = torch.where(torch.rand_like(p).argsort(dim=1) < n // 2, 1., -1.).to(p.dtype)
            z = (labels - (p * labels).sum(dim=1, keepdim=True)) / 2
            together = (labels[:, ix] == labels[:, jx])
            nominal = pairs(p, ix, jx)
            first = torch.arange(ix.numel(), device=device).unsqueeze(0) == 0
            masks = (torch.ones_like(together), together, ~together, first & together, first & ~together)
            for step in range(4):
                x = p * (1 + (step / 4) * z)
                y = p * (1 - (step / 4) * z)
                exact = 0.5 * (pairs(x, ix, jx) + pairs(y, ix, jx))
                for err in (x.sum(1)-1, y.sum(1)-1, nominal.sum(1)-1,
                            (x+y)/2-p, exact.sum(1)-1):
                    invariant = torch.maximum(invariant, err.abs().max())
                bad5 = (nominal * 0.95 > exact)
                bad8 = (nominal * 0.92 > exact)
                for index, mask in enumerate(masks):
                    mass = nominal * mask
                    moments = (mask.sum(), mass.sum(), (exact * mask).sum(),
                               (mask & bad5).sum(), (mask & bad8).sum(),
                               (mass * bad5).sum(), (mass * bad8).sum(),
                               ((exact - nominal).abs() * mask).sum())
                    rows[step, index] += torch.stack(moments)
        assert invariant.item() < 1e-10
        assert not torch.count_nonzero(rows[0, :, 3:])
        assert torch.all(rows[:, 0, 0] == size * n * (n-1) // 2)
        assert torch.all(rows[:, 3:, 0].sum(1) == size)
        results[n] = dict(error=invariant.item(), moments=rows.tolist())
    return dict(n=size, rows=results)


if __name__ == "__main__":
    assert torch.cuda.is_available()
    data = experiment("cuda")
    data["gpu"] = torch.cuda.get_device_name(0)
    print("TWO_STATES", json.dumps(data, allow_nan=False))
