"""RR26-04: the scheduler advisory seat — non-finite intake
and closed-vocabulary label normalization.
"""



def test_rr26_04_non_finite_and_label_normalization():
    """RR26-04 (probe verbatim: remaining=NaN passed the isinstance
    guard, every IEEE-754 comparison read False, 'nan <= 0' skipped
    the structural empty, and the advisory committed
    optional_reserve + prefetch to an UNDEFINED workload (note:
    'forecast MEDIUM with nan remaining'); a lowercase 'low' label
    fell to UNKNOWN and took the conservative reserve instead of
    the LOW path). NaN and infinities read the structural empty,
    labels normalize before the closed-vocabulary check, and
    fractional floats coerce to int."""
    from capybase.scheduler_advisory import (
        MEDIUM, RESERVE_NONE, RESERVE_OPTIONAL, scheduler_advisory)

    for bad in (float("nan"), float("inf"), float("-inf")):
        adv = scheduler_advisory(MEDIUM, "", bad)
        assert adv.remaining == 0
        assert adv.budget_reservation == RESERVE_NONE
        assert adv.prefetch_remaining is False
        assert "structural empty" in adv.note
    # lowercase/padded labels follow their intended paths
    adv2 = scheduler_advisory("low", "", 5)
    assert adv2.forecast_label == "LOW"
    assert adv2.budget_reservation == RESERVE_NONE
    adv3 = scheduler_advisory("  HIGH ", "", 3)
    assert adv3.forecast_label == "HIGH"
    assert adv3.budget_reservation == RESERVE_OPTIONAL
    # fractional floats coerce (3.9 -> 3, the int annotation holds)
    adv4 = scheduler_advisory(MEDIUM, "", 3.9)
    assert adv4.remaining == 3 and isinstance(adv4.remaining, int)
    assert adv4.budget_reservation == RESERVE_OPTIONAL
    # an honestly-unknown label still reads UNKNOWN (conservative)
    adv5 = scheduler_advisory("garbage", "", 2)
    assert adv5.forecast_label == "UNKNOWN"
    assert adv5.budget_reservation == RESERVE_OPTIONAL
