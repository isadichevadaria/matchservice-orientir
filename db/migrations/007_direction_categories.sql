-- Тип специалиста хранится один раз для каждой категории. Идентификаторы направлений сохраняются.
-- db.migrate выполняет изменения в одной транзакции. Можно запускать повторно.
CREATE TABLE IF NOT EXISTS direction_categories (
    category         varchar(30) PRIMARY KEY
                     CHECK (category IN ('topic', 'method', 'area', 'technology', 'goal')),
    specialist_type  varchar(20) NOT NULL CHECK (specialist_type IN ('psychologist', 'mentor'))
);

LOCK TABLE directions, direction_categories IN ACCESS EXCLUSIVE MODE;

INSERT INTO direction_categories (category, specialist_type) VALUES
    ('topic', 'psychologist'),
    ('method', 'psychologist'),
    ('area', 'mentor'),
    ('technology', 'mentor'),
    ('goal', 'mentor')
ON CONFLICT (category) DO NOTHING;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM direction_categories dc
        JOIN (VALUES ('topic', 'psychologist'), ('method', 'psychologist'),
                     ('area', 'mentor'), ('technology', 'mentor'), ('goal', 'mentor'))
             AS expected(category, specialist_type) ON expected.category = dc.category
        WHERE dc.specialist_type IS DISTINCT FROM expected.specialist_type
    ) THEN
        RAISE EXCEPTION 'Миграция 007: категория связана с неподходящим типом специалиста'
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (SELECT 1 FROM directions d
                LEFT JOIN direction_categories dc ON dc.category = d.category
                WHERE dc.category IS NULL) THEN
        RAISE EXCEPTION 'Миграция 007: у направления неизвестная категория'
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (SELECT 1 FROM pg_attribute
                WHERE attrelid = 'directions'::regclass
                  AND attname = 'specialist_type' AND NOT attisdropped) THEN
        IF EXISTS (SELECT 1 FROM directions d
                    JOIN direction_categories dc ON dc.category = d.category
                    WHERE d.specialist_type IS DISTINCT FROM dc.specialist_type) THEN
            RAISE EXCEPTION 'Миграция 007: тип специалиста у направления не соответствует категории'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
END $$;

ALTER TABLE directions
    DROP COLUMN IF EXISTS specialist_type,
    DROP CONSTRAINT IF EXISTS directions_category_check,
    DROP CONSTRAINT IF EXISTS directions_category_fkey;
ALTER TABLE directions ADD CONSTRAINT directions_category_fkey
    FOREIGN KEY (category) REFERENCES direction_categories (category);
