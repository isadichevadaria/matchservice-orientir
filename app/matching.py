"""Модуль подбора специалистов (на основе знаний, двухэтапная схема).

Этап 1 - отсев профилей по обязательным ограничениям c1..c6, формула (1).
Этап 2 - ранжирование допустимых профилей взвешенной суммой частных оценок
x1..x5, формулы (2)-(7); веса по рангам критериев - формула (8);
вклад критерия в итоговую оценку - формула (9).

Модуль не обращается к базе данных и веб-фреймворку: на вход получает
запрос и список профилей, на выход возвращает подборку и объяснение.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from . import config
from . import timezone

CRITERIA = ("directions", "extras", "experience", "price", "availability")
CRITERION_TITLES = {
    "directions": "Направления",
    "extras": "Доп. предпочтения",
    "experience": "Опыт",
    "price": "Стоимость",
    "availability": "Доступность",
}
CONSTRAINTS = ("c1_verified", "c2_type", "c3_price", "c4_format", "c5_experience", "c6_slot")
# Ограничения, которые пользователь может ослабить, изменив анкету
RELAXABLE = {
    "c3_price": "Увеличьте допустимую стоимость консультации",
    "c4_format": "Выберите формат «любой» или другой формат встречи",
    "c5_experience": "Уменьшите требование к минимальному стажу",
    "c6_slot": "Расширьте период, в который вам удобна консультация",
}


@dataclass
class Profile:
    id: int
    name: str
    specialist_type: str
    verified: bool
    price: float
    session_format: str            # формат: онлайн (online), очно (offline), оба варианта (both)
    experience_years: int
    directions: set[int] = field(default_factory=set)   # основные направления D_s
    extras: set[int] = field(default_factory=set)       # доп. признаки M_s
    free_slots: list[datetime] = field(default_factory=list)


@dataclass
class Query:
    specialist_type: str
    max_price: float
    session_format: str            # формат: онлайн (online), очно (offline), любой (any)
    date_from: date
    date_to: date
    directions: set[int]           # D_q
    extras: set[int] = field(default_factory=set)       # M_q
    min_experience: Optional[int] = None
    ranks: dict[str, int] = field(default_factory=dict)  # критерий -> ранг (1 - важнейший)


@dataclass
class Candidate:
    profile: Profile
    scores: dict[str, float]        # частные оценки x_j
    contributions: dict[str, float]  # вклады v_j, баллы
    total: float                     # R в шкале [0; 1]
    nearest_slot: datetime
    days_to_slot: int
    position: int = 0

    def explanation(self) -> dict:
        return {
            "total_points": round(self.total * 100, 1),
            "criteria": [
                {
                    "criterion": c,
                    "title": CRITERION_TITLES[c],
                    "score": round(self.scores[c], 3),
                    "points": round(self.contributions[c], 1),
                }
                for c in self.contributions
            ],
            "days_to_slot": self.days_to_slot,
            "nearest_slot": self.nearest_slot.isoformat(),
        }


@dataclass
class MatchResult:
    candidates: list[Candidate]
    weights: dict[str, float]
    ranks: dict[str, int]
    admissible_count: int
    excluded: dict[str, int]
    hint: Optional[dict] = None


def format_compatible(requested: str, offered: str) -> bool:
    """c4: формат специалиста совместим с запрошенным."""
    return requested == "any" or offered == "both" or requested == offered


def slots_in_period(p: Profile, q: Query, now: datetime) -> list[datetime]:
    return sorted(s for s in p.free_slots
                  if s >= now and q.date_from <= s.date() <= q.date_to)


def check_constraints(p: Profile, q: Query, now: datetime) -> dict[str, bool]:
    """Функции c_k(q, s) формулы (1); незаданное условие считается выполненным."""
    return {
        "c1_verified": p.verified,
        "c2_type": p.specialist_type == q.specialist_type,
        "c3_price": p.price <= q.max_price,
        "c4_format": format_compatible(q.session_format, p.session_format),
        "c5_experience": q.min_experience is None or p.experience_years >= q.min_experience,
        "c6_slot": bool(slots_in_period(p, q, now)),
    }


def active_criteria(q: Query) -> list[str]:
    """Если доп. предпочтения не заданы, критерий x2 исключается из расчета."""
    return [c for c in CRITERIA if c != "extras" or q.extras]


def normalize_ranks(q: Query, criteria: list[str]) -> dict[str, int]:
    """Ранги 1..n для участвующих критериев; без ранжирования - порядок по умолчанию."""
    default_pos = {c: i for i, c in enumerate(config.DEFAULT_ORDER)}
    if q.ranks and all(c in q.ranks for c in criteria):
        order = sorted(criteria, key=lambda c: (q.ranks[c], default_pos[c]))
    else:
        order = sorted(criteria, key=lambda c: default_pos[c])
    return {c: i + 1 for i, c in enumerate(order)}


def rank_weights(ranks: dict[str, int]) -> dict[str, float]:
    """Формула (8), метод ранговых сумм: w_j = 2(n - r_j + 1) / (n(n + 1))."""
    n = len(ranks)
    return {c: 2 * (n - r + 1) / (n * (n + 1)) for c, r in ranks.items()}


def coverage(requested: set[int], offered: set[int]) -> float:
    """Формулы (2) и (3): доля требований запроса, закрытых профилем."""
    return len(requested & offered) / len(requested) if requested else 0.0


def match(q: Query, profiles: list[Profile], now: Optional[datetime] = None,
          top_n: Optional[int] = None) -> MatchResult:
    now = now or timezone.now()
    top_n = top_n or config.TOP_N
    horizon = config.HORIZON_DAYS
    e_ref = config.REFERENCE_EXPERIENCE

    # ---- этап 1: отсев по обязательным ограничениям, формула (1)
    admissible: list[Profile] = []
    excluded = {k: 0 for k in CONSTRAINTS}
    for p in profiles:
        flags = check_constraints(p, q, now)
        if all(flags.values()):
            admissible.append(p)
            continue
        # счетчики причин исключения ведутся по проверенным профилям нужного типа
        if flags["c1_verified"] and flags["c2_type"]:
            for k in RELAXABLE:
                if not flags[k]:
                    excluded[k] += 1
        else:
            excluded["c1_verified" if not flags["c1_verified"] else "c2_type"] += 1

    criteria = active_criteria(q)
    ranks = normalize_ranks(q, criteria)
    weights = rank_weights(ranks)

    if not admissible:
        relax = {k: excluded[k] for k in RELAXABLE}
        worst = max(relax, key=relax.get)
        hint = None
        if relax[worst] > 0:
            hint = {"constraint": worst, "excluded": relax[worst], "advice": RELAXABLE[worst]}
        return MatchResult([], weights, ranks, 0, excluded, hint)

    # ---- этап 2: частные оценки, формулы (2)-(6)
    p_min = min(p.price for p in admissible)
    period_start = max(now.date(), q.date_from)
    candidates: list[Candidate] = []
    for p in admissible:
        nearest = slots_in_period(p, q, now)[0]
        dt_days = max(0, (nearest.date() - now.date()).days)
        availability_days = (nearest.date() - period_start).days
        x = {
            "directions": coverage(q.directions, p.directions),            # (2)
            "extras": coverage(q.extras, p.extras),                        # (3)
            "experience": min(p.experience_years / e_ref, 1.0),            # (4)
            "price": p_min / p.price,                                      # (5)
            "availability": max(0.0, 1 - availability_days / horizon),     # (6)
        }
        x = {c: x[c] for c in criteria}
        total = sum(weights[c] * x[c] for c in criteria)                   # (7)
        contrib = {c: 100 * weights[c] * x[c] for c in sorted(criteria, key=ranks.get)}  # (9)
        candidates.append(Candidate(p, x, contrib, total, nearest, dt_days))

    # упорядочение: R по убыванию, затем x1 по убыванию, затем более ранний слот
    candidates.sort(key=lambda c: (-round(c.total, 10), -c.scores["directions"], c.nearest_slot))
    for i, c in enumerate(candidates, start=1):
        c.position = i
    return MatchResult(candidates[:top_n], weights, ranks, len(admissible), excluded)
