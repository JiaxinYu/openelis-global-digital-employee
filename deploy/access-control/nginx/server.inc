# ACL gateway: included once inside the 443 server{} (before "location / {").  Managed by deploy/access-control/scripts/patch_nginx.py
resolver 127.0.0.11 valid=10s ipv6=off;

# auth_request target (internal only): the sidecar decides, nginx proxies to OE only on 2xx
location = /_acl_auth {
    internal;
    set $acl_up http://access-gateway:8080;
    proxy_pass $acl_up/_acl/auth;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_pass_request_body off;
    proxy_set_header Content-Length "";
    proxy_set_header X-Original-URI $request_uri;
    proxy_set_header X-Original-Method $request_method;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $http_x_forwarded_for;
    # [login-audit:begin cf-auth]
    proxy_set_header CF-Connecting-IP $http_cf_connecting_ip;
    # [login-audit:end cf-auth]
    proxy_connect_timeout 3s;
    proxy_read_timeout 10s;
}

location @acl_403 {
    default_type application/json;
    add_header X-ACL-Reason $acl_reason always;
    return 403 '{"error":"forbidden","reason":"$acl_reason","message":"Access denied by the access gateway.","suspended_until":"$acl_until","detail":"$acl_detail","detail_zh":"\u5e33\u865f\u56e0\u6feb\u7528\u63d0\u793a\u8a5e\u505c\u6b0a\u4e2d\uff0c\u9810\u8a08\u6062\u5fa9\u6642\u9593\uff1a$acl_until"}';
}
location @acl_401 {
    default_type application/json;
    add_header X-ACL-Reason $acl_reason always;
    # [login-audit:begin 401-superseded]
    if ($acl_reason = session_superseded) {
        return 401 '{"error":"unauthorized","reason":"session_superseded","message":"\u60a8\u7684\u5e33\u865f\u5df2\u5728\u5176\u4ed6\u5730\u65b9\u767b\u5165 / Your account was signed in elsewhere","message_zh":"\u60a8\u7684\u5e33\u865f\u5df2\u5728\u5176\u4ed6\u5730\u65b9\u767b\u5165","message_en":"Your account was signed in elsewhere"}';
    }
    # [login-audit:end 401-superseded]
    return 401 '{"error":"unauthorized","reason":"$acl_reason","message":"Session expired. Please sign in again."}';
}

# (c) FHIR: every path containing /fhir is closed at the edge (embedded HAPI servlet, /rest/fhir/*, anything else)
location ~* /fhir {
    default_type application/json;
    add_header X-ACL-Reason fhir_blocked always;
    return 403 '{"error":"forbidden","reason":"fhir_blocked","message":"FHIR endpoints are not exposed."}';
}

# Guard proxy: requests whose decision needs the JSON body / must filter the JSON response (patient search, results, validation, reports ...)
location ~ ^/api/OpenELIS-Global/(rest/(patient-search-results|patient-search|LogbookResults|AccessionValidation|AccessionValidationRange|ResultValidation|results-entry|SampleEdit|GenericSampleOrder|sample-acceptance-checklist|ReportPrint)(/.*)?|ReportPrint|ValidateLogin)$ {
    set $acl_up http://access-gateway:8080;
    proxy_pass $acl_up;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    # [login-audit:begin cf-guard]
    proxy_set_header CF-Connecting-IP $http_cf_connecting_ip;
    # [login-audit:end cf-guard]
    proxy_set_header X-Forwarded-Host $oe_forwarded_host;
    proxy_read_timeout 300s;
}
