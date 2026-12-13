"""Модели входных данных REST API (проверка типов и значений средствами Pydantic)."""
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from . import config
from .timezone import today

SpecialistType = Literal["psychologist", "mentor"]
Criterion = Literal["directions", "extras", "experience", "price", "availability"]
MeetingFormat = Literal["online", "offline"]


class RegisterIn(BaseModel):
    email: str = Field(min_length=5, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=150)
    role: Literal["client", "specialist"]
    consent: bool

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        name = " ".join(value.split())
        if len(name) < 2:
            raise ValueError("Укажите имя длиной не менее 2 символов")
        return " ".join(
            part.title() if part.islower() or part.isupper() else part
            for part in name.split()
        )

    @field_validator("consent")
    @classmethod
    def consent_required(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Необходимо согласие на обработку персональных данных")
        return v


class LoginIn(BaseModel):
    email: str
    password: str


class MatchRequestIn(BaseModel):
    specialist_type: SpecialistType
    directions: list[int] = Field(min_length=1, max_length=10)
    extras: list[int] = Field(default_factory=list, max_length=10)
    max_price: float = Field(gt=0, le=1_000_000)
    session_format: Literal["online", "offline", "any"] = "any"
    min_experience: Optional[int] = Field(default=None, ge=0, le=50)
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    ranks: Optional[dict[Criterion, int]] = None

    @model_validator(mode="after")
    def check(self):
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValueError("Дата окончания периода раньше даты начала")
        if self.date_to and self.date_to < today():
            raise ValueError("Период консультации уже прошел")
        start = max(self.date_from or today(), today())
        if self.date_to and (self.date_to - start).days > config.MAX_PERIOD_DAYS:
            raise ValueError(f"Период консультации не должен превышать {config.MAX_PERIOD_DAYS} дней")
        if self.ranks:
            values = sorted(self.ranks.values())
            if len(set(values)) != len(values) or min(values) < 1 or max(values) > 5:
                raise ValueError("Ранги критериев должны быть различными числами от 1 до 5")
        return self


class ApplicationIn(BaseModel):
    request_id: int
    specialist_id: int
    slot_id: int
    meeting_format: Optional[MeetingFormat] = None
    message: Optional[str] = Field(default=None, max_length=1000)


class DecisionIn(BaseModel):
    decision: Literal["accept", "reject"]


class AddressIn(BaseModel):
    address: str = Field(min_length=5, max_length=250)


class ProfileIn(BaseModel):
    specialist_type: SpecialistType
    about: str = Field(default="", max_length=4000)
    experience_years: int = Field(ge=0, le=70)
    price: int = Field(ge=1, le=1_000_000)
    session_format: Literal["online", "offline", "both"]
    district: Optional[str] = Field(default=None, max_length=100)
    metro: Optional[str] = Field(default=None, max_length=100)
    direction_ids: list[int] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def offline_location(self):
        self.district = (self.district or "").strip() or None
        self.metro = (self.metro or "").strip() or None
        if self.session_format == "online":
            self.district = self.metro = None
        elif not (self.district or self.metro):
            raise ValueError(f"Для очного формата укажите район или станцию метро ({config.OFFLINE_CITY})")
        return self


class CredentialIn(BaseModel):
    kind: Literal["education", "training", "experience"]
    title: str = Field(min_length=2, max_length=255)
    organization: str = Field(min_length=2, max_length=255)
    year: Optional[int] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    is_current: bool = False

    @field_validator("year")
    @classmethod
    def year_in_range(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and not 1950 <= v <= today().year:
            raise ValueError(f"Год должен быть в диапазоне от 1950 до {today().year}")
        return v

    @model_validator(mode="after")
    def work_period(self):
        if self.kind != "experience":
            if self.start_date is not None or self.end_date is not None or self.is_current:
                raise ValueError("Период работы доступен только для опыта работы")
            return self
        if self.year is not None:
            raise ValueError("Для опыта работы укажите период вместо года")
        if self.start_date is None:
            raise ValueError("Укажите начало работы")
        if self.is_current:
            if self.end_date is not None:
                raise ValueError("При отметке «Работаю сейчас» дата окончания должна отсутствовать")
        elif self.end_date is None:
            raise ValueError("Укажите окончание работы или отметьте «Работаю сейчас»")
        for value in (self.start_date, self.end_date):
            if value is not None and not date(1950, 1, 1) <= value <= today():
                raise ValueError("Даты работы должны быть от 1950 года до текущей даты")
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("Окончание работы не может быть раньше начала")
        return self


class SlotIn(BaseModel):
    starts_at: datetime                 # без пояса - московское время
    duration_minutes: int = Field(default=60, ge=15, le=240)


class ReviewIn(BaseModel):
    review_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["verified", "rejected"]
    comment: str = Field(default="", max_length=2000)
    checked_credentials: list[int] = Field(default_factory=list)


class DirectionIn(BaseModel):
    specialist_type: SpecialistType
    category: Literal["topic", "method", "area", "technology", "goal"]
    name: str = Field(min_length=2, max_length=150)


class SupportIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    message: str = Field(min_length=5, max_length=4000)
