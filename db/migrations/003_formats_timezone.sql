-- Формат встречи, адрес очной консультации, московское время и защита от гонок.
-- Можно запускать повторно; существующие данные сохраняются.
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- Время без пояса прежних версий записывалось сервером в UTC (контейнер Docker).
DO $$
DECLARE c record;
BEGIN
    FOR c IN SELECT table_name, column_name FROM information_schema.columns
              WHERE table_schema = current_schema()
                AND data_type = 'timestamp without time zone'
                AND table_name IN ('users', 'specialist_profiles', 'verification_reviews', 'match_requests',
                                   'recommendations', 'availability_slots', 'applications')
    LOOP
        EXECUTE format('ALTER TABLE %I ALTER COLUMN %I TYPE timestamptz USING %I AT TIME ZONE ''UTC''',
                       c.table_name, c.column_name, c.column_name);
    END LOOP;
END $$;

ALTER TABLE specialist_profiles
    ADD COLUMN IF NOT EXISTS city varchar(50) NOT NULL DEFAULT 'Москва' CHECK (city = 'Москва'),
    ADD COLUMN IF NOT EXISTS district varchar(100),
    ADD COLUMN IF NOT EXISTS metro varchar(100);

ALTER TABLE match_requests ADD COLUMN IF NOT EXISTS hint jsonb;

ALTER TABLE applications
    ADD COLUMN IF NOT EXISTS meeting_format varchar(10) NOT NULL DEFAULT 'online'
        CHECK (meeting_format IN ('online', 'offline')),
    ADD COLUMN IF NOT EXISTS meeting_address varchar(300);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_applications_link_online') THEN
        ALTER TABLE applications ADD CONSTRAINT ck_applications_link_online
            CHECK (meeting_format = 'online' OR meeting_link IS NULL);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_applications_address_offline') THEN
        ALTER TABLE applications ADD CONSTRAINT ck_applications_address_offline
            CHECK (meeting_format = 'offline' OR meeting_address IS NULL);
    END IF;
END $$;

-- Если по одному запросу уже есть несколько действующих заявок, остается самая ранняя.
WITH extra AS (
    SELECT id, slot_id FROM (
        SELECT id, slot_id, row_number() OVER (PARTITION BY request_id ORDER BY created_at, id) AS n
          FROM applications WHERE status IN ('new', 'accepted')) t
     WHERE n > 1
), closed AS (
    UPDATE applications a SET status = 'cancelled', payment_status = 'cancelled', meeting_link = NULL,
                              updated_at = now()
      FROM extra WHERE a.id = extra.id RETURNING a.slot_id
)
UPDATE availability_slots s SET is_booked = false FROM closed WHERE s.id = closed.slot_id;

CREATE UNIQUE INDEX IF NOT EXISTS ux_applications_active_request
    ON applications (request_id) WHERE status IN ('new', 'accepted');

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ex_slots_no_overlap') THEN
        ALTER TABLE availability_slots ADD CONSTRAINT ex_slots_no_overlap
            EXCLUDE USING gist (specialist_id WITH =, tstzrange(starts_at, ends_at) WITH &&);
    END IF;
EXCEPTION WHEN exclusion_violation THEN
    RAISE NOTICE 'Есть пересекающиеся слоты: удалите лишние и запустите миграцию повторно';
END $$;
