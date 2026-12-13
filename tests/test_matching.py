"""Модульные тесты модуля подбора: формулы (1)-(9) и пример расчета (таблица 11)."""
from datetime import date, datetime, timedelta

import pytest

from app import config
from app.matching import Profile, Query, format_compatible, match, normalize_ranks, rank_weights

NOW = datetime(2026, 11, 22, 9, 0)
# справочник примера: темы 1-3, методы 11-13
BURNOUT, STRESS, SELF = 1, 2, 3
CBT, SCHEMA, GESTALT = 11, 12, 13


def slot(days):
    return NOW.replace(hour=12) + timedelta(days=days)


def example_profiles():
    """Шесть профилей психологов из условного примера параграфа 2.2."""
    return [
        Profile(1, "П1", "psychologist", True, 3500, "online", 8, {BURNOUT, STRESS}, {CBT, SCHEMA}, [slot(2)]),
        Profile(2, "П2", "psychologist", True, 2500, "online", 4, {BURNOUT, STRESS, SELF}, {GESTALT}, [slot(1)]),
        Profile(3, "П3", "psychologist", True, 4000, "both", 12, {STRESS, SELF}, {CBT}, [slot(6)]),
        Profile(4, "П4", "psychologist", True, 5000, "online", 15, {BURNOUT, SELF}, {CBT}, [slot(3)]),
        Profile(5, "П5", "psychologist", True, 3000, "offline", 10, {BURNOUT, STRESS, SELF}, {CBT}, [slot(2)]),
        Profile(6, "П6", "psychologist", False, 2000, "online", 7, {BURNOUT, STRESS}, {CBT}, [slot(1)]),
    ]


def example_query(**kw):
    params = dict(specialist_type="psychologist", max_price=4000, session_format="online",
                  date_from=NOW.date(), date_to=NOW.date() + timedelta(days=14),
                  directions={BURNOUT, STRESS, SELF}, extras={CBT},
                  ranks={"directions": 1, "experience": 2, "extras": 3, "price": 4, "availability": 5})
    params.update(kw)
    return Query(**params)


def test_rank_weights_formula_8():
    w = rank_weights({"a": 1, "b": 2, "c": 3, "d": 4, "e": 5})
    assert [round(w[k], 3) for k in "abcde"] == [0.333, 0.267, 0.2, 0.133, 0.067]
    assert sum(w.values()) == pytest.approx(1.0)
    assert sum(rank_weights({"a": 1, "b": 2, "c": 3, "d": 4}).values()) == pytest.approx(1.0)


def test_example_from_table_11():
    res = match(example_query(), example_profiles(), now=NOW)
    got = [(c.profile.name, round(c.total * 100, 1)) for c in res.candidates]
    assert got == [("П3", 81.0), ("П1", 78.8), ("П2", 63.5)]
    p1 = next(c for c in res.candidates if c.profile.name == "П1")
    assert [round(p1.scores[k], 3) for k in ("directions", "extras", "experience", "price", "availability")] \
        == [0.667, 1.0, 0.8, 0.714, 0.857]
    assert res.admissible_count == 3


def test_constraints_exclude_p4_p5_p6():
    res = match(example_query(), example_profiles(), now=NOW)
    names = {c.profile.name for c in res.candidates}
    assert names.isdisjoint({"П4", "П5", "П6"})
    assert res.excluded["c3_price"] == 1 and res.excluded["c4_format"] == 1 and res.excluded["c1_verified"] == 1


def test_contributions_sum_to_total_formula_9():
    for c in match(example_query(), example_profiles(), now=NOW).candidates:
        assert sum(c.contributions.values()) == pytest.approx(100 * c.total)


def test_no_violations_in_result():
    q = example_query(max_price=3600, min_experience=5)
    for c in match(q, example_profiles(), now=NOW).candidates:
        p = c.profile
        assert p.verified and p.price <= 3600 and p.experience_years >= 5
        assert format_compatible("online", p.session_format)


def test_extras_excluded_when_not_given():
    res = match(example_query(extras=set(), ranks={}), example_profiles(), now=NOW)
    assert "extras" not in res.weights and len(res.weights) == 4
    assert sum(res.weights.values()) == pytest.approx(1.0)


def test_default_order_x1_x2_x3_x5_x4():
    q = example_query(ranks={})
    assert normalize_ranks(q, ["directions", "extras", "experience", "price", "availability"]) == \
        {"directions": 1, "extras": 2, "experience": 3, "availability": 4, "price": 5}


def test_empty_result_gives_hint_on_strongest_constraint():
    res = match(example_query(max_price=1000), example_profiles(), now=NOW)
    assert res.candidates == []
    assert res.hint["constraint"] == "c3_price"
    assert res.hint["excluded"] == 5


def test_slot_outside_period_excludes_profile():
    q = example_query(date_from=NOW.date() + timedelta(days=3), date_to=NOW.date() + timedelta(days=5))
    assert match(q, example_profiles(), now=NOW).candidates == []


@pytest.mark.parametrize("start_offset", [20, -3])
def test_availability_uses_effective_period_start(start_offset):
    first_day = max(start_offset, 0)
    q = example_query(date_from=slot(start_offset).date(), date_to=slot(first_day + 7).date())
    profiles = [
        Profile(1, "П1", "psychologist", True, 3500, "online", 8, {BURNOUT}, {CBT}, [slot(first_day)]),
        Profile(2, "П2", "psychologist", True, 3500, "online", 8, {BURNOUT}, {CBT}, [slot(first_day + 2)]),
    ]

    candidates = match(q, profiles, now=NOW).candidates

    assert [c.profile.id for c in candidates] == [1, 2]
    assert candidates[0].scores["availability"] == 1
    assert candidates[1].scores["availability"] == pytest.approx(1 - 2 / config.HORIZON_DAYS)
    assert [c.explanation()["days_to_slot"] for c in candidates] == [first_day, first_day + 2]


def test_tie_break_by_directions_then_earlier_slot():
    a = Profile(1, "A", "mentor", True, 3000, "online", 10, {1}, set(), [slot(3)])
    b = Profile(2, "B", "mentor", True, 3000, "online", 10, {1}, set(), [slot(3) + timedelta(hours=2)])
    q = Query("mentor", 5000, "any", NOW.date(), NOW.date() + timedelta(days=14), {1})
    assert [c.profile.name for c in match(q, [b, a], now=NOW).candidates] == ["A", "B"]


def test_top_n_limit():
    profiles = [Profile(i, f"S{i}", "mentor", True, 2000 + i, "online", 5, {1}, set(), [slot(1)]) for i in range(20)]
    q = Query("mentor", 9000, "online", NOW.date(), NOW.date() + timedelta(days=14), {1})
    assert len(match(q, profiles, now=NOW).candidates) == 5


@pytest.mark.parametrize("req,offer,ok", [("online", "online", True), ("online", "offline", False),
                                          ("online", "both", True), ("offline", "both", True),
                                          ("any", "offline", True), ("offline", "online", False)])
def test_format_compatibility(req, offer, ok):
    assert format_compatible(req, offer) is ok
