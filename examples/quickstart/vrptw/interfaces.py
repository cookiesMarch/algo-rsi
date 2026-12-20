"""Read-only algorithm contract for GH1000 ALNS V2.

algorithm.search(parsed, publish, elapsed, seed, vehicle_cap) -> dict

parsed has four entries:
* head has SERVICE_TIME, CAPACITY and VEHICLES, all represented as strings.
* coords[i] has two integer coordinates; index zero is the depot.
* windows[i] has earliest and latest integer service-start times.
* demands[i] is a one-item list holding the customer's integer demand.

An edge is isqrt(100 * ((x - u)**2 + (y - v)**2)) integer tenths.
Multiply time windows and service time by ten. Waiting is permitted.
Depot departure is no earlier than its opening time; a route must return
before its depot closes. The customer IDs are 1..len(coords)-1.

publish(routes) submits a complete list of nonempty routes, each containing
customer IDs as built-in integers with no depot ID. Every customer must occur
exactly once and all routes must satisfy capacity and time windows.
Submit improvements for each vehicle count as they occur. The harness tracks
the best observed route and the best route within the frozen per-case
vehicle_cap, which is None when the baseline is being measured. A shorter
route plan that increases the vehicle count can never replace a compliant plan.

elapsed() gives seconds since solve started, including initialization. Check
it during expensive loops and return by 4.95 seconds. The harness separately
timestamps received plans and enforces its 5-second deadline. Use the provided
seed to initialize any random source. External I/O is unavailable.

Return a flat dictionary of up to 96 nonnegative finite numeric diagnostics.
Use ASCII snake_case keys with iterations for completed iterations. Metrics
are advisory; only externally checked route plans determine actual fitness.
"""
