"""The PROFILES registry."""

from __future__ import annotations

import pytest

from invoice_extractor.errors import UnknownInvoiceTypeError
from invoice_extractor.profiles import PROFILES, get_profile
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.profiles.distributors import DistributorsProfile


def test_get_distributors_profile() -> None:
    profile = get_profile("distributors")
    assert isinstance(profile, DistributorsProfile)
    assert profile.display_name == "The Distributors Brisbane"


def test_unknown_id_raises_clear_error() -> None:
    with pytest.raises(UnknownInvoiceTypeError, match="Unknown invoice type 'nope'.*distributors"):
        get_profile("nope")


def test_registry_keys_match_profile_ids() -> None:
    for profile_id, profile in PROFILES.items():
        assert isinstance(profile, InvoiceProfile)
        assert profile.id == profile_id
        assert profile.display_name
