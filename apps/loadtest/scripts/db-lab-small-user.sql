-- Step04 read-only check for one small non-loadtest account, if one exists.
-- The Job substitutes __SMALL_UID__ with digits and only runs this file when found.
SELECT '=== 7. small non-loadtest user and dataset ===' AS section;
SELECT __SMALL_UID__ AS small_user_uid;
SELECT status, COUNT(*) AS row_count
FROM `todo-task`.`tasks`
WHERE user_id = __SMALL_UID__
GROUP BY status
ORDER BY status;

SELECT '=== 7.1 shape1 status=doing limit20 offset0 small user: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __SMALL_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 0;

SELECT '=== 7.1 shape1 status=doing limit20 offset0 small user: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __SMALL_UID__ AND status = 'doing'
ORDER BY id DESC
LIMIT 20 OFFSET 0;

SELECT '=== 7.2 shape2 FE list no-status limit200 offset0 small user: EXPLAIN ===' AS section;
EXPLAIN
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __SMALL_UID__
ORDER BY id DESC
LIMIT 200 OFFSET 0;

SELECT '=== 7.2 shape2 FE list no-status limit200 offset0 small user: EXPLAIN ANALYZE ===' AS section;
EXPLAIN ANALYZE
SELECT * FROM `todo-task`.`tasks`
WHERE status <> 'deleted' AND user_id = __SMALL_UID__
ORDER BY id DESC
LIMIT 200 OFFSET 0;
