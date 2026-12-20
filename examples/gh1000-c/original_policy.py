"""ALNS priorities. All time and distance inputs use integer tenths unless normalised."""


def parameters(customers, mean_window):
    """Return neighbour count, removal minimum and maximum, and local passes."""
    return 32, 10, 40, 1


def construct(extra, delay, slack):
    """Smaller values win among feasible insertions."""
    return extra + 0.15 * delay


def destroy(space, window, demand):
    """Related removal. Lower = more related. All three inputs are normalised."""
    return 0.5 * space + 0.35 * window + 0.15 * demand


def repair(extra, regret, single, use_regret, slack):
    """Lowest priority value first. A single option has no alternative."""
    return (-100000000 if single else -regret) if use_regret else extra


def local_search(move, before, after, progress):
    """Move 0 = relocate, 1 = swap, 2 = 2-opt. Feasibility checked by host."""
    return after < before


def acceptance(loss, threshold, progress, stale):
    """Metropolis threshold is -temperature times log of a uniform draw."""
    return loss <= threshold


def selection(weight, reward, progress):
    """Update the sampled operator's weight. Reward is 8, 4, 1 or 0."""
    return 0.8 * weight + 0.2 * reward
