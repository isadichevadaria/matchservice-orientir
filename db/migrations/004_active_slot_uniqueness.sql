-- Для завершенных заявок сохраняется история записей на один слот.
-- Старый UNIQUE(slot_id) заменяется уникальностью только для действующих заявок.
DO $$
DECLARE
    legacy_constraint name;
BEGIN
    FOR legacy_constraint IN
        SELECT c.conname
          FROM pg_constraint c
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attname = 'slot_id'
         WHERE c.conrelid = 'applications'::regclass
           AND c.contype = 'u'
           AND c.conkey = ARRAY[a.attnum]
    LOOP
        EXECUTE format('ALTER TABLE applications DROP CONSTRAINT %I', legacy_constraint);
    END LOOP;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ux_applications_active_slot
    ON applications (slot_id) WHERE status IN ('new', 'accepted');
