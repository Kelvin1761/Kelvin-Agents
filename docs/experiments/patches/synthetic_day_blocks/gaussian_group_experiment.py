"""Independent Gaussian null experiment. No input files, no external data."""
import json
import math
from statistics import NormalDist

SEED = 2026122081
LEVELS = (.005, .01, .05)
CORRELATIONS = (0., .10, .35)
N_BATCHES, REPLICATES, DRAWS = 512, 256, 8191
GROUPS, WIDTH = 32, 4


def simulate():
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("GPU required for large synthetic experiment")
    device = torch.device("cuda")
    dtype = torch.float64
    rng = torch.Generator(device=device).manual_seed(SEED)
    def noise(*shape):
        return torch.randn(*shape, device=device, dtype=dtype, generator=rng)

    def flip(samples):
        signs = torch.randint(2, (samples.shape[1], DRAWS), device=device, generator=rng,
                              dtype=torch.int8).to(dtype).mul_(2).sub_(1)
        z = samples @ signs
        above = (z >= samples.sum(dim=1, keepdim=True) - 1e-11).sum(dim=1)
        return (above.to(dtype) + 1.) / (DRAWS + 1)

    size = GROUPS * WIDTH
    thresholds = torch.tensor(LEVELS, device=device, dtype=dtype)
    critical = torch.tensor([NormalDist().inv_cdf(1 - x) for x in LEVELS], device=device, dtype=dtype)
    data = {}
    for rho in CORRELATIONS:
        records, moments = [], []
        sigma = math.sqrt(size*(1 + (WIDTH - 1)*rho))
        for _ in range(N_BATCHES):
            common = noise(REPLICATES, GROUPS, 1)
            independent = noise(REPLICATES, GROUPS, WIDTH)
            sample = math.sqrt(rho)*common + math.sqrt(1-rho)*independent
            z = sample.sum(dim=(1,2)) / sigma
            single = flip(sample.flatten(1))
            block = flip(sample.sum(dim=2))
            test = torch.stack([single[:,None] <= thresholds, block[:,None] <= thresholds,
                                z[:,None] >= critical])
            records.append(test.to(dtype).mean(dim=1))
            moments.append(torch.stack((z.mean(), z.square().mean())))
        values = torch.stack(records)
        data[str(rho)] = {"rate":values.mean(0).tolist(),
                          "se":(values.std(0)/math.sqrt(N_BATCHES)).tolist(),
                          "normalized_moments":torch.stack(moments).mean(0).tolist()}
    return {"gpu":torch.cuda.get_device_name(), "seed":SEED, "levels":LEVELS,
            "batches":N_BATCHES, "replicates":REPLICATES, "draws":DRAWS,
            "methods":["single","group","known"], "results":data}


if __name__ == "__main__":
    print("GAUSSIAN_GROUPS", json.dumps(simulate(),sort_keys=True, allow_nan=False))
