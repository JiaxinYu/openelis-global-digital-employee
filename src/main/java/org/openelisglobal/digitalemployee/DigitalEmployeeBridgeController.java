package org.openelisglobal.digitalemployee;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.openelisglobal.common.rest.BaseRestController;
import org.openelisglobal.digitalemployee.DigitalEmployeeContextSigner.SignedContextHeaders;
import org.openelisglobal.login.dao.UserModuleService;
import org.openelisglobal.role.service.RoleService;
import org.openelisglobal.role.valueholder.Role;
import org.openelisglobal.systemuser.service.SystemUserService;
import org.openelisglobal.systemuser.valueholder.SystemUser;
import org.openelisglobal.test.service.TestSectionService;
import org.openelisglobal.test.valueholder.TestSection;
import org.openelisglobal.userrole.service.UserRoleService;
import org.openelisglobal.userrole.valueholder.LabUnitRoleMap;
import org.openelisglobal.userrole.valueholder.UserLabUnitRoles;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;

/**
 * Thin Auth/RBAC Bridge forwarding authenticated same-origin requests from
 * /rest/digital-employee/** to the standalone Python FastAPI Digital Employee
 * service (/internal/v1/**) with HMAC-SHA256 signed OpenELIS user context headers.
 *
 * Security invariants:
 * - Rejects unauthenticated or expired sessions with 401 JSON (UNAUTHORIZED).
 * - Always resolves user_id, login_name, roles, and lab_units server-side from
 *   OpenELIS session & database (never trusts client-supplied identity headers).
 * - Gracefully returns 503 JSON when the Digital Employee service is offline so
 *   OpenELIS clinical workflows remain 100% isolated and unaffected.
 */
@RestController
@RequestMapping("/rest/digital-employee")
public class DigitalEmployeeBridgeController extends BaseRestController {

    private static final Logger logger = LoggerFactory.getLogger(DigitalEmployeeBridgeController.class);
    private static final String BRIDGE_PREFIX = "/rest/digital-employee";
    private static final String AGENT_INTERNAL_PREFIX = "/internal/v1";

    private final DigitalEmployeeProperties properties;
    private final DigitalEmployeeContextSigner signer;
    private final UserModuleService userModuleService;
    private final SystemUserService systemUserService;
    private final UserRoleService userRoleService;
    private final RoleService roleService;
    private final TestSectionService testSectionService;
    private final ObjectMapper objectMapper;
    private final HttpClient httpClient;

    @Autowired
    public DigitalEmployeeBridgeController(
            DigitalEmployeeProperties properties,
            DigitalEmployeeContextSigner signer,
            UserModuleService userModuleService,
            SystemUserService systemUserService,
            UserRoleService userRoleService,
            RoleService roleService,
            TestSectionService testSectionService) {
        this.properties = properties;
        this.signer = signer;
        this.userModuleService = userModuleService;
        this.systemUserService = systemUserService;
        this.userRoleService = userRoleService;
        this.roleService = roleService;
        this.testSectionService = testSectionService;
        this.objectMapper = new ObjectMapper();
        this.httpClient = HttpClient.newBuilder()
                .connectTimeout(Duration.ofMillis(Math.max(1000, properties.getConnectTimeoutMs())))
                .followRedirects(HttpClient.Redirect.NEVER)
                .build();
    }

    @RequestMapping(
            value = "/**",
            method = { RequestMethod.GET, RequestMethod.POST, RequestMethod.PUT, RequestMethod.DELETE,
                    RequestMethod.PATCH })
    public void proxyToDigitalEmployee(HttpServletRequest request, HttpServletResponse response) throws IOException {
        String requestId = "req_" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);

        if (!properties.isEnabled()) {
            writeJsonError(
                    response,
                    HttpStatus.SERVICE_UNAVAILABLE.value(),
                    "AGENT_UNAVAILABLE",
                    "Digital Employee service is disabled.",
                    "數位員工服務目前未啟用。",
                    requestId);
            return;
        }

        // 1. Strict OpenELIS session & authentication check
        if (!isAuthenticatedSession(request)) {
            writeJsonError(
                    response,
                    HttpStatus.UNAUTHORIZED.value(),
                    "UNAUTHORIZED",
                    "Authentication is required to access Digital Employee endpoints.",
                    "需要登入 OpenELIS 才能使用數位員工服務。",
                    requestId);
            return;
        }

        String userId = getSysUserId(request);
        if (userId == null || userId.isBlank()) {
            writeJsonError(
                    response,
                    HttpStatus.UNAUTHORIZED.value(),
                    "UNAUTHORIZED",
                    "Authenticated OpenELIS user session could not be resolved.",
                    "無法識別目前登入的 OpenELIS 使用者工作階段。",
                    requestId);
            return;
        }

