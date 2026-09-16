"""Probable-duplicate detection. Duplicates are flagged (``duplicate_of``), never deleted.

Signals, strongest first: same CRM ID within one source, same website domain, same normalized
name, name similarity ≥ threshold, or similar name plus a shared founder.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from rapidfuzz import fuzz, process

from app.config import DuplicateParams
from app.models.company import CompanyRecord
from app.utils.text import normalize_name

BLOCKING_THRESHOLD = 3000


@dataclass
class DuplicateGroup:
    primary: str
    members: list[str]
    reasons: dict[str, str] = field(default_factory=dict)


class _UnionFind:
    def __init__(self, items: list[str]) -> None:
        self.parent = {i: i for i in items}

    def find(self, item: str) -> str:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _completeness(record: CompanyRecord) -> tuple[int, int, str]:
    present = sum(1 for fv in record.fields.values() if fv.present)
    return (len(record.decks), present, record.record_id)


def detect_duplicates(records: list[CompanyRecord], params: DuplicateParams) -> list[DuplicateGroup]:
    ids = [r.record_id for r in records]
    by_id = {r.record_id: r for r in records}
    uf = _UnionFind(ids)
    reasons: dict[tuple[str, str], str] = {}

    def link(a: str, b: str, reason: str) -> None:
        if a == b:
            return
        key = (min(a, b), max(a, b))
        reasons.setdefault(key, reason)
        uf.union(a, b)

    keys = {r.record_id: normalize_name(r.name) for r in records}
    founders = {r.record_id: {normalize_name(f) for f in (r.value("founders") or []) if f} for r in records}
    buckets: dict[tuple[str, str], list[str]] = {}
    for r in records:
        crm_id = r.value("crm_id")
        if crm_id:
            buckets.setdefault(("crm", f"{r.source_files[0] if r.source_files else ''}|{crm_id}"), []).append(r.record_id)
        domain = r.value("website")
        if domain:
            buckets.setdefault(("domain", str(domain)), []).append(r.record_id)
        if keys[r.record_id]:
            buckets.setdefault(("name", keys[r.record_id]), []).append(r.record_id)
    labels = {"crm": "same CRM ID", "domain": "same website domain", "name": "same company name"}
    for (kind, value), members in buckets.items():
        for other in members[1:]:
            link(members[0], other, f"{labels[kind]} ({value.split('|')[-1]})")

    # Fuzzy names, blocked by first letter on very large batches.
    named = [(rid, key) for rid, key in keys.items() if len(key) >= 4]
    blocks: dict[str, list[tuple[str, str]]] = {}
    for rid, key in named:
        blocks.setdefault(key[0] if len(named) > BLOCKING_THRESHOLD else "*", []).append((rid, key))
    cutoff = min(params.name_similarity, params.name_similarity_with_founder)
    for block in blocks.values():
        if len(block) < 2:
            continue
        names = [k for _r, k in block]
        matrix = process.cdist(names, names, scorer=fuzz.ratio, score_cutoff=cutoff, workers=1)
        for i in range(len(block)):
            for j in range(i + 1, len(block)):
                score = float(matrix[i][j])
                if not score:
                    continue
                a, b = block[i][0], block[j][0]
                if score >= params.name_similarity:
                    link(a, b, f"name similarity {score:.0f}%")
                elif founders[a] & founders[b]:
                    link(a, b, f"similar name ({score:.0f}%) and shared founder")

    groups: dict[str, list[str]] = {}
    for rid in ids:
        groups.setdefault(uf.find(rid), []).append(rid)
    result: list[DuplicateGroup] = []
    for members in groups.values():
        if len(members) < 2:
            continue
        ranked = sorted(members, key=lambda m: (-_completeness(by_id[m])[0], -_completeness(by_id[m])[1], m))
        primary = ranked[0]
        group = DuplicateGroup(primary=primary, members=ranked)
        for member in ranked[1:]:
            reason = next((text for (a, b), text in reasons.items() if member in (a, b)), "probable duplicate")
            group.reasons[member] = reason
            record = by_id[member]
            record.duplicate_of = primary
            record.duplicate_reason = f"{reason}; primary record {primary} ({by_id[primary].name})"
        result.append(group)
    return result
