-- Периоды работы. Старые записи с одним годом сохраняются без изменения:
-- по старому году нельзя определить начало и окончание работы.
ALTER TABLE credentials
    ADD COLUMN IF NOT EXISTS start_date date,
    ADD COLUMN IF NOT EXISTS end_date date,
    ADD COLUMN IF NOT EXISTS is_current boolean NOT NULL DEFAULT false;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_credentials_work_period' AND conrelid = 'credentials'::regclass
    ) THEN
        ALTER TABLE credentials ADD CONSTRAINT ck_credentials_work_period CHECK (
            (start_date IS NULL AND end_date IS NULL AND NOT is_current)
            OR (kind = 'experience' AND year IS NULL AND start_date IS NOT NULL
                AND ((is_current AND end_date IS NULL)
                     OR (NOT is_current AND end_date IS NOT NULL AND end_date >= start_date)))
        );
    END IF;
END $$;
