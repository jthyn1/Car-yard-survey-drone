"""Closed status sets and their allowed transitions (A2 Section 7.6, NFR-06)."""
from enum import StrEnum


class CandidateStatus(StrEnum):
    PREPARED = "prepared"
    NOT_SURVEYED = "not-surveyed"
    RECOGNIZED = "recognized"
    RECOGNITION_ERROR = "recognition-error"
    PENDING_REVIEW = "pending-review"
    HUMAN_APPROVED = "human-approved"
    HUMAN_CORRECTED = "human-corrected"
    REJECTED = "rejected"
    AUTO_PUBLISHED = "auto-published"  # reserved: no transition leads here in REVIEW_ALL


class Visibility(StrEnum):
    ACTIVE = "active"
    PENDING_REMOVAL = "verification-pending-removal"
    REMOVED = "removed"


class Basis(StrEnum):
    HUMAN_APPROVED = "human-approved"
    HUMAN_CORRECTED = "human-corrected"
    AUTO_PUBLISHED = "auto-published"  # reserved: refused in REVIEW_ALL


# Figure 6. RECOGNIZED -> AUTO_PUBLISHED is left out on purpose (CH-04).
CANDIDATE_TRANSITIONS = {
    CandidateStatus.PREPARED: {CandidateStatus.RECOGNIZED, CandidateStatus.RECOGNITION_ERROR},
    CandidateStatus.RECOGNIZED: {CandidateStatus.PENDING_REVIEW},
    CandidateStatus.RECOGNITION_ERROR: {CandidateStatus.PENDING_REVIEW},
    CandidateStatus.PENDING_REVIEW: {
        CandidateStatus.HUMAN_APPROVED,
        CandidateStatus.HUMAN_CORRECTED,
        CandidateStatus.REJECTED,
    },
}

# Figure 7.
VISIBILITY_TRANSITIONS = {
    Visibility.ACTIVE: {Visibility.PENDING_REMOVAL},
    Visibility.PENDING_REMOVAL: {Visibility.REMOVED, Visibility.ACTIVE},
}


def check_transition(table, old, new):
    if new not in table.get(old, set()):
        raise ValueError(f"illegal transition {old} -> {new}")
