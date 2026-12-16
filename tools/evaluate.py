"""Модельный эксперимент: сравнение алгоритма подбора с базовыми сценариями каталога
(те же фильтры, сортировка по цене или по стажу) на случайных запросах.
Запуск: DATABASE_URL=... python -m tools.evaluate"""
import json
import random
import statistics
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import timezone  # noqa: E402
from app.db import engine, rows  # noqa: E402
from app.matching import Query, check_constraints, coverage, match, slots_in_period  # noqa: E402
from app.services.matching_service import EXTRA_CATEGORIES, MAIN_CATEGORIES, load_profiles  # noqa: E402
from db.seed import seed  # noqa: E402

N_QUERIES = 300
CRITERIA = ["directions", "extras", "experience", "price", "availability"]


def top_metrics(q, items, now):
    """Метрики первых пяти кандидатов: покрытие запроса, метод/задача, дни до слота, цена."""
    if not items:
        return None
    return {
        "x1": statistics.mean(coverage(q.directions, p.directions) for p in items),
        "x2": statistics.mean(coverage(q.extras, p.extras) for p in items) if q.extras else None,
        "days": statistics.mean((slots_in_period(p, q, now)[0].date() - now.date()).days for p in items),
        "price": statistics.mean(p.price for p in items),
        "full_cover": sum(coverage(q.directions, p.directions) == 1 for p in items) / len(items),
    }


def relax(q, hint):
    c = hint["constraint"]
    if c == "c3_price":
        q.max_price *= 1.5
    elif c == "c4_format":
        q.session_format = "any"
    elif c == "c5_experience":
        q.min_experience = None
    elif c == "c6_slot":
        q.date_to += timedelta(days=14)
    return q


def main():
    with tempfile.TemporaryDirectory() as docs:      # демо-документы эксперименту не нужны
        seed(n_psy=200, n_mentor=200, rng_seed=7, upload_dir=Path(docs))
    rng = random.Random(2026)
    now = timezone.now()
    with engine.begin() as db:
        dirs = rows(db, """SELECT d.id, dc.specialist_type, d.category FROM directions d
                            JOIN direction_categories dc ON dc.category = d.category ORDER BY d.id""")
        catalog = {t: load_profiles(db, t, now, now.date() + timedelta(days=40)) for t in ("psychologist", "mentor")}
    agg = {k: {m: [] for m in ("x1", "x2", "days", "price", "full_cover")} for k in ("algo", "by_price", "by_exp")}
    empty, recovered, nonempty = 0, 0, 0
    for i in range(N_QUERIES):
        t = rng.choice(["psychologist", "mentor"])
        main_ids = [d["id"] for d in dirs if d["specialist_type"] == t and d["category"] in MAIN_CATEGORIES]
        extra_ids = [d["id"] for d in dirs if d["specialist_type"] == t and d["category"] in EXTRA_CATEGORIES]
        order = CRITERIA[:]
        rng.shuffle(order)
        q = Query(specialist_type=t, max_price=rng.choice([2500, 3000, 3500, 4000, 5000, 6000]),
                  session_format=rng.choice(["online", "online", "any", "offline"]),
                  date_from=now.date(), date_to=now.date() + timedelta(days=rng.choice([7, 14, 21])),
                  directions=set(rng.sample(main_ids, rng.randint(1, 3))),
                  extras=set(rng.sample(extra_ids, 1)) if rng.random() < 0.7 else set(),
                  min_experience=rng.choice([None, None, 3, 5, 10]),
                  ranks={c: r + 1 for r, c in enumerate(order)})
        res = match(q, catalog[t], now=now)
        if not res.candidates:
            empty += 1
            if res.hint and match(relax(q, res.hint), catalog[t], now=now).candidates:
                recovered += 1
            continue
        nonempty += 1
        admissible = [p for p in catalog[t] if all(check_constraints(p, q, now).values())]
        variants = {
            "algo": [c.profile for c in res.candidates],
            "by_price": sorted(admissible, key=lambda p: (p.price, p.id))[:5],
            "by_exp": sorted(admissible, key=lambda p: (-p.experience_years, p.id))[:5],
        }
        for k, items in variants.items():
            m = top_metrics(q, items, now)
            for key, val in m.items():
                if val is not None:
                    agg[k][key].append(val)
    # серия жестких запросов для проверки подсказки при пустой подборке (ФТ-8)
    strict_empty = strict_recovered = 0
    for i in range(200):
        t = rng.choice(["psychologist", "mentor"])
        main_ids = [d["id"] for d in dirs if d["specialist_type"] == t and d["category"] in MAIN_CATEGORIES]
        q = Query(specialist_type=t, max_price=rng.choice([1500, 2000, 2500]),
                  session_format=rng.choice(["offline", "online"]),
                  date_from=now.date() + timedelta(days=rng.randint(1, 10)),
                  date_to=now.date() + timedelta(days=rng.randint(10, 12)),
                  directions=set(rng.sample(main_ids, 2)), min_experience=rng.choice([10, 15, 18]))
        res = match(q, catalog[t], now=now)
        if not res.candidates:
            strict_empty += 1
            if res.hint and match(relax(q, res.hint), catalog[t], now=now).candidates:
                strict_recovered += 1
    report = {"queries": N_QUERIES, "strict_queries": 200, "strict_empty": strict_empty,
              "strict_recovered_by_one_hint": strict_recovered, "nonempty": nonempty, "empty": empty, "recovered_by_hint": recovered,
              "catalog": {t: len(v) for t, v in catalog.items()}}
    for k, m in agg.items():
        report[k] = {key: round(statistics.mean(v), 3) for key, v in m.items() if v}
    out = Path(__file__).with_name("evaluation_report.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
