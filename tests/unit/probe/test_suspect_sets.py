"""The hypotheses a ranked search tests first: every predecessor at or above each score."""

from orderwitness.context.rank import RankedTest
from orderwitness.probe.search import suspect_sets

ORDER = ("t::a", "t::b", "t::c", "t::d")


def reading(*scores: int) -> list[RankedTest]:
    return [
        RankedTest(nodeid=nodeid, score=score, reasons=("scored",))
        for nodeid, score in zip(ORDER, scores, strict=True)
    ]


def test_tiers_run_strongest_first_and_keep_the_captured_order() -> None:
    assert suspect_sets(ORDER, reading(1, 4, 0, 3)) == [
        (4, ("t::b",)),
        (3, ("t::b", "t::d")),
        (1, ("t::a", "t::b", "t::d")),
    ]


def test_a_tier_equal_to_a_stronger_one_or_to_the_whole_prefix_is_skipped() -> None:
    assert suspect_sets(ORDER, reading(4, 4, 2, 2)) == [(4, ("t::a", "t::b"))]


def test_with_no_score_there_is_no_hypothesis() -> None:
    assert suspect_sets(ORDER, reading(0, 0, 0, 0)) == []
    assert suspect_sets(ORDER, []) == []
