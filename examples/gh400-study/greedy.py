from math import isqrt


def solve(payload):
    # Return nonempty routes of 1-based clients, depot 0 implicit at both ends.
    # All times and distances in tenths. Each route starts at windows[0][0].
    # Serve every client exactly once, within capacity and start-time windows.
    # Keep vehicles <= baseline per instance. Minimise total Euclidean DIMACS
    # distance. The whole module may evolve (construction, local search, repair).
    # Standard library only. Seed payload["seed"], wall limit payload["seconds"].
    coords, demand = payload["coords"], payload["demand"]
    windows, service = payload["windows"], payload["service"]
    capacity = payload["capacity"]

    def leg(i, j):
        x, y = coords[i]
        u, v = coords[j]
        return isqrt(100 * ((x - u) ** 2 + (y - v) ** 2))

    home = [leg(i, 0) for i in range(len(coords))]
    todo = set(range(1, len(coords)))
    routes = []
    while todo:
        route = []
        prev = load = 0
        clock = windows[0][0]
        while todo:
            best = None
            for j in todo:
                if load + demand[j] > capacity:
                    continue
                ready, due = windows[j]
                distance = leg(prev, j)
                begin = max(clock + distance, ready)
                end = begin + service
                if begin > due or end + home[j] > windows[0][1]:
                    continue
                key = (begin, distance, j, end)
                if best is None or key < best:
                    best = key
            if best is None:
                break
            _, _, prev, clock = best
            route.append(prev)
            load += demand[prev]
            todo.remove(prev)
        if not route:
            return []
        routes.append(route)
    return routes
