-- Физическая модель базы данных сервиса подбора психолога или ментора
-- СУБД: PostgreSQL 14+ ; соответствует логической модели (рисунок 7)
-- Моменты времени хранятся как timestamptz и отображаются по московскому времени.

CREATE EXTENSION IF NOT EXISTS btree_gist;   -- запрет пересечения слотов (ограничение EXCLUDE)

DROP TABLE IF EXISTS applications, availability_slots, recommendations,
    criterion_weights, request_directions, match_requests,
    specialist_directions, directions, verification_reviews, credentials,
    specialist_profiles, users CASCADE;

-- ---------- участники и проверка квалификации ----------
CREATE TABLE users (
    id             bigserial    PRIMARY KEY,
    email          varchar(255) NOT NULL UNIQUE,
    password_hash  varchar(255) NOT NULL,
    role           varchar(20)  NOT NULL
                   CHECK (role IN ('client', 'specialist', 'admin')),
    full_name      varchar(150) NOT NULL,
    consent_pd_at  timestamptz,                       -- согласие на обработку ПДн (152-ФЗ)
    created_at     timestamptz    NOT NULL DEFAULT now()
);

CREATE TABLE specialist_profiles (
    id                  bigserial     PRIMARY KEY,
    user_id             bigint        NOT NULL UNIQUE
                        REFERENCES users (id) ON DELETE CASCADE,
    specialist_type     varchar(20)   NOT NULL
                        CHECK (specialist_type IN ('psychologist', 'mentor')),
    about               text,
    experience_years    smallint      NOT NULL DEFAULT 0 CHECK (experience_years BETWEEN 0 AND 70),
    price               numeric(10,2) NOT NULL CHECK (price > 0),
    session_format      varchar(20)   NOT NULL
                        CHECK (session_format IN ('online', 'offline', 'both')),
    -- очный прием возможен только в Москве; район и метро показываются клиенту
    city                varchar(50)   NOT NULL DEFAULT 'Москва' CHECK (city = 'Москва'),
    district            varchar(100),
    metro               varchar(100),
    verification_status varchar(20)   NOT NULL DEFAULT 'draft'
                        CHECK (verification_status IN ('draft', 'pending', 'verified', 'rejected')),
    created_at          timestamptz     NOT NULL DEFAULT now()
);

CREATE TABLE credentials (
    id             bigserial    PRIMARY KEY,
    specialist_id  bigint       NOT NULL REFERENCES specialist_profiles (id) ON DELETE CASCADE,
    kind           varchar(20)  NOT NULL CHECK (kind IN ('education', 'training', 'experience')),
    title          varchar(255) NOT NULL,
    organization   varchar(255) NOT NULL,
    year           smallint     CHECK (year BETWEEN 1950 AND 2100),
    start_date     date,
    end_date       date,
    is_current     boolean      NOT NULL DEFAULT false,
    is_checked     boolean      NOT NULL DEFAULT false,
    file_name      varchar(150),
    file_key       varchar(50),
    file_type      varchar(50),
    file_size      integer,
    CONSTRAINT ck_credentials_work_period CHECK (
        (start_date IS NULL AND end_date IS NULL AND NOT is_current)
        OR (kind = 'experience' AND year IS NULL AND start_date IS NOT NULL
            AND ((is_current AND end_date IS NULL)
                 OR (NOT is_current AND end_date IS NOT NULL AND end_date >= start_date)))
    )
);

CREATE TABLE verification_reviews (
    id             bigserial   PRIMARY KEY,
    specialist_id  bigint      NOT NULL REFERENCES specialist_profiles (id) ON DELETE CASCADE,
    admin_id       bigint      NOT NULL REFERENCES users (id),
    decision       varchar(20) NOT NULL CHECK (decision IN ('verified', 'rejected')),
    comment        text,
    created_at     timestamptz   NOT NULL DEFAULT now()
);

-- ---------- справочник направлений ----------
CREATE TABLE directions (
    id               bigserial    PRIMARY KEY,
    specialist_type  varchar(20)  NOT NULL CHECK (specialist_type IN ('psychologist', 'mentor')),
    category         varchar(30)  NOT NULL
                     CHECK (category IN ('topic', 'method', 'area', 'technology', 'goal')),
    name             varchar(150) NOT NULL UNIQUE
);

CREATE TABLE specialist_directions (
    specialist_id  bigint NOT NULL REFERENCES specialist_profiles (id) ON DELETE CASCADE,
    direction_id   bigint NOT NULL REFERENCES directions (id) ON DELETE CASCADE,
    PRIMARY KEY (specialist_id, direction_id)
);

-- ---------- запрос и подбор ----------
CREATE TABLE match_requests (
    id               bigserial     PRIMARY KEY,
    user_id          bigint        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    specialist_type  varchar(20)   NOT NULL CHECK (specialist_type IN ('psychologist', 'mentor')),
    max_price        numeric(10,2) NOT NULL CHECK (max_price > 0),
    session_format   varchar(20)   NOT NULL CHECK (session_format IN ('online', 'offline', 'any')),
    min_experience   smallint      CHECK (min_experience >= 0),
    date_from        date          NOT NULL,
    date_to          date          NOT NULL,
    hint             jsonb,                                -- подсказка при пустой подборке (ФТ-8)
    created_at       timestamptz     NOT NULL DEFAULT now(),
    CHECK (date_to >= date_from)
);

