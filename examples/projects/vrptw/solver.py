"""Start a new route when the current truck can no longer visit another stop."""

from travel import distance


def priority(first: bool, customer: dict, leg: int, start: int) -> float:
    if first:
        # EVOLVE-BLOCK-START: first_stop
        return customer["due"]
        # EVOLVE-BLOCK-END: first_stop
    # EVOLVE-BLOCK-START: next_stop
    return customer["due"]
    # EVOLVE-BLOCK-END: next_stop


def solve(payload: dict) -> list[list[int]]:
    depot = {"x": 0, "y": 0}
    remaining = dict(enumerate(payload["customers"]))
    routes = []
    while remaining:
        location, clock, load = depot, 0, 0
        route = []
        while remaining:
            choices = []
            for index, customer in remaining.items():
                leg = distance(location, customer)
                start = max(clock + leg, customer["ready"])
                finish = start + payload["service"]
                if load + customer["demand"] > payload["capacity"]:
                    continue
                if (
                    start > customer["due"]
                    or finish + distance(customer, depot) > payload["return_by"]
                ):
                    continue
                choices.append(
                    (priority(not route, customer, leg, start), index, finish)
                )
            if not choices:
                break
            _, index, clock = min(choices)
            route.append(index)
            location = remaining.pop(index)
            load += location["demand"]
        if not route:
            return []
        routes.append(route)
    return routes
