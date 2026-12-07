-- One connection; no --force. On error/disconnect InnoDB rolls back and
-- releases the named lock. No persistent procedure/schema/index is created.
USE `todo-task`;
CREATE TEMPORARY TABLE seed_guard (ok TINYINT NOT NULL CHECK (ok = 1));
INSERT INTO seed_guard VALUES (COALESCE(GET_LOCK('step03-loadtest-seed', 0), 0));
START TRANSACTION;
SET @matches = (SELECT COUNT(*) FROM `todo-auth`.auths WHERE email='loadtest@example.com');
INSERT INTO seed_guard VALUES (@matches = 1);
SET @uid = (SELECT user_id FROM `todo-auth`.auths WHERE email='loadtest@example.com');
INSERT INTO seed_guard VALUES ((SELECT COUNT(*) FROM `todo-user`.users WHERE id=@uid) = 1);
SET @before = (SELECT COUNT(*) FROM tasks WHERE user_id=@uid);
-- Partial datasets require an explicit repair decision, not silent appends.
INSERT INTO seed_guard VALUES (@before = 0 OR @before >= 50000);
INSERT INTO tasks (user_id, title, description, status, priority, created_at)
WITH digits(n) AS (
  SELECT 0 UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL SELECT 4
  UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7 UNION ALL SELECT 8 UNION ALL SELECT 9
), numbers(n) AS (
  SELECT a.n + 10*b.n + 100*c.n + 1000*d.n + 10000*e.n + 1
  FROM digits a CROSS JOIN digits b CROSS JOIN digits c CROSS JOIN digits d CROSS JOIN digits e
)
SELECT @uid, CONCAT('loadtest-', n), 'step03 synthetic seed',
       IF(MOD(n,10)=0, 'done', 'doing'), 'medium',
       TIMESTAMP('2026-01-01 00:00:00') + INTERVAL n MINUTE
FROM numbers WHERE n <= 50000 AND @before = 0;
SET @after = (SELECT COUNT(*) FROM tasks WHERE user_id=@uid);
SET @doing = (SELECT COUNT(*) FROM tasks WHERE user_id=@uid AND status='doing');
INSERT INTO seed_guard VALUES (@after >= 50000 AND @doing >= 45000);
COMMIT;
SELECT 'SEED_VERIFIED', @before AS before_count, @after AS after_count, @doing AS doing_count;
SELECT RELEASE_LOCK('step03-loadtest-seed');