        SystemUser user = systemUserService.get(userId);
        if (user == null || (user.getIsActive() != null && !"Y".equalsIgnoreCase(user.getIsActive().trim()))) {
            writeJsonError(
                    response,
                    HttpStatus.UNAUTHORIZED.value(),
                    "UNAUTHORIZED",
                    "User account is inactive or not found.",
                    "使用者帳號不存在或已停用。",
                    requestId);
            return;
        }

        // 2. Resolve real OpenELIS roles, lab units, and locale server-side
        List<String> roles = resolveUserRoles(userId);
        List<String> labUnits = resolveUserLabUnits(userId);
        String locale = resolveLocale(request);

        SignedContextHeaders signed = signer.sign(
                user.getId(),
                user.getLoginName(),
                user.getFirstName(),
                user.getLastName(),
                roles,
                labUnits,
                locale,
                properties.getSharedSecret());

        // 3. Build target URL (/rest/digital-employee/<subpath> -> /internal/v1/<subpath>)
        String targetUri = buildTargetUri(request);
        boolean isSsePath = targetUri.contains("/notifications/stream");

        byte[] bodyBytes = new byte[0];
        String method = request.getMethod();
        if ("POST".equalsIgnoreCase(method) || "PUT".equalsIgnoreCase(method) || "PATCH".equalsIgnoreCase(method)) {
            bodyBytes = request.getInputStream().readAllBytes();
        }

        HttpRequest.Builder reqBuilder = HttpRequest.newBuilder()
                .uri(URI.create(targetUri))
                .header(DigitalEmployeeContextSigner.HEADER_CONTEXT, signed.contextBase64())
                .header(DigitalEmployeeContextSigner.HEADER_TIMESTAMP, signed.timestamp())
                .header(DigitalEmployeeContextSigner.HEADER_SIGNATURE, signed.signature())
                .header("X-Request-Id", requestId);

        if (!isSsePath) {
            reqBuilder.timeout(Duration.ofMillis(Math.max(5000, properties.getReadTimeoutMs())));
        }

        String contentType = request.getContentType();
        if (contentType != null && !contentType.isBlank()) {
            reqBuilder.header(HttpHeaders.CONTENT_TYPE, contentType);
        }
        String accept = request.getHeader(HttpHeaders.ACCEPT);
        if (accept != null && !accept.isBlank()) {
            reqBuilder.header(HttpHeaders.ACCEPT, accept);
        }
        String clientIp = request.getRemoteAddr();
        if (clientIp != null && !clientIp.isBlank()) {
            reqBuilder.header("X-Forwarded-For", clientIp);
        }

        HttpRequest.BodyPublisher publisher = bodyBytes.length > 0
                ? HttpRequest.BodyPublishers.ofByteArray(bodyBytes)
                : HttpRequest.BodyPublishers.noBody();
        reqBuilder.method(method, publisher);

        // 4. Forward request with streaming support for SSE and binary CSV/PDF downloads
        try {
            HttpResponse<InputStream> upstream = httpClient.send(
                    reqBuilder.build(),
                    HttpResponse.BodyHandlers.ofInputStream());

            response.setStatus(upstream.statusCode());

            upstream.headers().firstValue(HttpHeaders.CONTENT_TYPE)
                    .ifPresent(response::setContentType);
            upstream.headers().firstValue(HttpHeaders.CONTENT_DISPOSITION)
                    .ifPresent(v -> response.setHeader(HttpHeaders.CONTENT_DISPOSITION, v));
            upstream.headers().firstValue("X-Request-Id")
                    .ifPresent(v -> response.setHeader("X-Request-Id", v));

            String upstreamCt = upstream.headers().firstValue(HttpHeaders.CONTENT_TYPE).orElse("");
            boolean streamingResponse = isSsePath
                    || upstreamCt.toLowerCase(Locale.ROOT).contains(MediaType.TEXT_EVENT_STREAM_VALUE);
            if (streamingResponse) {
                response.setHeader(HttpHeaders.CACHE_CONTROL, "no-cache");
                response.setHeader("X-Accel-Buffering", "no");
            }

            try (InputStream in = upstream.body(); OutputStream out = response.getOutputStream()) {
                byte[] buffer = new byte[4096];
                int read;
                while ((read = in.read(buffer)) != -1) {
                    out.write(buffer, 0, read);
                    if (streamingResponse) {
                        out.flush();
                    }
                }
                out.flush();
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            logger.warn("Digital Employee proxy interrupted for {}", targetUri);
            writeJsonError(
                    response,
                    HttpStatus.SERVICE_UNAVAILABLE.value(),
                    "AGENT_UNAVAILABLE",
                    "Digital Employee service request was interrupted.",
                    "數位員工服務連線中斷，請稍後再試。",
                    requestId);
        } catch (IOException e) {
            logger.warn("Digital Employee service unavailable at {}: {}", targetUri, e.getMessage());
            writeJsonError(
                    response,
                    HttpStatus.SERVICE_UNAVAILABLE.value(),
                    "AGENT_UNAVAILABLE",
                    "Digital Employee service is currently unavailable. OpenELIS core workflows remain unaffected.",
                    "數位員工服務目前無法連線，OpenELIS 主系統功能不受影響，請稍後重試。",
                    requestId);
        }
    }

