-- Удаляет дублирующие поля после проверки старых данных. Можно запускать повторно.
-- db.migrate выполняет все миграции в одной транзакции: ошибка отменяет изменения.
LOCK TABLE applications, availability_slots, request_directions, directions, credentials
    IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_attribute
                WHERE attrelid = 'applications'::regclass
                  AND attname = 'specialist_id' AND NOT attisdropped) THEN
        IF EXISTS (SELECT 1 FROM applications a
                    LEFT JOIN availability_slots s ON s.id = a.slot_id
                    WHERE s.id IS NULL OR a.specialist_id IS DISTINCT FROM s.specialist_id) THEN
            RAISE EXCEPTION 'Миграция 006: специалист в заявке не совпадает с владельцем слота'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_attribute
                WHERE attrelid = 'request_directions'::regclass
                  AND attname = 'is_primary' AND NOT attisdropped) THEN
        IF EXISTS (SELECT 1 FROM request_directions rd
                    LEFT JOIN directions d ON d.id = rd.direction_id
                    WHERE d.id IS NULL
                       OR d.category NOT IN ('topic', 'area', 'technology', 'method', 'goal')
                       OR rd.is_primary IS DISTINCT FROM (d.category IN ('topic', 'area', 'technology'))) THEN
            RAISE EXCEPTION 'Миграция 006: признак основного направления не совпадает с категорией'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_attribute
                WHERE attrelid = 'credentials'::regclass
                  AND attname = 'is_current' AND NOT attisdropped) THEN
        IF EXISTS (SELECT 1 FROM credentials
                    WHERE is_current IS DISTINCT FROM (start_date IS NOT NULL AND end_date IS NULL)) THEN
            RAISE EXCEPTION 'Миграция 006: признак текущей работы не совпадает с датами периода'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    IF EXISTS (SELECT 1 FROM credentials WHERE NOT (
        (start_date IS NULL AND end_date IS NULL)
        OR (kind = 'experience' AND year IS NULL AND start_date IS NOT NULL
            AND (end_date IS NULL OR end_date >= start_date))
    )) THEN
        RAISE EXCEPTION 'Миграция 006: некорректный период работы в сведениях о квалификации'
            USING ERRCODE = 'check_violation';
    END IF;
END $$;

ALTER TABLE applications DROP COLUMN IF EXISTS specialist_id;
ALTER TABLE request_directions DROP COLUMN IF EXISTS is_primary;

ALTER TABLE credentials
    DROP CONSTRAINT IF EXISTS ck_credentials_work_period,
    DROP COLUMN IF EXISTS is_current;
ALTER TABLE credentials ADD CONSTRAINT ck_credentials_work_period CHECK (
    (start_date IS NULL AND end_date IS NULL)
    OR (kind = 'experience' AND year IS NULL AND start_date IS NOT NULL
        AND (end_date IS NULL OR end_date >= start_date))
);

-- Владелец заявки определяется через слот; удаление профиля сохраняет каскад.
DO $$
DECLARE
    slot_constraint name;
BEGIN
    FOR slot_constraint IN
        SELECT c.conname
          FROM pg_constraint c
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attname = 'slot_id'
         WHERE c.conrelid = 'applications'::regclass
           AND c.confrelid = 'availability_slots'::regclass
           AND c.contype = 'f'
           AND c.conkey = ARRAY[a.attnum]
    LOOP
        EXECUTE format('ALTER TABLE applications DROP CONSTRAINT %I', slot_constraint);
    END LOOP;
END $$;

ALTER TABLE applications ADD CONSTRAINT applications_slot_id_fkey
    FOREIGN KEY (slot_id) REFERENCES availability_slots (id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS ix_applications_slot ON applications (slot_id);
