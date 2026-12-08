-- AST.AI trial: register the zh-TW locale in clinlims.supported_locale (idempotent).
-- Sections are cut by apply_zh_tw.sh:  @@PLAN@@ (read-only count)  /  @@APPLY@@ (writes).
-- @@PLAN@@
SELECT 'PLAN_SL:' || CASE WHEN EXISTS (SELECT 1 FROM clinlims.supported_locale
  WHERE upper(replace(locale_code, '_', '-')) = 'ZH-TW') THEN 0 ELSE 1 END;
-- @@APPLY@@
WITH ins AS (
  INSERT INTO clinlims.supported_locale (id, locale_code, display_name, is_active, is_fallback, sort_order, last_updated)
  SELECT (SELECT COALESCE(max(id), 0) + 1 FROM clinlims.supported_locale),
         'zh-TW', 'Taiwan（繁體中文）', true, false, 3, now()
  WHERE NOT EXISTS (SELECT 1 FROM clinlims.supported_locale WHERE upper(replace(locale_code, '_', '-')) = 'ZH-TW')
  RETURNING id)
SELECT 'SL:' || id FROM ins;
-- keep the sequence ahead of the explicit id (no output)
SELECT setval('clinlims.supported_locale_seq',
              GREATEST((SELECT COALESCE(max(id), 1) FROM clinlims.supported_locale),
                       (SELECT last_value FROM clinlims.supported_locale_seq))::bigint) IS NULL;