CREATE TABLE request_directions (
    request_id    bigint  NOT NULL REFERENCES match_requests (id) ON DELETE CASCADE,
    direction_id  bigint  NOT NULL REFERENCES directions (id),
    is_primary    boolean NOT NULL,    -- true: основное направление (D_q), false: доп. предпочтение (M_q)
    PRIMARY KEY (request_id, direction_id)
);

CREATE TABLE criterion_weights (
    request_id  bigint       NOT NULL REFERENCES match_requests (id) ON DELETE CASCADE,
    criterion   varchar(30)  NOT NULL
                CHECK (criterion IN ('directions', 'extras', 'experience', 'price', 'availability')),
    rank        smallint     NOT NULL CHECK (rank BETWEEN 1 AND 5),
    weight      numeric(5,4) NOT NULL CHECK (weight BETWEEN 0 AND 1),   -- формула (8)
    PRIMARY KEY (request_id, criterion)
);

CREATE TABLE recommendations (
    id             bigserial    PRIMARY KEY,
    request_id     bigint       NOT NULL REFERENCES match_requests (id) ON DELETE CASCADE,
    specialist_id  bigint       NOT NULL REFERENCES specialist_profiles (id) ON DELETE CASCADE,
    position       smallint     NOT NULL CHECK (position >= 1),
    total_score    numeric(5,4) NOT NULL CHECK (total_score BETWEEN 0 AND 1),  -- R, формула (7)
    explanation    jsonb        NOT NULL,                                     -- вклады, формула (9)
    created_at     timestamptz    NOT NULL DEFAULT now(),
    UNIQUE (request_id, position),
    UNIQUE (request_id, specialist_id)
);

-- ---------- запись к специалисту ----------
CREATE TABLE availability_slots (
    id             bigserial   PRIMARY KEY,
    specialist_id  bigint      NOT NULL REFERENCES specialist_profiles (id) ON DELETE CASCADE,
    starts_at      timestamptz NOT NULL,
    ends_at        timestamptz NOT NULL,
    is_booked      boolean     NOT NULL DEFAULT false,
    CHECK (ends_at > starts_at),
    UNIQUE (specialist_id, starts_at),
    -- слоты одного специалиста не пересекаются даже при одновременных запросах
    CONSTRAINT ex_slots_no_overlap
        EXCLUDE USING gist (specialist_id WITH =, tstzrange(starts_at, ends_at) WITH &&)
);

CREATE TABLE applications (
    id              bigserial    PRIMARY KEY,
    request_id      bigint       NOT NULL REFERENCES match_requests (id) ON DELETE CASCADE,
    specialist_id   bigint       NOT NULL REFERENCES specialist_profiles (id) ON DELETE CASCADE,
    slot_id         bigint       NOT NULL REFERENCES availability_slots (id),
    status          varchar(20)  NOT NULL DEFAULT 'new'
                    CHECK (status IN ('new', 'accepted', 'rejected', 'cancelled')),
    message         text,
    meeting_format  varchar(10)  NOT NULL DEFAULT 'online'
                    CHECK (meeting_format IN ('online', 'offline')),
    meeting_link    varchar(255),                  -- только для онлайн-встречи
    meeting_address varchar(300),                  -- только для очной встречи, вводит специалист
    payment_status  varchar(50)  NOT NULL DEFAULT 'not_due'
                    CHECK (payment_status IN ('not_due', 'pending', 'paid_demo', 'cancelled')),
    created_at      timestamptz  NOT NULL DEFAULT now(),
    updated_at      timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT ck_applications_link_online CHECK (meeting_format = 'online' OR meeting_link IS NULL),
    CONSTRAINT ck_applications_address_offline CHECK (meeting_format = 'offline' OR meeting_address IS NULL)
);

-- Одна действующая заявка на слот (см. рисунок 7, требование надежности)
CREATE UNIQUE INDEX ux_applications_active_slot
    ON applications (slot_id) WHERE status IN ('new', 'accepted');

-- Одна действующая заявка по запросу на подбор, в том числе при параллельных запросах
CREATE UNIQUE INDEX ux_applications_active_request
    ON applications (request_id) WHERE status IN ('new', 'accepted');

-- Индексы для отсева профилей и выборок по внешним ключам
CREATE INDEX ix_profiles_type_status   ON specialist_profiles (specialist_type, verification_status);
CREATE INDEX ix_slots_free             ON availability_slots (specialist_id, starts_at) WHERE NOT is_booked;
CREATE INDEX ix_spec_dir_direction     ON specialist_directions (direction_id);
CREATE INDEX ix_credentials_specialist ON credentials (specialist_id);
CREATE INDEX ix_reviews_specialist     ON verification_reviews (specialist_id);
CREATE INDEX ix_requests_user          ON match_requests (user_id);
CREATE INDEX ix_recommendations_req    ON recommendations (request_id);
CREATE INDEX ix_applications_request   ON applications (request_id);
CREATE INDEX ix_applications_spec      ON applications (specialist_id, status);
