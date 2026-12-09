# included at the top of every /api location that is proxied to OE or the DE bridge
auth_request /_acl_auth;
auth_request_set $acl_reason $upstream_http_x_acl_reason;
auth_request_set $acl_until $upstream_http_x_acl_until;     # guardrails: recovery time of a suspended account (empty otherwise)
auth_request_set $acl_detail $upstream_http_x_acl_detail;
error_page 401 = @acl_401;
error_page 403 = @acl_403;
