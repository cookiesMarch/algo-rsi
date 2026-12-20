"""ALNS priorities. All time and distance inputs use integer tenths unless normalised."""


def parameters(customers, mean_window):
    """Return neighbour count, removal minimum and maximum, and local passes."""
    # EVOLVE-BLOCK-START: parameters
    return 32, 10, 40, 1
    # EVOLVE-BLOCK-END: parameters


def construct(extra, delay, slack):
    """Smaller values win among feasible insertions."""
    # EVOLVE-BLOCK-START: construct
    return extra + 0.15 * delay
    # EVOLVE-BLOCK-END: construct


def destroy(space, window, demand):
    """Related removal. Lower = more related. All three inputs are normalised."""
    # EVOLVE-BLOCK-START: destroy
    return 0.5 * space + 0.35 * window + 0.15 * demand
    # EVOLVE-BLOCK-END: destroy


def repair(extra, regret, single, use_regret, slack):
    """Lowest priority value first. A single option has no alternative."""
    # EVOLVE-BLOCK-START: repair
    return (-100000000 if single else -regret) if use_regret else extra
    # EVOLVE-BLOCK-END: repair


def local_search(move, before, after, progress):
    """Move 0 = relocate, 1 = swap, 2 = 2-opt. Feasibility checked by host."""
    # EVOLVE-BLOCK-START: local_search
    return after < before
    # EVOLVE-BLOCK-END: local_search


def acceptance(loss, threshold, progress, stale):
    """Metropolis threshold is -temperature times log of a uniform draw."""
    # EVOLVE-BLOCK-START: acceptance
    return loss <= threshold
    # EVOLVE-BLOCK-END: acceptance


def selection(weight, reward, progress):
    """Update the sampled operator's weight. Reward is 8, 4, 1 or 0."""
    # EVOLVE-BLOCK-START: selection
    return 0.8 * weight + 0.2 * reward
    # EVOLVE-BLOCK-END: selection
