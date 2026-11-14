"""Typed trust service over the trust posting functions."""

from aegis.trust.errors import (
    AlreadyCleared,
    AlreadyReversed,
    CannotReverseReversal,
    FundsNotCleared,
    NotADeposit,
    NotPending,
    ReasonRequired,
    SelfApproval,
    TrustContextError,
    TrustError,
    TrustInputError,
    TrustNotFound,
    TrustOverdraft,
    translate,
)
from aegis.trust.service import RequestResult, TrustBalance, TrustService

__all__ = [
    "AlreadyCleared",
    "AlreadyReversed",
    "CannotReverseReversal",
    "FundsNotCleared",
    "NotADeposit",
    "NotPending",
    "ReasonRequired",
    "RequestResult",
    "SelfApproval",
    "TrustBalance",
    "TrustContextError",
    "TrustError",
    "TrustInputError",
    "TrustNotFound",
    "TrustOverdraft",
    "TrustService",
    "translate",
]
