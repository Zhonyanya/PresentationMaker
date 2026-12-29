"""Deterministic extractive selection for oversized v4 inputs. Never rewrite claims."""
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass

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
        for key in ("source", "period_source", "reference", "support"):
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


@dataclass(frozen=True)
class Preview:
    cost: int
    text: str
    start: int
    end: int


def _preview(ref, value, share, prefer_tail):
    # Label, newlines, separators, and an explicit omission marker.
    overhead = len(ref.id) + 7
    limit = min(280, share - overhead)
    if limit < 48 or QUALIFIER.search(value) or re.search(r"\b(не|нет|not|never)\b", value, re.I):
        return None
    fallback = None
    for tail in (prefer_tail, not prefer_tail):
        span = excerpt(value, tail=tail, limit=limit)
        if not span or not span[3]:
            continue
        literal, start, end, _ = span
        cost = overhead + len(literal.encode("utf-16-le")) // 2
        text = "… " + literal if tail else literal + " …"
        preview = Preview(cost, text, start, end)
        if tail and BOUNDARY.search(value[:start].rstrip()):
            return preview
        if not tail and BOUNDARY.search(literal):
            return preview
        # A partial sentence must not imply a number without its scope or unit.
        if not re.search(r"\b\d", value):
            fallback = fallback or preview
    return fallback


def select_fragments(candidates, sizes, budget, facts, limitations, openings):
    """Reserve literal evidence, then balance tables, varied prose and its context."""
    selected = set()
    previews = {}
    remaining = budget
    prose = [i for i, (_, kind, _) in enumerate(candidates) if kind == "text"]
    visual = [i for i, (_, kind, _) in enumerate(candidates) if kind != "text"]

    def take(indices, reserve=0):
        nonlocal remaining
        extra = set(indices) - selected
        cost = sum(sizes[i] - (previews[i].cost if i in previews else 0) for i in extra)
        if cost <= remaining - reserve:
            for i in extra:
                previews.pop(i, None)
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

    protected = set()
    for group in _fact_groups(candidates, facts):
        protected.update(group)
        take(group)
    for i in prose:
        if " ".join(candidates[i][2].split()) in limitations:
            protected.add(i)
            take([i])
    for i in sorted(selected):
        take(context(i))
    # Reserve space for prose even when structured material alone exceeds the limit.
    # Charge protected fragments to their own share. Otherwise citing a table
    # already in the visual sample silently increases the total visual allocation.
    prose_used = sum(sizes[i] for i in prose if i in selected)
    reserve = max(0, budget // 2 - prose_used) if prose else 0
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
    # Reserve at most one third of the remaining space for breadth. Keep the rest for
    # complete high-value passages and their qualifiers, upgrading previews in place.
    covered = {candidates[i][0].page for i in selected}
    pages = defaultdict(list)
    for i in priority:
        page = candidates[i][0].page
        if page is not None and page not in covered and i not in protected:
            pages[page].append(i)
    if sum(min(sizes[i] for i in ids) for ids in pages.values()) > remaining // 3:
        # A sampled opening can carry a page without charging the main text twice.
        for i in prose:
            ref, _, value = candidates[i]
            if ref.id in openings and excerpt(value):
                pages.pop(ref.page, None)
    share = remaining // (3 * max(1, len(pages)))
    for position, page in enumerate(sorted(pages)):
        ids = pages[page]
        whole = next((i for i in ids if sizes[i] <= share and terms[i]), None)
        if whole is not None:
            take([whole])
            continue
        i = ids[0]
        ref, _, value = candidates[i]
        if sizes[i] <= share:
            take([i])
            continue
        preview = _preview(ref, value, share, prefer_tail=bool(position % 2))
        if preview:
            previews[i] = preview
            remaining -= preview.cost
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
    # If all other fragments fit in the anchor list, use free slots for
    # excerpts instead of repeating full text, then buy back whole passages.
    spare = len(openings) - (len(candidates) - len(selected) - len(previews))
    if spare > 0 and previews:
        for i in spread(list(previews)):
            if not excerpt(candidates[i][2], tail=True):
                continue
            remaining += previews.pop(i).cost
            spare -= 1
            if spare == 0:
                break
        for i in priority:
            if i in previews:
                take([i])
    return selected, previews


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
