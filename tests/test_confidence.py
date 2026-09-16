from __future__ import annotations

from app.extraction.confidence import resolve
from app.models.company import Observation, SourceEvidence
from app.models.enums import ConfidenceLevel, SourceType

HIGH = ConfidenceLevel.HIGH_CONFIDENCE
INFERRED = ConfidenceLevel.INFERRED


def obs(value, source=SourceType.CRM_FIELD, strength=HIGH, original=None):
    return Observation(original=original or str(value), normalized=value, strength=strength,
                       source=SourceEvidence(source_type=source))


def test_missing():
    assert resolve("arr", "money", [], 0.1).confidence == ConfidenceLevel.MISSING


def test_single_source_keeps_its_strength():
    assert resolve("arr", "money", [obs(1e6)], 0.1).confidence == HIGH
    assert resolve("arr", "money", [obs(1e6, strength=INFERRED)], 0.1).confidence == INFERRED


def test_crm_and_deck_agreement_is_verified():
    fv = resolve("arr", "money", [obs(1.2e6), obs(1.25e6, SourceType.DECK)], 0.1)
    assert fv.confidence == ConfidenceLevel.VERIFIED
    assert fv.normalized == 1.2e6  # CRM value preferred on ties


def test_crm_vs_deck_disagreement_is_conflicting_and_keeps_both():
    fv = resolve("arr", "money", [obs(1.8e6, original="$1.8M"), obs(1.3e6, SourceType.DECK, original="$1.3M")], 0.1)
    assert fv.confidence == ConfidenceLevel.CONFLICTING
    assert "$1.8M" in fv.note and "$1.3M" in fv.note
    assert len(fv.observations) == 2


def test_inferred_disagreement_is_a_note_not_a_conflict():
    fv = resolve("arr", "money", [obs(1.8e6), obs(4e5, SourceType.DECK, INFERRED)], 0.1)
    assert fv.confidence == HIGH
    assert "Other sources suggest" in fv.note
    same_source = resolve("arr", "money", [obs(1.8e6), obs(4e5, SourceType.CRM_NOTES, INFERRED)], 0.1)
    assert same_source.confidence == HIGH and "different values" in same_source.note


def test_original_values_are_preserved():
    fv = resolve("amount_raising", "money", [obs(2.5e6, original="$2.5mm")], 0.1)
    assert fv.original == "$2.5mm" and fv.normalized == 2.5e6


def test_location_and_list_kinds():
    us = {"country": "United States", "state": "TX", "region": "North America"}
    ca = {"country": "Canada", "state": None, "region": "North America"}
    assert resolve("headquarters", "location", [obs(us), obs(ca, SourceType.DECK)], 0.1).confidence == \
        ConfidenceLevel.CONFLICTING
    merged = resolve("sector", "sectors", [obs(["Fintech"]), obs(["Fintech", "B2B Software"], SourceType.DECK)], 0.1)
    assert merged.confidence == ConfidenceLevel.VERIFIED
    assert merged.normalized == ["Fintech", "B2B Software"]
