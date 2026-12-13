"""Наполнение базы тестовыми данными: справочник направлений, специалисты,
сведения о квалификации, расписание и демонстрационные учетные записи.
Все персоналии вымышлены. Запуск: python -m db.seed"""
import random
import sys
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, timezone  # noqa: E402
from app.db import engine, execute, init_schema, row, scalar  # noqa: E402
from app.security import hash_password  # noqa: E402

DIRECTIONS = {
    ("psychologist", "topic"): ["Выгорание", "Стресс на работе", "Самооценка", "Тревога и беспокойство",
                                "Отношения в паре", "Детско-родительские отношения", "Конфликты с окружающими",
                                "Адаптация к переменам", "Поиск себя и смыслов", "Прокрастинация",
                                "Утрата и горевание", "Эмоциональная регуляция"],
    ("psychologist", "method"): ["Когнитивно-поведенческая терапия (КПТ)", "Гештальт-терапия", "Схема-терапия",
                                 "Психоаналитический подход", "Системная семейная терапия",
                                 "Экзистенциальный подход", "Клиент-центрированный подход", "Транзактный анализ"],
    ("mentor", "area"): ["Backend-разработка", "Frontend-разработка", "Аналитика данных", "Data Science и ML",
                         "Управление продуктом", "Управление проектами", "DevOps", "Тестирование (QA)",
                         "UX/UI-дизайн", "Системный анализ"],
    ("mentor", "technology"): ["Python", "Java", "JavaScript и TypeScript", "SQL", "Go", "Kubernetes",
                               "React", "Power BI"],
    ("mentor", "goal"): ["Смена профессии", "Подготовка к собеседованию", "Рост до следующего грейда",
                         "Переход в менеджмент", "Разбор резюме и портфолио", "Выбор технологии для изучения",
                         "Запуск pet-проекта"],
}

FIRST_F = ["Ирина", "Мария", "Елена", "Ольга", "Наталья", "Татьяна", "Светлана", "Юлия", "Анастасия",
           "Екатерина", "Дарья", "Ксения", "Алина", "Вероника", "Полина", "Марина"]
LAST_F = ["Ковалева", "Морозова", "Волкова", "Лебедева", "Соколова", "Новикова", "Павлова", "Семенова",
          "Голубева", "Виноградова", "Богданова", "Воробьева", "Федорова", "Михайлова", "Беляева", "Тарасова"]
FIRST_M = ["Алексей", "Дмитрий", "Сергей", "Андрей", "Максим", "Илья", "Павел", "Роман", "Кирилл",
           "Артем", "Николай", "Егор", "Михаил", "Владимир", "Денис", "Константин"]
LAST_M = ["Орлов", "Кузнецов", "Зайцев", "Попов", "Смирнов", "Белов", "Крылов", "Гусев", "Титов",
          "Комаров", "Савельев", "Ершов", "Никитин", "Фролов", "Медведев", "Власов"]

# Очный прием - только в Москве: район и ближайшая станция метро
MOSCOW_PLACES = [("Пресненский", "Улица 1905 года"), ("Хамовники", "Парк культуры"), ("Тверской", "Пушкинская"),
                 ("Басманный", "Бауманская"), ("Замоскворечье", "Новокузнецкая"), ("Таганский", "Таганская"),
                 ("Арбат", "Смоленская"), ("Мещанский", "Проспект Мира"), ("Сокол", "Сокол"),
                 ("Раменки", "Университет")]

# Минимальный корректный PDF: демонстрационный «скан» документа о квалификации
DEMO_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")

UNIVERSITIES = ["МГУ имени М. В. Ломоносова", "СПбГУ", "НИУ ВШЭ", "МГППУ", "РГГУ", "КФУ", "УрФУ", "РУДН"]
COMPANIES = ["Финтех-компания", "Маркетплейс", "Интернет-провайдер", "Розничный банк", "ИТ-интегратор",
             "Онлайн-кинотеатр", "Логистическая компания", "Производственный холдинг"]


def name(rng: random.Random) -> str:
    if rng.random() < 0.6:
        return f"{rng.choice(FIRST_F)} {rng.choice(LAST_F)}"
    return f"{rng.choice(FIRST_M)} {rng.choice(LAST_M)}"


def save_demo_document(upload_dir: Path) -> str:
    upload_dir.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex + ".pdf"
    (upload_dir / key).write_bytes(DEMO_PDF)
    return key


