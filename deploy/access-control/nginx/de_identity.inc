# included inside the digital-employee (de-bridge) location, right after auth_request.inc.
# The gateway identity that de-bridge must trust comes ONLY from the auth_request answer (sidecar -> X-ACL-* response headers).
# auth_request_set + proxy_set_header OVERWRITE any X-ACL-* header the client sent; an empty value removes the header,
# so a client can never smuggle an identity (or a pre-signed X-OE-Agent-* context) through nginx.
auth_request_set $acl_uid   $upstream_http_x_acl_uid;
auth_request_set $acl_login $upstream_http_x_acl_user;
auth_request_set $acl_ts    $upstream_http_x_acl_ts;
auth_request_set $acl_nonce $upstream_http_x_acl_nonce;
auth_request_set $acl_sig   $upstream_http_x_acl_sig;
proxy_set_header X-ACL-Uid   $acl_uid;
proxy_set_header X-ACL-User  $acl_login;
proxy_set_header X-ACL-Ts    $acl_ts;
proxy_set_header X-ACL-Nonce $acl_nonce;
proxy_set_header X-ACL-Sig   $acl_sig;
proxy_set_header X-OE-Agent-Context   "";
proxy_set_header X-OE-Agent-Timestamp "";
proxy_set_header X-OE-Agent-Signature "";
