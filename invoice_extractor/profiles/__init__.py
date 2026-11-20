"""Registry of supported invoice types.

To add a supplier: write ``profiles/<supplier>.py`` with an ``InvoiceProfile`` subclass and add
one line to ``PROFILES`` below. Nothing else in the app needs to change.
"""

from __future__ import annotations

from invoice_extractor.errors import UnknownInvoiceTypeError
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.profiles.campbells import CampbellsProfile
from invoice_extractor.profiles.coke import CokeProfile
from invoice_extractor.profiles.distributors import DistributorsProfile

PROFILES: dict[str, InvoiceProfile] = {
    DistributorsProfile.id: DistributorsProfile(),
    CokeProfile.id: CokeProfile(),
    CampbellsProfile.id: CampbellsProfile(),
}


def get_profile(profile_id: str) -> InvoiceProfile:
    """Look up a profile by its id, e.g. 'distributors'."""
    profile = PROFILES.get(profile_id)
    if profile is None:
        known_ids = ", ".join(sorted(PROFILES))
        raise UnknownInvoiceTypeError(
            f"Unknown invoice type '{profile_id}'. Choose one of: {known_ids}."
        )
    return profile


__all__ = ["PROFILES", "InvoiceProfile", "get_profile"]
