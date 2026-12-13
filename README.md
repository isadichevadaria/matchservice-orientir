# Веб-сервис подбора психолога или ментора

**Автор проекта:** Исадичева Дарья Алексеевна, ДПИ22-1

Python-приложение с REST API и веб-интерфейсом. Основные функции: заполнение анкеты
с указанием условий и приоритетов, подбор специалистов, бронирование слотов и обработка заявок. Предусмотрены
управление профилями и расписанием, а также модерация. Для хранения данных
используется PostgreSQL, для запуска приложения — Uvicorn.

## Среда выполнения

| Компонент | Зависимости |
|---|---|
| Сервер | Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2 Core, psycopg |
| База данных | PostgreSQL 14+ |
| Клиент | HTML, CSS, JavaScript, Bootstrap 5.3 |
| Проверки | pytest, requests |
| Контейнеры | Docker, Docker Compose |

Python-пакеты перечислены в `requirements.txt`. Bootstrap и файлы шрифтов включены
в каталог `static/`.

## Структура

```text
app/                      Python-пакет приложения
  matching.py             функция match и структуры данных
  config.py               чтение переменных окружения
  routers/                HTTP-маршруты
  services/               операции с данными и файлами
db/                       SQL-схема, миграции, скрипт seed
static/                   HTML, JavaScript, CSS, шрифты, Bootstrap
tests/                    pytest и сохраненные результаты прогонов
tools/                    скрипты evaluate и evaluate_offline
docs/                     исходники диаграмм
uploads/qualifications/   файлы вложений
Dockerfile                инструкция сборки образа app
docker-compose.yml        сервисы app, db и том pgdata
.env.example              шаблон переменных окружения
```

Файлы диаграмм: [erd.puml](docs/erd.puml), [diagrams.drawio](docs/diagrams.drawio).

## Конфигурация

Рабочий каталог для команд — корень репозитория. При отсутствии `.env`
скопируйте шаблон:

```bash
cp .env.example .env
```

Замените значение `SECRET_KEY` в `.env`. Генерация случайной строки:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

| Переменная | Назначение |
|---|---|
| `DATABASE_URL` | Строка подключения SQLAlchemy к PostgreSQL |
| `SECRET_KEY` | Ключ подписи токенов |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Параметры SMTP |
| `ADMIN_EMAIL` | Получатель обращений из формы поддержки |
| `QUALIFICATION_UPLOAD_DIR` | Каталог вложений; по умолчанию `uploads/qualifications/` |

Полный набор параметров и значений по умолчанию — в `app/config.py`.
Переменные процесса имеют приоритет над одноименными записями `.env`.

## Запуск: Python

Предварительно установите Python 3.11+ и запустите PostgreSQL 14+.

1. Подготовьте виртуальное окружение:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

   Активация в Windows: `.venv\Scripts\activate`.


2. Запишите в `.env` адрес БД и пароль своего пользователя PostgreSQL:

   ```dotenv
   DATABASE_URL=postgresql+psycopg://postgres:ВАШ_ПАРОЛЬ@localhost:5432/matching
   ```

3. Для новой установки создайте БД `matching` и выполните инициализацию:

   ```bash
   createdb -h localhost -p 5432 -U postgres matching
   python -m db.seed
   ```

   **`db.seed` удаляет и заново создает таблицы проекта.** Выполняйте команду
   только при первичной настройке или намеренном сбросе данных.
   Для существующей БД используйте `python -m db.migrate`.


4. Запустите Uvicorn:

   ```bash
   python -m uvicorn app.main:app --reload
   ```

Остановка процесса: `Ctrl+C`.

## Запуск: Docker Compose

Требуется запущенный Docker с поддержкой Compose. Сборка и запуск сервисов:

```bash
docker compose up -d --build
```

Инициализация **только новой БД или намеренный сброс демо-данных**:

```bash
docker compose exec app python -m db.seed
```

Образы: `python:3.12-slim` и `postgres:16`. В сервисе `app` строка `DATABASE_URL`
задана через `docker-compose.yml` и указывает на `db:5432`.
Значение `DATABASE_URL` из локального `.env` не переопределяет эту настройку.

Журнал `app` и остановка сервисов:

```bash
docker compose logs --tail=50 app
docker compose down
```

Данные PostgreSQL размещаются в томе `pgdata`.
**`docker compose down -v` удаляет том вместе с содержимым БД.**

## HTTP-адреса

- Интерфейс: [http://127.0.0.1:8000](http://127.0.0.1:8000).
- Swagger UI: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).
- Health endpoint: [http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health).

## Демо-аккаунты

После `db.seed` доступны следующие учетные записи:

