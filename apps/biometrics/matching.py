import math

MIN_DIM, MAX_DIM = 64, 1024
MAX_ABS = 100.0


def validate_vector(vector):
    """Returns a list of floats, or raises ValueError."""
    if not isinstance(vector, list) or not MIN_DIM <= len(vector) <= MAX_DIM:
        raise ValueError("invalid embedding length")
    out = []
    for x in vector:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise ValueError("embedding must contain numbers")
        f = float(x)
        if not math.isfinite(f) or abs(f) > MAX_ABS:
            raise ValueError("embedding value out of range")
        out.append(f)
    return out


def distance(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def identify(probe, candidates, threshold, margin):
    """
    candidates: iterable of (person_id, vector). Returns (person_id, distance, reason).
    reason is '' on success, else 'no_templates', 'no_match' or 'ambiguous'.
    """
    best = {}
    for person_id, vector in candidates:
        if len(vector) != len(probe):
            continue
        d = distance(probe, vector)
        if person_id not in best or d < best[person_id]:
            best[person_id] = d
    if not best:
        return None, None, "no_templates"
    ranked = sorted(best.items(), key=lambda item: item[1])
    person_id, d = ranked[0]
    if d > threshold:
        return None, d, "no_match"
    if len(ranked) > 1 and ranked[1][1] - d < margin:
        return None, d, "ambiguous"
    return person_id, d, ""