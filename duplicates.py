"""Local matching heuristics for reviewing possible duplicate wines."""
from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
import re
import unicodedata


@lru_cache(maxsize=8192)
def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(letter for letter in text if not unicodedata.combining(letter))
    return " ".join(re.findall(r"[^\W_]+", text))


def full_name(wine):
    name = normalize(wine["name"])
    producer = normalize(wine["producer"])
    if not producer or name == producer or name.startswith(producer + " "):
        return name
    return f"{producer} {name}"


def identity_key(wine):
    return full_name(wine), wine["vintage"].strip().upper()


def match_reason(left, right):
    a, b = full_name(left), full_name(right)
    if not a or not b:
        return ""
    vintage_a, vintage_b = left["vintage"].strip().upper(), right["vintage"].strip().upper()
    if vintage_a and vintage_b and vintage_a != vintage_b:
        return ""
    if a == b:
        return "Matching producer and wine name" if left["producer"] and right["producer"] else "Matching wine name"
    style_a, style_b = left.get("style"), right.get("style")
    if style_a and style_b and style_a != style_b and "Other" not in (style_a, style_b):
        return ""
    producer_a, producer_b = normalize(left["producer"]), normalize(right["producer"])
    if producer_a and producer_b and producer_a != producer_b:
        return ""
    tokens_a, tokens_b = set(a.split()), set(b.split())
    if not tokens_a & tokens_b or min(len(a), len(b)) < 8:
        return ""
    corroborates = any(
        normalize(left.get(field, "")) and normalize(left.get(field, "")) == normalize(right.get(field, ""))
        for field in ("grapes", "region")
    )
    threshold = 0.87 if corroborates else 0.94
    matcher = SequenceMatcher(None, a, b)
    if matcher.quick_ratio() >= threshold and matcher.ratio() >= threshold:
        return "Similar name and matching grape or region" if corroborates else "Very similar wine names"
    if corroborates and min(len(tokens_a), len(tokens_b)) >= 3 and (
        tokens_a < tokens_b or tokens_b < tokens_a
    ) and abs(len(tokens_a) - len(tokens_b)) == 1:
        return "Similar name and matching grape or region"
    return ""


class MatchIndex:
    def __init__(self, wines):
        self.by_token = defaultdict(list)
        self.wines = wines
        for index, wine in enumerate(wines):
            for token in set(full_name(wine).split()):
                self.by_token[token].append(index)

    def matches(self, wine):
        candidates = set()
        for token in full_name(wine).split():
            candidates.update(self.by_token[token])
        results = []
        for index in sorted(candidates):
            other = self.wines[index]
            reason = match_reason(wine, other)
            if reason:
                results.append((index, reason))
        exact = full_name(wine)
        return sorted(results, key=lambda match: (
            full_name(self.wines[match[0]]) != exact,
            self.wines[match[0]]["vintage"] != wine["vintage"],
            match[0],
        ))


def duplicate_pairs(wines):
    index = MatchIndex(wines)
    return [(wine, wines[other], reason)
            for position, wine in enumerate(wines)
            for other, reason in index.matches(wine) if position < other]


def clear_bulk_match(first, second, reason):
    style_a, style_b = first.get("style"), second.get("style")
    if style_a and style_b and style_a != style_b and "Other" not in (style_a, style_b):
        return False
    producer_a, producer_b = normalize(first["producer"]), normalize(second["producer"])
    if producer_a and producer_b and producer_a != producer_b:
        return False
    a, b = full_name(first), full_name(second)
    if a == b:
        return True
    return bool(
        reason == "Similar name and matching grape or region"
        and producer_a and producer_a == producer_b
        and first["vintage"] and first["vintage"] == second["vintage"]
        and len(a.split()) == len(b.split())
        and SequenceMatcher(None, a, b).ratio() >= 0.94
    )


def record_quality(wine):
    fields = ("producer", "region", "grapes", "tags", "vivino_score", "vivino_url",
              "vivino_checked", "pdf_rating", "drink_from", "drink_to", "favorite_notes",
              "reason", "asking_cents")
    filled = sum(wine.get(field) not in (None, "") for field in fields)
    filled += bool(wine.get("style") and wine["style"] != "Other")
    checked_rating = wine.get("vivino_score") is not None and bool(wine.get("vivino_checked"))
    return bool(wine.get("vintage")), filled, checked_rating, bool(wine.get("producer")), -wine["id"]


def bulk_groups(wines, pairs=None):
    """Suggest disjoint groups only when every pair is a clear match."""
    catalog = {wine["id"]: wine for wine in wines}
    pairs = duplicate_pairs(wines) if pairs is None else pairs
    neighbors = defaultdict(set)
    safe_edges = set()
    for first, second, reason in pairs:
        a, b = first["id"], second["id"]
        neighbors[a].add(b)
        neighbors[b].add(a)
        if clear_bulk_match(first, second, reason):
            safe_edges.add(frozenset((a, b)))
    visited = set()
    groups = []
    for root in sorted(neighbors):
        if root in visited:
            continue
        connected = set()
        pending = [root]
        while pending:
            wine_id = pending.pop()
            if wine_id in connected:
                continue
            connected.add(wine_id)
            pending.extend(neighbors[wine_id] - connected)
        visited.update(connected)
        members = sorted(connected)
        if not all(frozenset((a, b)) in safe_edges for i, a in enumerate(members) for b in members[i + 1:]):
            continue
        keep = max(members, key=lambda wine_id: record_quality(catalog[wine_id]))
        others = sorted((wine_id for wine_id in members if wine_id != keep),
                        key=lambda wine_id: record_quality(catalog[wine_id]), reverse=True)
        groups.append((keep, tuple(others)))
    return groups

