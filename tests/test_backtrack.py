

def test_rr26_28_streamed_barriers_and_choice_points_materialize_once():
    """RR26-28 (fails pre-fix on the barrier leg): select_origin read
    its BARRIERS twice — eligible_suffix's set() drank a generator
    dry, the barrier_pos walk below read the empty stream, barrier_pos
    went None, and a candidate stopped BY the barrier misattributed
    'outside the eligible suffix — the operational walk stopped by
    barrier' where the list form names the honest reason ('beyond the
    first speculation barrier'). The CHOICE_POINTS fed alt_items and
    the ranking key's cost term — an exhausted stream read cost 0 for
    every candidate, nullifying the criterion. Both iterables
    materialize once at the door; the escalation position refuses a
    bool (an index that is True is not the index 1)."""
    from capybase.backtrack import select_origin

    class Commit:
        def __init__(self, sha):
            self.sha = sha

    class Plan:
        commits = [Commit(f"c{i}") for i in range(10)]

    class Record:
        def __init__(self, item):
            self.replay_item = item
            self.level = "PROVEN_INTERACTION"

    # the generator barrier names the SAME honest reason as the list
    # (pre-fix: 'outside the eligible suffix — ...')
    def gen_barriers():
        yield "c2"

    res_gen = select_origin(Plan(), [Record("c1")], 5,
                            barriers=gen_barriers())
    res_list = select_origin(Plan(), [Record("c1")], 5,
                             barriers=["c2"])
    assert res_gen.refused[0][1] == "beyond the first speculation barrier"
    assert res_gen.refused[0][1] == res_list.refused[0][1]

    # the streamed choice_points rank identically to the list form
    # (cost computed over the same points, not 0)
    class CP:
        def __init__(self, item):
            self.replay_item = item
            self.alternatives = None

    cps = [CP("c4"), CP("c3"), CP("c2"), CP("c1")]

    def gen_cps():
        yield from cps

    r_list = select_origin(Plan(), [Record("c4")], 5, choice_points=cps)
    r_gen = select_origin(Plan(), [Record("c4")], 5,
                          choice_points=gen_cps())
    assert r_gen.selected.replay_item == r_list.selected.replay_item
    assert r_gen.on_demand == r_list.on_demand

    # a bool position is not the index 1 (pre-fix: True walked as 1)
    import pytest
    with pytest.raises(TypeError, match="integer index"):
        select_origin(Plan(), [Record("c1")], True)
