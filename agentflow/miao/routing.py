"""Pure worker allocation. Estimates are advisory; the gateway owns actual billing."""
from collections import Counter

from .orchestration import alias


def _quote(price, inputs, outputs):
    if price is None:
        return None
    rates = [price.get(k + "_micros_per_million") for k in ("input", "output")]
    if any(type(rate) is not int or rate < 0 for rate in rates):
        raise ValueError("模型单价不完整")
    return (inputs * rates[0] + outputs * rates[1] + 999_999) // 1_000_000


def route(body, models, history, usage=None):
    """Assign workers in task order without editing the supplied graph or rerouting explicit pins."""
    config, tasks = body.get("routing"), body.get("tasks")
    if not isinstance(config, dict) or not isinstance(config.get("models"), list) or not config["models"]:
        raise ValueError("请按基础到高级的顺序指定候选模型")
    if config.keys() - {"models", "complex", "input_tokens", "output_tokens", "max_cost_micros", "respect_balance"}:
        raise ValueError("未知调度参数")
    candidates = [alias(name) for name in config["models"]]
    if None in candidates or len(set(candidates)) != len(candidates):
        raise ValueError("候选别名不能为空或重复")
    if not isinstance(tasks, list) or not tasks or not all(isinstance(t, dict) and isinstance(t.get("id"), str)
                                                         and isinstance(t.get("depends_on", []), list) for t in tasks):
        raise ValueError("任务清单无效")
    ids = {t["id"] for t in tasks}
    marked = config.get("complex", [])
    if len(ids) != len(tasks) or not isinstance(marked, list) or any(type(k) is not str or k not in ids for k in marked):
        raise ValueError("任务 ID 重复或指定了未知的复杂任务")
    inputs, outputs = config.get("input_tokens", 4096), config.get("output_tokens", 1024)
    limit = config.get("max_cost_micros")
    if any(type(n) is not int or n < 1 for n in (inputs, outputs)):
        raise ValueError("预估输入与输出 token 数须为正整数")
    if limit is not None and (type(limit) is not int or limit < 0):
        raise ValueError("预估费用上限须为非负整数")

    dynamic = config.get("respect_balance", False)
    if type(dynamic) is not bool:
        raise ValueError("respect_balance 应为布尔值")
    available = None
    if dynamic:
        if usage is None or usage.get("budget_micros") is None:
            raise ValueError("网关未配置项目账本限额")
        available = max(0, usage["budget_micros"] - usage["spent_micros"] - usage["reserved_micros"])
        limit = available if limit is None else min(limit, available)
    pins = [alias(t.get("model")) for t in tasks]
    samples, passed = Counter(), Counter()
    for row in history:
        if type(row.get("first_passed")) is bool:
            samples[row["model"]] += 1
            passed[row["model"]] += row["first_passed"]

    stats, cost = {}, {}
    for name in dict.fromkeys(candidates + [p for p in pins if p]):
        if name not in models or not models[name]["tools"]:
            raise ValueError("模型不可见或不支持工具")
        model = models[name]
        n, wins = samples[name], passed[name]
        cost[name] = _quote(model.get("price"), inputs, outputs)
        stats[name] = {"samples": n, "first_pass_rate": wins / n if n else None,
                       "smoothed_rate": (wins + 1) / (n + 2), "estimated_cost_micros": cost[name], "assigned": 0}
        window = model.get("window_tokens")
        if model.get("retry_at"):
            stats[name]["excluded"] = "上游要求稍后重试"
        elif window and inputs + outputs > window:
            stats[name]["excluded"] = "预估输入与输出超出模型窗口"
        elif limit is not None and cost[name] is None:
            stats[name]["excluded"] = "设置费用上限时不可使用未定价模型"
        if name in pins and "excluded" in stats[name]:
            raise ValueError("固定模型不可用：" + stats[name]["excluded"])

    eligible = [name for name in candidates if "excluded" not in stats[name]]
    if not eligible and None in pins:
        raise ValueError("候选模型均受限流、窗口或计价限制")
    priced = all(cost[name] is not None for name in eligible)
    simple = sorted(eligible, key=cost.get) if priced else eligible
    # Stable sort of the reversed list prefers the higher tier on equal evidence.
    difficult = sorted(reversed(eligible), key=lambda name: -stats[name]["smoothed_rate"])
    # Each worker has the same token envelope. Reserve all pins and one cheapest slot per open task.
    if limit is not None:
        floor = sum(cost[pin or simple[0]] for pin in pins)
        if floor > limit:
            raise ValueError("费用上限不足以覆盖全部任务和固定模型")
        spare = limit - floor

    assigned, decisions = [], []
    for task, pin in zip(tasks, pins):
        hard = task["id"] in marked or len(task.get("depends_on", [])) >= 2
        if pin:
            chosen, reason = pin, "沿用指定模型"
        else:
            ranked = difficult if hard else simple
            reason = "按平滑首过率选择，同分优先较高等级" if hard else (
                "按预估费用选择，同价按候选顺序" if priced else "存在未定价模型，按候选顺序")
            chosen = ranked[0]
            if limit is not None:
                lowest = cost[simple[0]]
                chosen = next(a for a in ranked if cost[a] - lowest <= spare)
                spare -= cost[chosen] - lowest
                if chosen != ranked[0]:
                    reason += "；为其余任务预留费用后调整"
        row = stats[chosen]
        row["assigned"] += 1
        assigned.append(task | {"model": chosen})
        decisions.append({"task": task["id"], "model": chosen, "complex": hard, "pinned": bool(pin),
                          "estimated_cost_micros": cost[chosen], "samples": row["samples"],
                          "first_pass_rate": row["first_pass_rate"], "reason": reason})
    prices = [cost[t["model"]] for t in assigned]
    return body | {"tasks": assigned, "allocation": {
        "input_tokens": inputs, "output_tokens": outputs, "max_cost_micros": limit, "available_micros": available,
        "estimated_cost_micros": None if None in prices else sum(prices), "models": stats, "assignments": decisions}}
