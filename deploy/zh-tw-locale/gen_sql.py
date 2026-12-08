#!/usr/bin/env python3
"""Generate sql/localization_zh.sql from data/backend_zh_TW_v1.json (English value -> Taiwan zh)."""
import json, sys
src, dst = sys.argv[1], sys.argv[2]
m = json.load(open(src, encoding="utf-8"))
q = lambda s: "'" + s.replace("'", "''") + "'"
rows = ",\n".join("  (%s, %s)" % (q(k), q(v)) for k, v in sorted(m.items()) if k != v)
out = f"""-- AST.AI trial: zh (Taiwan Traditional Chinese) display values for the backend localization table.
-- OpenELIS Localization.getLocalizedValue uses locale.getLanguage(), so zh-TW users read locale='zh' rows.
-- Idempotent: only localization_ids that have an 'en' value matching and no 'zh' row yet get a new row.
-- Sections are cut by apply_zh_tw.sh: (common) / @@PLAN@@ (read-only count) / @@APPLY@@ (writes).
CREATE TEMP TABLE _zh_map (en_value text PRIMARY KEY, zh_value text NOT NULL) ON COMMIT DROP;
INSERT INTO _zh_map (en_value, zh_value) VALUES
{rows};
-- @@PLAN@@
SELECT 'PLAN_LV:' || count(*)
  FROM clinlims.localization_value lv JOIN _zh_map m ON m.en_value = lv.value
 WHERE lv.locale = 'en'
   AND NOT EXISTS (SELECT 1 FROM clinlims.localization_value z WHERE z.localization_id = lv.localization_id AND z.locale = 'zh');
-- @@APPLY@@
-- calibrate the sequence so new ids never collide with existing rows
SELECT setval('clinlims.localization_value_seq',
              GREATEST((SELECT COALESCE(max(id), 1) FROM clinlims.localization_value),
                       (SELECT last_value FROM clinlims.localization_value_seq))::bigint) IS NULL;
WITH ins AS (
  INSERT INTO clinlims.localization_value (id, localization_id, locale, value, last_updated)
  SELECT nextval('clinlims.localization_value_seq'), lv.localization_id, 'zh', m.zh_value, now()
    FROM clinlims.localization_value lv JOIN _zh_map m ON m.en_value = lv.value
   WHERE lv.locale = 'en'
     AND NOT EXISTS (SELECT 1 FROM clinlims.localization_value z WHERE z.localization_id = lv.localization_id AND z.locale = 'zh')
  RETURNING id)
SELECT 'LV:' || id FROM ins;
"""
open(dst, "w", encoding="utf-8").write(out)
print("mappings:", len(m))
