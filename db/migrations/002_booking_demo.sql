ALTER TABLE applications ADD COLUMN IF NOT EXISTS meeting_link varchar(255);
ALTER TABLE applications ADD COLUMN IF NOT EXISTS payment_status varchar(50) NOT NULL DEFAULT 'not_due' CHECK (payment_status IN ('not_due','pending','paid_demo','cancelled'));
UPDATE applications SET payment_status='pending' WHERE status='accepted' AND payment_status='not_due';
UPDATE applications SET payment_status='cancelled', meeting_link=NULL WHERE status IN ('rejected','cancelled') AND payment_status='not_due';
