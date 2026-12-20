"""ALNS destroy, repair and local search operators carried forward from V1."""


def remove(run, routes, op):
    rng = run.rng
    q = min(rng.randint(run.lower, run.upper), len(run.ids))
    if op == 0:
        return set(rng.sample(run.ids, q))
    if op == 1:
        savings = []
        for seq, *_ in routes:
            for a, i, b in zip([0] + seq, seq, seq[1:] + [0]):
                savings.append((run.d[a][i] + run.d[i][b] - run.d[a][b], i))
        return {i for _, i in sorted(savings, reverse=True)[:q]}
    if op == 2:
        s = rng.choice(run.ids)

        def related(i):
            space = run.d[s][i] / run.scale
            tw = abs(run.lo[s] + run.hi[s] - run.lo[i] - run.hi[i]) / (
                2 * max(1, run.hi[0])
            )
            return run.rules.destroy(space, tw, abs(run.qty[i] - run.qty[s]) / run.cap)

        return set(sorted(run.ids, key=related)[:q])
    order = [i for route in routes for i in route[0]]
    pos = rng.randrange(len(order))
    return set((order + order)[pos : pos + q])


def rebuild(run, current, removed, regret):
    routes = []
    affected = set()
    for r in current:
        if removed.isdisjoint(r[0]):
            routes.append(r)
            continue
        rest = [i for i in r[0] if i not in removed]
        if rest:
            affected.add(len(routes))
            reduced = run.route(rest)
            if reduced is None:
                return None
            routes.append(reduced)
    owner = {i: k for k, r in enumerate(routes) for i in r[0]}
    while removed:
        run.clock()
        options = []
        for i in sorted(removed):
            slots = run.slots(i, routes, owner, False)
            extra = slots[0][0] if slots else 2 * run.d[0][i]
            difference = slots[1][0] - extra if len(slots) > 1 else 0
            key = run.rules.repair(
                extra,
                difference,
                len(slots) < 2,
                regret,
                slots[0][3] if slots else 0,
            )
            options.append((key, i, slots))
        _, i, slots = min(options)
        if not run.insert(routes, owner, i, slots):
            return None
        removed.remove(i)
        affected.add(owner[i])
    return routes, affected


def improve(run, routes, affected, progress):
    def accept(move, old, new):
        return run.rules.local_search(move, old, new, progress)

    for k in sorted(affected):
        run.clock()
        r = routes[k]
        seq = r[0]
        for i in range(len(seq)):
            for j in range(i + 1, len(seq)):
                a, b = seq[i], seq[j]
                if b not in run.near[a]:
                    continue
                alt = run.route(seq[:i] + seq[i : j + 1][::-1] + seq[j + 1 :])
                improved = alt is not None and accept(2, r[2], alt[2])
                run.mark_move("two_opt", alt is not None, improved)
                if improved:
                    routes[k] = alt
                    return True
        for m in sorted(affected):
            if k == m:
                continue
            other = routes[m][0]
            old = r[2] + routes[m][2]
            for i, a in enumerate(seq):
                near = run.near[a]
                for j, b in enumerate(other):
                    if b not in near:
                        continue
                    for move in (0, 1):
                        name = "swap" if move else "relocate"
                        left = run.route(seq[:i] + ([b] if move else []) + seq[i + 1 :])
                        if left is None:
                            run.mark_move(name, False, False)
                            continue
                        right = run.route(other[:j] + [a] + other[j + move :])
                        improved = right is not None and accept(
                            move, old, left[2] + right[2]
                        )
                        run.mark_move(name, right is not None, improved)
                        if improved:
                            routes[k], routes[m] = left, right
                            return True
    return False
