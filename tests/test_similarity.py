

def test_rr22_20_subnormal_norms_never_divide_by_zero():
    """RR22-20 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green both
    sides, live-probed): the claim was that sqrt(na)*sqrt(nb)
    underflows to 0.0 for subnormal norms, crashing with
    ZeroDivisionError. It cannot: for POSITIVE doubles na, nb, each
    sqrt is >= sqrt(min_subnormal) ~= 2.22e-162, so the product is
    >= 4.94e-324 which rounds to the MINIMUM SUBNORMAL, never below
    — the sqrt halves the exponent range out of the underflow zone
    entirely. The report's own numbers (na=nb=1e-315 -> product
    1e-315) are a representable double, not an underflow. When the
    components are small enough that x*x itself underflows, na
    becomes 0.0 and the existing na <= 0.0 guard fires (probed)."""
    import math
    import struct
    from capybase.diff import cosine_similarity
    # worst-case shapes: norms at the minimum positive subnormal
    # (1e-162 squared is 1e-324, BELOW min subnormal — the guard
    # fires there; 2.3e-162 squared is 5.29e-324, a true subnormal)
    assert cosine_similarity([2.3e-162], [2.3e-162]) == 1.0
    assert cosine_similarity([5e-162], [5e-162]) == 1.0
    assert cosine_similarity([1e-160], [1e-160]) == 1.0
    assert cosine_similarity(
        [5e-162, 5e-162], [5e-162, -5e-162]) == 0.0
    # components whose SQUARE underflows make na 0 -> the guard fires
    assert cosine_similarity([1e-163], [1e-163]) == 0.0
    # the law itself: sqrt of the min subnormal squared stays afloat
    min_sub = struct.unpack("d", struct.pack("Q", 1))[0]
    assert math.sqrt(min_sub) * math.sqrt(min_sub) > 0.0
    # controls: normal vectors unchanged
    r = cosine_similarity([1.0, 0.0], [1.0, 1.0])
    assert abs(r - math.sqrt(0.5)) < 1e-12
