-- oe-full 品牌：header 站名 "Test LIMS" → "AST.AI"（site_information.bannerHeading 指向 localization id 2）
-- logo：OE 原生 site_branding（Admin → Site Branding 上傳），logo 檔放在 /var/lib/openelis-global/branding/（由 branding/apply_branding.sh 以 docker cp 放入並設定路徑）
BEGIN;
UPDATE clinlims.localization_value SET value = 'AST.AI' WHERE localization_id = 2 AND locale IN ('en', 'fr');
UPDATE clinlims.localization SET description = 'AST.AI' WHERE id = 2;
COMMIT;
SELECT localization_id, locale, value FROM clinlims.localization_value WHERE localization_id = 2;