    private boolean isAuthenticatedSession(HttpServletRequest request) {
        if (userModuleService.isSessionExpired(request)) {
            return false;
        }
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth == null || !auth.isAuthenticated() || auth instanceof AnonymousAuthenticationToken) {
            return false;
        }
        return true;
    }

    private List<String> resolveUserRoles(String userId) {
        Set<String> roles = new LinkedHashSet<>();
        List<String> roleIds = userRoleService.getRoleIdsForUser(userId);
        if (roleIds != null) {
            for (String roleId : roleIds) {
                Role role = roleService.getRoleById(roleId);
                if (role != null && role.getName() != null && !role.getName().isBlank()) {
                    roles.add(role.getName().trim());
                }
            }
        }

        // Also inspect SAML/OAuth granted authorities when DB roles are empty
        if (roles.isEmpty()) {
            Authentication auth = SecurityContextHolder.getContext().getAuthentication();
            if (auth != null) {
                Collection<? extends GrantedAuthority> authorities = auth.getAuthorities();
                if (authorities != null) {
                    for (GrantedAuthority ga : authorities) {
                        String val = ga.getAuthority();
                        if (val == null || val.isBlank()) {
                            continue;
                        }
                        String[] parts = val.split("-");
                        if (parts.length >= 2) {
                            roles.add(parts[1].trim());
                        } else if (val.startsWith("ROLE_")) {
                            roles.add(val.substring(5).trim());
                        }
                    }
                }
            }
        }
        return new ArrayList<>(roles);
    }

    private List<String> resolveUserLabUnits(String userId) {
        Set<String> labUnits = new LinkedHashSet<>();
        try {
            UserLabUnitRoles ulr = userRoleService.getUserLabUnitRoles(userId);
            if (ulr != null && ulr.getLabUnitRoleMap() != null) {
                for (LabUnitRoleMap map : ulr.getLabUnitRoleMap()) {
                    if (map.getLabUnit() == null || map.getLabUnit().isBlank()) {
                        continue;
                    }
                    if ("AllLabUnits".equalsIgnoreCase(map.getLabUnit())) {
                        labUnits.add("AllLabUnits");
                    } else {
                        TestSection ts = testSectionService.get(map.getLabUnit());
                        labUnits.add(ts != null ? ts.getLocalizedName() : map.getLabUnit());
                    }
                }
            }
        } catch (Exception e) {
            logger.debug("Could not resolve lab units for user {}: {}", userId, e.getMessage());
        }
        return new ArrayList<>(labUnits);
    }

    private String resolveLocale(HttpServletRequest request) {
        String headerLocale = request.getHeader("X-OE-Locale");
        if (headerLocale != null && !headerLocale.isBlank()) {
            return headerLocale.trim().toLowerCase(Locale.ROOT).startsWith("zh") ? "zh-TW" : "en";
        }
        Locale reqLocale = request.getLocale();
        if (reqLocale != null && "zh".equalsIgnoreCase(reqLocale.getLanguage())) {
            return "zh-TW";
        }
        return "en";
    }

    private String buildTargetUri(HttpServletRequest request) {
        String uri = request.getRequestURI();
        String ctxPath = request.getContextPath();
        if (ctxPath != null && !ctxPath.isEmpty() && uri.startsWith(ctxPath)) {
            uri = uri.substring(ctxPath.length());
        }
        int idx = uri.indexOf(BRIDGE_PREFIX);
        String subPath = (idx >= 0) ? uri.substring(idx + BRIDGE_PREFIX.length()) : "";
        if (subPath.isEmpty()) {
            subPath = "/health";
        }
        String query = request.getQueryString();
        String base = properties.getBaseUrl() + AGENT_INTERNAL_PREFIX + subPath;
        return (query != null && !query.isBlank()) ? base + "?" + query : base;
    }

    private void writeJsonError(
            HttpServletResponse response,
            int status,
            String code,
            String message,
            String localizedMessage,
            String requestId) throws IOException {
        if (response.isCommitted()) {
            return;
        }
        response.setStatus(status);
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());

        Map<String, Object> errorObj = new LinkedHashMap<>();
        errorObj.put("code", code);
        errorObj.put("message", message);
        errorObj.put("localized_message", localizedMessage);
        errorObj.put("request_id", requestId);

        Map<String, Object> envelope = new LinkedHashMap<>();
        envelope.put("error", errorObj);

        response.getWriter().write(objectMapper.writeValueAsString(envelope));
        response.getWriter().flush();
    }
}
