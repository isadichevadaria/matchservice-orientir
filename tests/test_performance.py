"""Проверка требования производительности (таблица 7): формирование подборки
не более 2 с при 1 000 профилей одного типа."""
import json
import statistics
import time
from pathlib import Path

from sqlalchemy import text

GEN_SQL = """
WITH u AS (
  INSERT INTO users (email, password_hash, role, full_name, consent_pd_at)
  SELECT 'load' || :prefix || '_' || g || '@test.ru', 'x', 'specialist', 'Нагрузочный профиль ' || g, now()
    FROM generate_series(1, :n) g RETURNING id
), p AS (
  INSERT INTO specialist_profiles (user_id, specialist_type, about, experience_years, price,
                                   session_format, verification_status)
  SELECT id, 'psychologist', 'Тестовый профиль', (random() * 20)::int, 1500 + (random() * 50)::int * 100,
         (ARRAY['online', 'both', 'offline'])[1 + (random() * 2)::int], 'verified' FROM u RETURNING id
), d AS (
  INSERT INTO specialist_directions
  SELECT p.id, d.id FROM p CROSS JOIN directions d
    JOIN direction_categories dc ON dc.category = d.category
   WHERE dc.specialist_type = 'psychologist' AND random() < 0.35
  ON CONFLICT DO NOTHING
)
INSERT INTO availability_slots (specialist_id, starts_at, ends_at)
SELECT p.id, date_trunc('day', now())::timestamp + (k || ' days')::interval + interval '11 hours',
       date_trunc('day', now())::timestamp + (k || ' days')::interval + interval '12 hours'
  FROM p, LATERAL (SELECT DISTINCT 1 + (random() * 20)::int AS k FROM generate_series(1, 3)) s
"""


import pytest

@pytest.mark.parametrize("size", [100, 500, 1000, 5000])
def test_matching_time_with_1000_profiles(new_client, directions, size):
    from app.db import engine
    with engine.begin() as conn:
        have = conn.execute(text("SELECT count(*) FROM specialist_profiles WHERE specialist_type='psychologist'")).scalar()
        conn.execute(text(GEN_SQL), {"n": max(0, size - have), "prefix": str(size)})
        total = conn.execute(text("SELECT count(*) FROM specialist_profiles WHERE specialist_type='psychologist'")).scalar()
    assert total >= size
    client, d = new_client(), directions("psychologist")
    body = {"specialist_type": "psychologist", "directions": [d["Выгорание"], d["Стресс на работе"], d["Самооценка"]],
            "extras": [d["Когнитивно-поведенческая терапия (КПТ)"]], "max_price": 4000, "session_format": "online"}
    client.post("/api/requests", body)  # прогрев
    times = []
    for _ in range(30):
        t0 = time.perf_counter()
        r = client.post("/api/requests", body)
        times.append(time.perf_counter() - t0)
        assert r.status_code == 201 and len(r.json()["recommendations"]) == 5
    report = {"profiles": total, "runs": len(times), "mean_s": round(statistics.mean(times), 3),
              "median_s": round(statistics.median(times), 3), "p95_s": round(sorted(times)[int(0.95 * len(times)) - 1], 3),
              "max_s": round(max(times), 3), "admissible": r.json()["admissible_count"]}
    Path(__file__).with_name(f"perf_report_{size}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print("\nПроизводительность:", report)
    if total <= 1000:
        assert report["max_s"] < 2.0
