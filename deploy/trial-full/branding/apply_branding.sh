#!/usr/bin/env bash
# 品牌替換（AST.AI）：用 OE 原生的 site_branding（logo）與 site_information.bannerHeading（站名）設定，不經 proxy/nginx 注入。
#  - 站名：branding_astai.sql 把 bannerHeading 的 localization（id 2）改成 AST.AI（en/fr）
#  - header logo：/var/lib/openelis-global/branding/astai-header-logo.png（白底圓角徽章＋藍色 astai，適合深色 header）
#  - login 頁中央 logo：/var/lib/openelis-global/branding/astai-login-logo.png（去背藍色 astai，白底登入頁）
# 冪等；start.sh 會呼叫。logo 檔在容器內、不在 volume，所以每次啟動都重新 docker cp。
set -eu
# shellcheck source=../common.sh
. "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
cd "$TRIAL_DIR"
load_env
W="${COMPOSE_PROJECT}-oe.openelis.org-1"
$DOCKER exec -u 0 $W sh -c 'mkdir -p /var/lib/openelis-global/branding && chown tomcat_admin:tomcat /var/lib/openelis-global/branding'
$DOCKER cp branding/astai_logo_badge.png $W:/var/lib/openelis-global/branding/astai-header-logo.png
$DOCKER cp branding/astai_logo_blue_transparent.png $W:/var/lib/openelis-global/branding/astai-login-logo.png
$DOCKER exec -u 0 $W sh -c 'chown tomcat_admin:tomcat_admin /var/lib/openelis-global/branding/astai-*.png && chmod 640 /var/lib/openelis-global/branding/astai-*.png'
oe_psql -v ON_ERROR_STOP=1 -At -f branding/branding_astai.sql >/dev/null
oe_psql -v ON_ERROR_STOP=1 -Atc \
  "UPDATE clinlims.site_branding SET header_logo_path='/var/lib/openelis-global/branding/astai-header-logo.png', login_logo_path='/var/lib/openelis-global/branding/astai-login-logo.png', use_header_logo_for_login=false, last_updated=now()" >/dev/null
log "branding applied: banner AST.AI, header logo astai-header-logo.png (badge), login logo astai-login-logo.png (blue transparent)"
