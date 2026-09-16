"""Shared enumerations. String values are what users see in exports."""

from __future__ import annotations

from enum import StrEnum


class ConfidenceLevel(StrEnum):
    VERIFIED = "VERIFIED"
    HIGH_CONFIDENCE = "HIGH CONFIDENCE"
    INFERRED = "INFERRED"
    MISSING = "MISSING"
    CONFLICTING = "CONFLICTING"

    @property
    def config_key(self) -> str:
        return self.name


class SourceType(StrEnum):
    CRM_FIELD = "CRM field"
    CRM_NOTES = "CRM notes"
    DECK = "Pitch deck"
    LLM_DECK = "Pitch deck (model-extracted)"
    LLM_CLASSIFICATION = "Model classification"
    ANALYST = "Analyst"
    DERIVED = "Derived"


class CriterionOrigin(StrEnum):
    EXPLICIT = "EXPLICIT"
    INFERRED = "INFERRED"
    UNKNOWN = "UNKNOWN"


class InvestorType(StrEnum):
    ANGEL = "Angel"
    ANGEL_GROUP = "Angel group"
    FAMILY_OFFICE = "Family office"
    VENTURE_FUND = "Venture fund"
    CORPORATE_VC = "Corporate VC"
    STRATEGIC = "Strategic investor"
    SYNDICATE = "Syndicate"
    OTHER = "Other"


class LeadPreference(StrEnum):
    LEAD = "Lead"
    FOLLOW = "Follow"
    EITHER = "Either"


class Tolerance(StrEnum):
    NONE = "None"
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"

    @property
    def rank(self) -> int:
        return ["None", "Low", "Medium", "High"].index(self.value)


class HardFilterType(StrEnum):
    SECTOR = "Sector mismatch"
    EXCLUDED_SECTOR = "Excluded sector"
    STAGE = "Stage mismatch"
    GEOGRAPHY = "Geography mismatch"
    RAISE_RANGE = "Raise outside mandate"
    CHECK_SIZE = "Check size mismatch"
    REVENUE_MIN = "Revenue below minimum"
    TRACTION = "No commercial traction"
    BUSINESS_MODEL = "Business model excluded"
    CAPITAL_INTENSITY = "Capital intensity outside mandate"
    REGULATORY = "Regulatory profile outside mandate"
    PORTFOLIO_CONFLICT = "Portfolio conflict"


class FilterStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    REVIEW = "REVIEW"
    UNKNOWN = "UNKNOWN"
    NOT_APPLIED = "NOT APPLIED"


class HardFilterOutcome(StrEnum):
    PASSED = "Passed"
    FAILED = "Failed"
    NEEDS_DILIGENCE = "Needs diligence"


class ComponentStatus(StrEnum):
    EVIDENCED = "EVIDENCED"
    PARTIAL = "PARTIAL"
    MISSING = "MISSING"
    NOT_CONFIGURED = "NOT CONFIGURED"


class Priority(StrEnum):
    A = "PRIORITY A"
    B = "PRIORITY B"
    C = "PRIORITY C"
    HOLD = "HOLD"
    PASS = "PASS"

    @property
    def order(self) -> int:
        return [Priority.A, Priority.B, Priority.C, Priority.HOLD, Priority.PASS].index(self)

    @property
    def label(self) -> str:
        return {
            "PRIORITY A": "Strong Match",
            "PRIORITY B": "Potential Match",
            "PRIORITY C": "Weak / Conditional Match",
            "HOLD": "Insufficient Information",
            "PASS": "Outside Mandate",
        }[self.value]


class ConflictLabel(StrEnum):
    CONFLICT = "CONFLICT"
    REVIEW = "REVIEW"
    NONE = "NO OBVIOUS CONFLICT"


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class OverrideType(StrEnum):
    PRIORITY = "Priority"
    SCORE = "Score"
    HARD_FILTER = "Hard filter status"
    NOTE = "Analyst note"
    FOUNDER_MEETING = "Founder meeting"
    PASS = "Mark as pass"


class NextAction(StrEnum):
    REVIEW_NOW = "Review immediately"
    REQUEST_DECK = "Request deck"
    REQUEST_FINANCIALS = "Request financials"
    CONFIRM_REVENUE = "Confirm revenue"
    CONFIRM_ROUND = "Confirm round size"
    CONFIRM_REGULATORY = "Confirm regulatory status"
    FOUNDER_CALL = "Schedule founder call"
    MONITOR = "Monitor"
    PASS = "Pass"
    RESOLVE_CONFLICT = "Resolve conflicting data"
    CHECK_PORTFOLIO = "Check portfolio conflict"
    MERGE_DUPLICATE = "Merge duplicate record"
