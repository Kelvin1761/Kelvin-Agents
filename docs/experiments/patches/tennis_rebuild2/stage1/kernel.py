"""Exact BO3 distribution, standard advantage games and 7-point tiebreaks."""
from collections import defaultdict
from functools import lru_cache


def hold(p):
    # Win before deuce, plus reach deuce and win from deuce.
    q = 1 - p
    return p**4 * (1 + 4*q + 10*q*q) + 20*p**3*q**3 * p*p/(p*p+q*q)


def tiebreak(pa, pb, first):
    # At 6-6 every subsequent two points have one serve each; solve the
    # two-point deuce cycle analytically. first=0 means A serves first.
    @lru_cache(None)
    def f(a, b):
        if a >= 7 and a-b >= 2: return 1.0
        if b >= 7 and b-a >= 2: return 0.0
        if a == 6 and b == 6:
            x = prob(a+b); y = prob(a+b+1)
            return x*y / (x*y+(1-x)*(1-y))
        p = prob(a+b)
        return p*f(a+1,b)+(1-p)*f(a,b+1)
    def prob(n):
        server = first if n == 0 or ((n-1)//2)%2 == 1 else 1-first
        return pa if server == 0 else 1-pb
    return f(0,0)


def distribution(pa, pb):
    """Map (A sets, B sets, A games, B games) to probability.

    Each possible first server has weight 1/2. Tiebreak counts as one game,
    and its first server receives the next set's opening game.
    """
    if not 0 < pa < 1 or not 0 < pb < 1: raise ValueError('point probabilities must be strictly between 0 and 1')
    h = (hold(pa), 1-hold(pb))
    tb = (tiebreak(pa,pb,0), tiebreak(pa,pb,1))
    @lru_cache(None)
    def set_dist(first):
        active={(0,0):1.0}; end=defaultdict(float)
        while active:
            nxt=defaultdict(float)
            for (a,b),mass in active.items():
                server=(first+a+b)%2
                if a==6 and b==6:
                    end[(7,6,1-first)] += mass*tb[server]
                    end[(6,7,1-first)] += mass*(1-tb[server])
                    continue
                p=h[server]
                for x,y,pr in ((a+1,b,p),(a,b+1,1-p)):
                    if max(x,y)>=6 and abs(x-y)>=2:
                        end[(x,y,(first+x+y)%2)] += mass*pr
                    else: nxt[(x,y)]+=mass*pr
            active=nxt
        return tuple(end.items())
    states={(0,0,0,0,0):0.5,(0,0,0,0,1):0.5}; out=defaultdict(float)
    while states:
        nxt=defaultdict(float)
        for (sa,sb,ga,gb,first),mass in states.items():
            for (a,b,following),pr in set_dist(first):
                na,nb=sa+(a>b),sb+(b>a)
                key=(na,nb,ga+a,gb+b)
                if na==2 or nb==2: out[key]+=mass*pr
                else: nxt[(*key,following)]+=mass*pr
        states=nxt
    return dict(out)
