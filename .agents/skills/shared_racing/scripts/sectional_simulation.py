"""Synthetic paired sensitivity of a new, correlated feature. No files or real data."""
import json
import math

SEED = 771631
REPEATS = 2048
DAYS, FIELDS, RUNNERS = 60, 40, 10
BLOCK = 128
SCALE = .10


def dimensions():
    for corr in (0., .8):
        for missing in ("independent", "selective"):
            for reliability in (.25, .75):
                for effect in (0., .05, .10, .20):
                    yield corr, missing, reliability, effect


def normalize(x, observed, torch):
    count = observed.sum(-1, keepdim=True)
    centered = (x - (x * observed).sum(-1, keepdim=True) / count.clamp_min(1)) * observed
    std = (centered.square().sum(-1, keepdim=True) / count.clamp_min(1)).sqrt()
    return torch.where((std > 1e-5) & (count >= 3), centered / std.clamp_min(1e-5), 0.)


def run(corr, missing, reliability, effect, device, repeats=REPEATS):
    """Simulate whole test windows. Day conditions affect observation and feature strength."""
    import torch
    fields = []
    for start in range(0, repeats, BLOCK):
        b = min(BLOCK, repeats-start)
        shape = (b, DAYS, FIELDS, RUNNERS)
        base = torch.randn(shape, device=device)
        extra = torch.randn(shape, device=device)
        noise = torch.randn(shape, device=device)
        condition = torch.randn((b, DAYS, 1, 1), device=device)
        signal = math.sqrt(reliability)*extra + math.sqrt(1-reliability)*noise
        proxy = corr*base + math.sqrt(1-corr**2)*signal
        # Selective absence depends only on information available at decision time.
        coverage = .80 if missing == "independent" else torch.sigmoid(.35 + .90*base + .60*condition)
        seen = torch.rand(shape, device=device) < coverage
        # Same scale for observed runners. Remove overlap by within-field
        # projection without access to the latent component, result or future days.
        x = normalize(base, seen, torch)
        z = normalize(proxy, seen, torch)
        slope = (x*z).sum(-1, keepdim=True) / x.square().sum(-1, keepdim=True).clamp_min(1)
        residual = normalize(z - slope*x, seen, torch)
        strength = base + (effect + .035*condition)*extra
        noise_rank = -torch.empty_like(base).exponential_().log_()
        result = (strength + noise_rank).topk(3, dim=-1).indices
        win = result[..., 0:1]
        def loss(score):
            return -score.log_softmax(-1).gather(-1, win).squeeze(-1)
        base_loss = loss(base)
        top = base.argmax(-1, keepdim=True)
        hit = (result == top).any(-1).float()
        scale = SCALE * base.std(-1, keepdim=True, unbiased=False)
        daily = [seen.float().mean((-1, -2))]
        for feature in (z, residual):
            candidate = base + scale * feature
            if not torch.equal(candidate[~seen], base[~seen]):
                raise AssertionError("missing feature changed a score")
            pick = candidate.argmax(-1, keepdim=True)
            daily.extend(((loss(candidate) - base_loss).mean(-1),
                          ((result == pick).any(-1).float()-hit).mean(-1),
                          (pick != top).float().mean((-1, -2))))
        fields.append(torch.stack(daily, dim=-1))
    result = torch.cat(fields, dim=0).double()
    if not torch.isfinite(result).all():
        raise ValueError("nonfinite simulation")
    report = dict(corr=corr, missing=missing, reliability=reliability, effect=effect,
                  observed=result[..., 0].mean().item())
    for column, name in ((1, "raw"), (4, "residual")):
        loss = result[..., column]
        mean = loss.mean(1)
        se = loss.std(1) / math.sqrt(DAYS)
        report[name] = dict(delta_log_loss=mean.mean().item(),
                            change_top3_pp=100*result[..., column+1].mean().item(),
                            leader_switch_fraction=result[..., column+2].mean().item(),
                            better_fraction=(mean < 0).double().mean().item(),
                            two_se_fraction=(mean + 2*se < 0).double().mean().item())
    return report


if __name__ == "__main__":
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("GPU required for the full synthetic grid")
    torch.manual_seed(SEED)
    rows = [run(*args, "cuda") for args in dimensions()]
    if any(min(r[k]["delta_log_loss"] for k in ("raw", "residual")) < -.0005
           for r in rows if r["effect"] == 0):
        raise AssertionError("null calibration sanity check")
    print("SEC_RESULT " + json.dumps(dict(seed=SEED, repeats=REPEATS, days=DAYS,
          fields_per_day=FIELDS, runners=RUNNERS, simulated_fields=REPEATS*DAYS*FIELDS*len(rows), rows=rows),
          separators=(",", ":"), allow_nan=False))
