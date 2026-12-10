# T33-SAST-07 security response headers.  nginx add_header is NOT inherited into a location that has its own add_header, so this file is
# included at server level and again inside every location that sets add_header (@acl_401, @acl_403, the /fhir block).  All use 'always'
# (also on 4xx/5xx).  proxy_hide_header drops the upstream's copy so a header is never sent twice.
# HSTS: 180 days, no includeSubDomains / preload (self-signed trial site; do not pin what a trial host cannot undo).
# CSP: only frame-ancestors (clickjacking, same as X-Frame-Options); a full script/style CSP is NOT set - OE's React bundle needs inline styles/eval.
proxy_hide_header Strict-Transport-Security;
proxy_hide_header X-Content-Type-Options;
proxy_hide_header X-Frame-Options;
proxy_hide_header Referrer-Policy;
proxy_hide_header Permissions-Policy;
proxy_hide_header Content-Security-Policy;
add_header Strict-Transport-Security "max-age=15552000" always;
add_header X-Content-Type-Options "nosniff" always;
add_header X-Frame-Options "SAMEORIGIN" always;
add_header Referrer-Policy "strict-origin-when-cross-origin" always;
add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;
add_header Content-Security-Policy "frame-ancestors 'self'" always;
