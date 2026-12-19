"""Block bootstrap for six public-development section measures, sums only."""
import json
import math

LABELS = ("first", "middle", "last")


def validate(payload):
    if not isinstance(payload, list) or len(payload) != 18:
        raise ValueError("unexpected sample")
    for row in payload:
        if (not isinstance(row, list) or len(row) != 28 or type(row[0]) is not int
                or not 1 <= row[0] <= 105 or any(type(x) not in (int,float) or not math.isfinite(x)
                                                  or abs(x) > 105 for x in row[1:])):
            raise ValueError("invalid moments")
    if sum(x[0] for x in payload) != 105:
        raise ValueError("unexpected observations")


def partial(sums):
    """Remove both *previous* covariates by a two-dimensional Schur complement."""
    import torch
    n, s = sums[:, :1], sums[:, 1:7]
    c = sums.new_zeros((len(sums), 6, 6))
    i, j = torch.triu_indices(6, 6, device=sums.device)
    c[:,i,j] = sums[:,7:]
    c[:,j,i] = sums[:,7:]
    c -= s[:,:,None] * s[:,None,:] / n[:,:,None]
    out = []
    for t in range(3):
        u, v = [k for k in range(3) if k != t]
        a, b, d = c[:,u,u], c[:,u,v], c[:,v,v]
        det = a*d-b*b

        def residual(x, y):
            xy = c[:,x,u]*(d*c[:,u,y]-b*c[:,v,y]) + c[:,x,v]*(a*c[:,v,y]-b*c[:,u,y])
            return c[:,x,y] - xy/det

        xx, yy, xy = residual(t,t), residual(t+3,t+3), residual(t,t+3)
        ok = ((n[:,0] > 3) & (a > 1e-14) & (d > 1e-14) & (det > 1e-12*a*d)
              & (xx > 1e-14) & (yy > 1e-14))
        score = xy/torch.sqrt(xx*yy)
        out.append(torch.where(ok & torch.isfinite(score) & (score.abs() <= 1+1e-10),
                               score.clamp(-1,1), float("nan")))
    return torch.stack(out, dim=1)


def interval(payload, *, device="cuda", draws=524288):
    import torch
    validate(payload)
    x = torch.tensor(payload, device=device, dtype=torch.float64)
    seed = 2026122041
    gen = torch.Generator(device=device).manual_seed(seed)
    summary = {"seed":seed, "draws":draws, "device":str(device), "actual":partial(x.sum(0)[None,:])[0].tolist()}
    levels = torch.tensor([.025,.5,.975],device=device,dtype=x.dtype)
    for size in (1,3):
        samples = []
        blocks = sum(torch.roll(x,-i,dims=0) for i in range(size))
        for start in range(0,draws,8192):
            ix = torch.randint(18,(min(8192,draws-start),18//size),generator=gen,device=device)
            samples.append(partial(blocks[ix].sum(1)))
        table = {}
        for name, value in zip(LABELS, torch.cat(samples).unbind(1)):
            good = value[torch.isfinite(value)]
            table[name] = {"missing": draws-len(good),
                           "quantiles": torch.quantile(good,levels).tolist() if len(good) else None}
        summary[str(size)] = table
    return summary


if __name__ == "__main__":
    payload = None
    if payload is None:
        raise SystemExit("no approved input")
    print("WC_STAGES " + json.dumps(interval(payload),allow_nan=False),flush=True)
