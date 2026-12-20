"""Experiment B. Only these policy regions may evolve. Keep the public signatures."""

from pyvrp import IteratedLocalSearchParams, SolveParams
from pyvrp.search import NeighbourhoodParams, PerturbationParams


def configure(data, observer):
    # EVOLVE-BLOCK-START: parameters
    return SolveParams(
        ils=IteratedLocalSearchParams(
            history_length=300,
            num_iters_no_improvement=150000,
            exhaustive_on_best=True,
            callbacks=observer,
        ),
        neighbourhood=NeighbourhoodParams(num_neighbours=50, weight_wait_time=0.2),
        perturbation=PerturbationParams(min_perturbations=1, max_perturbations=25),
    )
    # EVOLVE-BLOCK-END: parameters


def operators(data, params):
    # EVOLVE-BLOCK-START: neighbourhood
    return [op for op in params.operators if op.supports(data)]
    # EVOLVE-BLOCK-END: neighbourhood


def restart(stale, iteration, params):
    # EVOLVE-BLOCK-START: restart
    return stale == params.num_iters_no_improvement
    # EVOLVE-BLOCK-END: restart


def explore(local_search, current, best, costs, stale, iteration):
    # EVOLVE-BLOCK-START: search
    return local_search(current, costs, exhaustive=False)
    # EVOLVE-BLOCK-END: search


def accept(candidate_cost, current_cost, history_cost, stale, iteration):
    # EVOLVE-BLOCK-START: acceptance
    return candidate_cost < history_cost or candidate_cost < current_cost
    # EVOLVE-BLOCK-END: acceptance
