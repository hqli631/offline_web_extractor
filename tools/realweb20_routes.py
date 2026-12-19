"""Quality-first route selection shared by v20 preparation and training."""
from copy import deepcopy


def _value(route, key):
    if key in route:
        return route[key]
    result = route.get("result", {})
    quality = result.get("quality", {})
    aliases = {
        "steps": "search_steps",
        "score": "score100",
        "severe": "severe_rate",
        "coverage": "coverage_rate",
    }
    if key == "score":
        return quality.get("score100")
    if key == "severe":
        return quality.get("severe_rate")
    if key == "coverage":
        return quality.get("coverage_rate")
    return result.get(aliases.get(key, key))


def is_safe_route(route):
    return (
        bool(_value(route, "success"))
        and not bool(_value(route, "unsafe_publication"))
        and int(_value(route, "unsafe_publications") or 0) == 0
        and float(_value(route, "severe") or 0.0) <= 0.05
        and float(_value(route, "coverage") or 0.0) >= 0.90
    )


def is_eligible_pair(short, long, tolerance=0.25):
    short_steps, long_steps = _value(short, "steps"), _value(long, "steps")
    short_score, long_score = _value(short, "score"), _value(long, "score")
    if None in (short_steps, long_steps, short_score, long_score):
        return False
    if int(short_steps) >= int(long_steps):
        return False
    if not is_safe_route(short) or not is_safe_route(long):
        return False
    if float(short_score) < float(long_score) - tolerance:
        return False
    if float(_value(short, "severe") or 0.0) > float(_value(long, "severe") or 0.0):
        return False
    if float(_value(short, "coverage") or 0.0) < float(_value(long, "coverage") or 0.0) - 0.01:
        return False
    return True


def choose_short_route(routes, tolerance=0.25):
    safe = [route for route in routes if is_safe_route(route)]
    if not safe:
        return None
    best_score = max(float(_value(route, "score")) for route in safe)
    best_severe = min(float(_value(route, "severe") or 0.0) for route in safe)
    near_best = [
        route for route in safe
        if float(_value(route, "score")) >= best_score - tolerance
        and float(_value(route, "severe") or 0.0) <= best_severe
    ]
    if not near_best:
        return None
    return min(near_best, key=lambda route: (
        int(_value(route, "steps")),
        -float(_value(route, "score")),
    ))


def route_record(plan):
    result = plan["result"]
    quality = result["quality"]
    return dict(
        rows=deepcopy(plan["rows"]),
        steps=int(result["search_steps"]),
        score=float(quality["score100"]),
        severe=float(quality["severe_rate"]),
        coverage=float(quality["coverage_rate"]),
        success=bool(result["success"]),
        unsafe_publications=int(bool(result["unsafe_publication"])),
    )
