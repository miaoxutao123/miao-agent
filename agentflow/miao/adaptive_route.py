"""Offline allocation from verified delivery outcomes. Never dispatch inference here."""
from .store import Conflict


def observations(history):
    """Only keep observed, priced outcomes from the existing study model catalog."""
    from .study import TIERS

    models = {model for group in TIERS.values() for model in group}
    for row in history:
        if (isinstance(row, dict) and isinstance(row.get("lane"), str) and row["lane"] in TIERS
                and isinstance(row.get("model"), str) and row["model"] in models
                and type(row.get("ok")) is bool and type(row.get("cost_micros")) is int
                and row["cost_micros"] >= 0):
            yield {key: row[key] for key in ("lane", "model", "ok", "cost_micros")}


def select(task: dict, catalog: dict, history: list[dict], *, synthetic: bool,
           remaining: int, tokens: tuple[int, int]) -> dict:
    """Enforce study.assign constraints before comparing cost and smoothed pass rates."""
    from .study import assign, TIERS

    complexity = task.get("complexity", 0)
    if type(complexity) not in (int, float) or not 0 <= complexity <= 1:
        raise ValueError("complexity must be in 0..1")
    if type(synthetic) is not bool or type(remaining) is not int or remaining < 0:
        raise ValueError("expected explicit synthetic scope and nonnegative micro-unit budget")
    if len(tokens) != 2 or any(type(n) is not int or n <= 0 for n in tokens):
        raise ValueError("expected positive input/output token estimates")
    if task.get("lane", "read") == "read" and complexity >= 0.7:
        task = task | {"lane": "design"}

    # The gateway certifies the OpenAI route. Do not infer it from a model name or price.
    available = {name: meta for name, meta in catalog.items()
                 if meta.get("operation","generation")=="generation"
                 and (not name.startswith("gpt-") or meta.get("via_proxy") is True)}
    if not synthetic:
        local = available.get("qwen4")
        if local is None or local.get("via_proxy") or local.get("subscription") or local.get("local") is False:
            raise Conflict("no eligible local study model")
        available = {"qwen4": local}
    options = dict(synthetic=synthetic, remaining=remaining, tokens=tokens)
    baseline = assign(task, available, **options)
    lane = baseline["lane"]
    if not synthetic or lane == "read":
        return baseline

    eligible = {}
    for name in TIERS[lane]:
        if name not in available:
            continue
        try:
            eligible[name] = assign(task, {name: available[name]}, **options)
        except Conflict:
            continue

    trials = {name: [] for name in eligible}
    for row in observations(history):
        if row["lane"] == lane and row["model"] in trials:
            trials[row["model"]].append(row)
    if not any(trials.values()) or len(eligible) == 1:
        return baseline

    # One current quote anchors the historical mean. Price never relaxes eligibility.
    rates, costs = {}, {}
    for name, samples in trials.items():
        rates[name] = (1 + sum(s["ok"] for s in samples)) / (len(samples) + 2)
        costs[name] = (eligible[name]["estimated_micros"] + sum(s["cost_micros"] for s in samples)) / (len(samples) + 1)
    scale = max(1, *costs.values())
    weight = 0.25 * (1 - complexity)
    chosen = max(eligible, key=lambda m: (rates[m] - weight * costs[m] / scale, -costs[m]))
    reason = (f"同类任务已核验 {len(trials[chosen])} 次，平滑通过率 {rates[chosen]:.1%}，"
              f"参考成本 {costs[chosen]:.1f} 微美元，复杂度 {complexity:.2f}")
    return eligible[chosen] | {"reason": reason}
