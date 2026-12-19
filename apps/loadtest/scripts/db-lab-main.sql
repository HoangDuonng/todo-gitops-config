-- Step04 read-only measurement for the loadtest user. No writes or DDL.
-- The Job resolves user_id once and substitutes __LOADTEST_UID__ with digits.
SELECT '=== 1. session context (read-only) ===' AS section;
SELECT VERSION() AS mysql_version, NOW(6) AS captured_at, @@session.time_zone AS session_tz,
       CURRENT_USER() AS sql_account;
SHOW VARIABLES LIKE 'max_connections';
SHOW GLOBAL STATUS LIKE 'Threads_connected';
SHOW GLOBAL STATUS LIKE 'Max_used_connections';
SHOW GLOBAL STATUS LIKE 'Connection_errors_max_connections';

SELECT '=== 2. loadtest user and dataset ===' AS section;
SELECT __LOADTEST_UID__ AS loadtest_uid;
SELECT status, COUNT(*) AS row_count
FROM `todo-task`.`tasks`
WHERE user_id = __LOADTEST_UID__
GROUP BY status
ORDER BY status;
SELECT COUNT(*) AS total_rows_for_user
FROM `todo-task`.`tasks`
WHERE user_id = __LOADTEST_UID__;

SELECT '=== 3. SHOW INDEX todo-task.tasks ===' AS section;
SHOW INDEX FROM `todo-task`.`tasks`;

SELECT '=== 4. COUNT shape (with_total=true): EXPLAIN ===' AS section;
EXPLAIN
SELECT COUNT(id) FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing';

SELECT '=== 4. COUNT shape (with_total=true): EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT COUNT(id) FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing';

SELECT '=== 5.1 shape1 status=doing limit20 offset0: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 0;

SELECT '=== 5.1 shape1 status=doing limit20 offset0: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 0;

SELECT '=== 5.2 shape1 status=doing limit20 offset1000: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 1000;

SELECT '=== 5.2 shape1 status=doing limit20 offset1000: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 1000;

SELECT '=== 5.3 shape1 status=doing limit20 offset10000: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 10000;

SELECT '=== 5.3 shape1 status=doing limit20 offset10000: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 10000;

SELECT '=== 5.4 shape1 status=doing limit20 offset40000: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 40000;

SELECT '=== 5.4 shape1 status=doing limit20 offset40000: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 40000;

SELECT '=== 5.5 shape1 status=doing limit20 offset100000: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 100000;

SELECT '=== 5.5 shape1 status=doing limit20 offset100000: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 100000;

SELECT '=== 6. shape2 FE list no-status limit200 offset0: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__
ORDER BY id DESC
LIMIT 200 OFFSET 0;

SELECT '=== 6. shape2 FE list no-status limit200 offset0: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __LOADTEST_UID__
ORDER BY id DESC
LIMIT 200 OFFSET 0;
