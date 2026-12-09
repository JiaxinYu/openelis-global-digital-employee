# included at the top of every /api location that is proxied to OE or the DE bridge
auth_request /_acl_auth;
auth_request_set $acl_reason $upstream_http_x_acl_reason;
error_page 401 = @acl_401;
error_page 403 = @acl_403;