| Роль | Логин | Пароль |
|---|---|---|
| Клиент | `client@demo.ru` | `demo12345` |
| Психолог | `psy1@demo.ru` | `demo12345` |
| Ментор | `mentor1@demo.ru` | `demo12345` |
| Администратор | `admin@demo.ru` | `admin12345` |

Подсказка с основными аккаунтами есть на странице входа. Скрипт также создает
справочники, профили, слоты и PDF-вложения с тестовым содержимым.
Статус оплаты и страница онлайн-встречи работают в демо-режиме.
Часовой пояс интерфейса — МСК; город для очных встреч — Москва.

## SMTP

Пример `.env` для Яндекс Почты:

```dotenv
SMTP_HOST=smtp.yandex.ru
SMTP_PORT=587
SMTP_USER=your.name@yandex.ru
SMTP_PASSWORD=пароль_приложения_яндекса
ADMIN_EMAIL=your.name@yandex.ru
```

`SMTP_USER` — полный адрес отправителя. В `SMTP_PASSWORD` укажите
[пароль приложения](https://id.yandex.ru/security/app-passwords) типа «Почта».
Транспорт — SMTP с STARTTLS на порту 587. Для применения изменений перезапустите
локальный процесс или выполните `docker compose up -d --build app`.

Без полного набора SMTP-параметров и при ошибке отправки сообщения дописываются
в `notifications.log`. Успешная SMTP-отправка в этот файл не записывается.
В контейнере путь журнала — `/srv/notifications.log`; для хранения вне контейнера
используйте отдельный том или копирование файла.

## Файловое хранилище

Вложения записываются в `uploads/qualifications/` или в каталог,
заданный через `QUALIFICATION_UPLOAD_DIR`. Compose монтирует локальную папку
в `/srv/uploads/qualifications`. Для восстановления данных нужны копия БД
и соответствующие ей файлы вложений.

## Миграции

Перед миграцией сохраните БД, `.env` и каталог вложений.
Команда для Python-окружения — `python -m db.migrate`;
для обновленного Docker-образа — `docker compose run --rm app python -m db.migrate`.

## Тесты

**Используйте отдельную БД `matching_test`: фикстуры пересоздают ее таблицы.**
HTTP-сервер тесты запускают автоматически. Базу создавайте один раз, если ее еще нет.

Локально, с активированным окружением и запущенным PostgreSQL:

```bash
createdb -h localhost -p 5432 -U postgres matching_test
export TEST_DATABASE_URL='postgresql+psycopg://postgres:ВАШ_ПАРОЛЬ@localhost:5432/matching_test'
python -m pytest -v
```

Для Docker предварительно соберите `app` и запустите сервисы по инструкции выше.
Создание тестовой БД:

```bash
docker compose exec db createdb -U postgres matching_test
```

Полный Docker-прогон с выводом в терминал, без изменения сохраненных файлов проекта:

```bash
docker compose run --rm -T -v /srv/uploads/qualifications \
  -e TEST_DATABASE_URL='postgresql+psycopg://postgres:postgres@db:5432/matching_test' \
  app python -m pytest -v --color=yes -o console_output_style=classic
```

Временные файлы удаляются вместе с контейнером и его анонимным томом.
Для обновления XML, TXT и четырех JSON по текущим путям (Bash/Zsh):

```bash
set -o pipefail
docker compose run --rm -T -v /srv/uploads/qualifications \
  -v "$PWD/tests:/srv/tests" \
  -e TEST_DATABASE_URL='postgresql+psycopg://postgres:postgres@db:5432/matching_test' \
  -e PYTHONDONTWRITEBYTECODE=1 \
  app python -m pytest -v -s --color=no -p no:cacheprovider \
    --junitxml=tests/reports/pytest_report.xml \
  2>&1 | tee tests/reports/pytest_output.txt
```

Эта команда подключает существующий каталог `tests` и перезаписывает
`tests/reports/pytest_report.xml`, `tests/reports/pytest_output.txt`
и `tests/perf_report_*.json`. Тестовые уведомления дописываются в
`tests/notifications_test.log`. Кэш pytest и новые файлы байткода отключены.

Дополнительные скрипты: `tools/evaluate_offline.py` — расчеты без SQL и HTTP;
`tools/evaluate.py` — сравнение вариантов выдачи. Второму скрипту передайте
`DATABASE_URL` отдельной БД `matching_eval`: при запуске ее таблицы пересоздаются.
Эти скрипты создают `tools/offline_report.json` и `tools/evaluation_report.json`;
pytest их не обновляет.

## Сторонние компоненты

Bootstrap распространяется по лицензии MIT, шрифты — SIL OFL.
Файлы лицензий шрифтов — в `static/fonts/`.