def seed(n_psy: int = 24, n_mentor: int = 20, rng_seed: int = 26, upload_dir: Path | None = None) -> dict:
    rng = random.Random(rng_seed)
    upload_dir = Path(upload_dir or config.QUALIFICATION_UPLOAD_DIR)
    init_schema()
    today = timezone.day_start(timezone.today())
    demo_hash = hash_password("demo12345")
    with engine.begin() as db:
        ids: dict = {}
        for (stype, cat), names in DIRECTIONS.items():
            for n in names:
                ids.setdefault((stype, cat), []).append(scalar(
                    db, "INSERT INTO directions (specialist_type, category, name) VALUES (:t, :c, :n) RETURNING id",
                    t=stype, c=cat, n=n))

        admin_id = scalar(db, """INSERT INTO users (email, password_hash, role, full_name, consent_pd_at)
                                 VALUES ('admin@demo.ru', :h, 'admin', 'Администратор сервиса', now()) RETURNING id""",
                          h=hash_password("admin12345"))
        execute(db, """INSERT INTO users (email, password_hash, role, full_name, consent_pd_at)
                       VALUES ('client@demo.ru', :h, 'client', 'Анна Смирнова', now())""", h=demo_hash)

        used_names = set()
        for stype, count in (("psychologist", n_psy), ("mentor", n_mentor)):
            for i in range(1, count + 1):
                full = name(rng)
                while full in used_names:
                    full = name(rng)
                used_names.add(full)
                if stype == "psychologist" and i == 1:
                    full = "Ирина Ковалева"
                email = f"{'psy' if stype == 'psychologist' else 'mentor'}{i}@demo.ru"
                uid = scalar(db, """INSERT INTO users (email, password_hash, role, full_name, consent_pd_at)
                                    VALUES (:e, :h, 'specialist', :n, now()) RETURNING id""",
                             e=email, h=demo_hash, n=full)
                exp = rng.randint(1, 20)
                if stype == "psychologist":
                    price = rng.choice(range(2000, 6501, 500))
                    main = rng.sample(ids[(stype, "topic")], rng.randint(3, 6))
                    extra = rng.sample(ids[(stype, "method")], rng.randint(1, 3))
                    about = ("Практикующий психолог. Работаю с запросами взрослых клиентов в "
                             "бережном и структурированном формате, помогаю сформулировать цель встреч.")
                else:
                    price = rng.choice(range(1500, 7001, 500))
                    main = (rng.sample(ids[(stype, "area")], rng.randint(1, 2))
                            + rng.sample(ids[(stype, "technology")], rng.randint(1, 3)))
                    extra = rng.sample(ids[(stype, "goal")], rng.randint(2, 4))
                    about = (f"Опыт в индустрии {exp} лет. Помогаю специалистам выстроить план развития, "
                             "подготовиться к собеседованиям и разобрать рабочие задачи.")
                fmt = rng.choices(["online", "both", "offline"], weights=[6, 3, 1])[0]
                status = "verified"
                if i in (count - 2, count - 1):
                    status = "pending"
                elif i == count:
                    status = "rejected" if stype == "psychologist" else "draft"
                if stype == "psychologist" and i == 1:
                    exp, price, fmt, status = 9, 3500, "both", "verified"
                district, metro = rng.choice(MOSCOW_PLACES) if fmt != "online" else (None, None)
                pid = scalar(db, """INSERT INTO specialist_profiles (user_id, specialist_type, about, experience_years,
                                                                   price, session_format, district, metro,
                                                                   verification_status)
                                    VALUES (:u, :t, :a, :e, :p, :f, :di, :me, :s) RETURNING id""",
                             u=uid, t=stype, a=about, e=exp, p=price, f=fmt, di=district, me=metro, s=status)
                for d in set(main + extra):
                    execute(db, "INSERT INTO specialist_directions VALUES (:s, :d)", s=pid, d=d)
                year = timezone.today().year
                if stype == "psychologist":
                    creds = [("education", "Высшее образование по специальности «Психология»",
                              rng.choice(UNIVERSITIES), year - exp - rng.randint(1, 4)),
                             ("training", "Программа повышения квалификации по выбранному методу",
                              "Институт практической психологии", year - rng.randint(0, exp))]
                else:
                    creds = [("experience", "Ведущий специалист / руководитель направления",
                              rng.choice(COMPANIES), year - rng.randint(0, 3)),
                             ("education", "Высшее техническое образование", rng.choice(UNIVERSITIES),
                              year - exp - rng.randint(1, 3))]
                for kind, title, org, y in creds:
                    # у профилей, прошедших или ожидающих проверку, документы прикреплены
                    key = save_demo_document(upload_dir) if status in ("verified", "pending") else None
                    start_date = date(year - exp, 1, 1) if kind == "experience" else None
                    # Чередуем текущую и завершённую работу без изменения генератора случайных данных.
                    end_date = date(year - 1, 12, 1) if kind == "experience" and i % 2 == 0 else None
                    is_current = kind == "experience" and end_date is None
                    execute(db, """INSERT INTO credentials (specialist_id, kind, title, organization, year, is_checked,
                                                            start_date, end_date, is_current,
                                                            file_name, file_key, file_type, file_size)
                                   VALUES (:s, :k, :t, :o, :y, :c, :sd, :ed, :current, :fn, :fk, :ft, :fs)""",
                            s=pid, k=kind, t=title, o=org, y=None if start_date else y,
                            sd=start_date, ed=end_date, current=is_current, c=status == "verified" and key is not None,
                            fn="document.pdf" if key else None, fk=key,
                            ft="application/pdf" if key else None, fs=len(DEMO_PDF) if key else None)
                if status == "verified":
                    execute(db, """INSERT INTO verification_reviews (specialist_id, admin_id, decision, comment)
                                   VALUES (:s, :a, 'verified', 'Документы об образовании и опыте подтверждены')""",
                            s=pid, a=admin_id)
                    first = 1 if (stype == "psychologist" and i == 1) else rng.randint(1, 16)
                    days = sorted({first} | set(rng.sample(range(first, 22), rng.randint(1, 4))))
                    for day in days:
                        start = today + timedelta(days=day, hours=rng.choice([10, 11, 12, 14, 16, 18, 19]))
                        execute(db, """INSERT INTO availability_slots (specialist_id, starts_at, ends_at)
                                       VALUES (:s, :b, :e) ON CONFLICT DO NOTHING""",
                                s=pid, b=start, e=start + timedelta(minutes=60 if stype == "psychologist" else 90))
        return {"directions": sum(len(v) for v in ids.values()),
                "specialists": n_psy + n_mentor,
                "slots": scalar(db, "SELECT count(*) FROM availability_slots")}


if __name__ == "__main__":
    print(seed())
