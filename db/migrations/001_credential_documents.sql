-- Добавляет вложения без удаления существующих записей. Можно запускать повторно.
ALTER TABLE credentials
    ADD COLUMN IF NOT EXISTS file_name varchar(150),
    ADD COLUMN IF NOT EXISTS file_key varchar(50),
    ADD COLUMN IF NOT EXISTS file_type varchar(50),
    ADD COLUMN IF NOT EXISTS file_size integer;
