"""Deterministic extractive selection for oversized v4 inputs. Never rewrite claims."""
import re
from collections import Counter, defaultdict, deque

WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
TOKEN = re.compile(r"\S+")
BOUNDARY = re.compile(r'[.!?…][»”")\]]*$')
QUALIFIER = re.compile(
    r"\b(?:однако|кроме|только|без|если|ограничени\w*|исключ\w*|"
    r"при условии|по предварительным|не включ\w*|не учитыв\w*|"
    r"except|only|unless|however|excluding)\b", re.I,
)


def spread(indices):
    """Endpoints, then bisect gaps. Avoid fixed strides over periodic layouts."""
    if not indices:
        return
    yield indices[0]
    if len(indices) > 1:
        yield indices[-1]
    queue = deque([(1, len(indices) - 1)])
    while queue:
        start, stop = queue.popleft()
        if start >= stop:
            continue
        mid = (start + stop) // 2
        yield indices[mid]
        queue.extend(((start, mid), (mid + 1, stop)))


def _fact_groups(candidates, facts):
    positions = defaultdict(list)
    for i, (ref, _, _) in enumerate(candidates):
        positions[ref.block_id].append(i)
    groups = defaultdict(set)
    for fact in facts:
        group = groups[fact.get("conflict_id") or fact["id"]]
        for key in ("source", "period_source", "reference"):
            address = fact.get(key)
            if not address:
                continue
            for i in positions[address["block_id"]]:
                ref, _, value = candidates[i]
                if ref.start is not None:
                    if "start" in address and "stop" in address:
                        if ref.end <= address["start"] or ref.start >= address["stop"]:
                            continue
                    elif key == "source" and fact.get("quote") and fact["quote"] not in value:
                        continue
                group.add(i)
        group.update(positions.get(fact.get("related_block_id"), ()))
    return groups.values()


def select_fragments(candidates, sizes, budget, facts, limitations):
    """Reserve literal evidence, then balance tables, varied prose and its context."""
    selected = set()
    remaining = budget
    prose = [i for i, (_, kind, _) in enumerate(candidates) if kind == "text"]
    visual = [i for i, (_, kind, _) in enumerate(candidates) if kind != "text"]

    def take(indices, reserve=0):
        nonlocal remaining
        extra = set(indices) - selected
        cost = sum(sizes[i] for i in extra)
        if cost <= remaining - reserve:
            selected.update(extra)
            remaining -= cost
            return True
        return False

    def context(i):
        ref = candidates[i][0]
        for j in (i - 1, i + 1):
            if 0 <= j < len(candidates):
                adjacent, kind, value = candidates[j]
                if kind != "text" or adjacent.page != ref.page:
                    continue
                if len(value) <= 280 or QUALIFIER.search(value):
                    yield j

    for group in _fact_groups(candidates, facts):
        take(group)
    for i in prose:
        if " ".join(candidates[i][2].split()) in limitations:
            take([i])
    for i in sorted(selected):
        take(context(i))
    # Reserve space for prose even when structured material alone exceeds the limit.
    reserve = remaining // 2 if prose else 0
    for i in spread(visual):
        take([i], reserve)

    terms = {i: set(WORD.findall(candidates[i][2].casefold())) for i in prose}
    df = Counter(term for words in terms.values() for term in words)
    # Discount repeated vocabulary and cap the benefit of very long fragments.
    rarity = {
        i: sum(1 / df[t] for t in sorted(words)) / max(8, len(words)) ** 0.5
        for i, words in terms.items()
    }
    priority = sorted(spread(prose), key=lambda i: -rarity[i])
    if prose:
        for i in (prose[0], prose[-1]):
            take([i, *context(i)])
    seen = set()
    for i in priority:
        value = " ".join(candidates[i][2].split())
        if value in seen:
            continue
        seen.add(value)
        take([i, *context(i)])
    # Return unused reservations to the common budget.
    for i in (*spread(visual), *priority):
        take([i])
    return selected


def excerpt(value, *, tail=False, limit=280):
    """A contiguous, whitespace-normalized span and its Python source offsets."""
    words = list(TOKEN.finditer(value))
    if not words:
        return None
    used = 0
    count = 0
    complete = 0
    for match in reversed(words) if tail else words:
        word = match[0]
        size = len(word.encode("utf-16-le")) // 2
        if used + size + bool(count) > limit:
            break
        used += size + bool(count)
        count += 1
        if tail:
            boundary = count == len(words) or BOUNDARY.search(words[-count - 1][0])
        else:
            boundary = BOUNDARY.search(word)
        if boundary:
            complete = count
    if not count:
        return None
    if count < len(words) and complete:
        count = complete
    kept = words[-count:] if tail else words[:count]
    return (" ".join(m[0] for m in kept), kept[0].start(), kept[-1].end(), count < len(words))
