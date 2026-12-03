package org.openelisglobal.digitalemployee;

import com.sun.net.httpserver.HttpServer;
import jakarta.servlet.ServletInputStream;
import jakarta.servlet.ServletOutputStream;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.*;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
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
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;

/**
 * Independent QA Verifier for the OpenELIS Spring Boot Digital Employee Bridge.
 * Tests the ACTUAL production DigitalEmployeeContextSigner, DigitalEmployeeProperties,
 * and DigitalEmployeeBridgeController classes against a real embedded HTTP server.
 */
public class DigitalEmployeeBridgeVerifier {

    private static int passed = 0;
    private static int failed = 0;

    private static void assertTrue(boolean cond, String msg) {
        if (!cond) {
            failed++;
            throw new AssertionError("FAIL: " + msg);
        }
    }

    private static void assertEquals(Object expected, Object actual, String msg) {
        if (!Objects.equals(expected, actual)) {
            failed++;
            throw new AssertionError("FAIL: " + msg + " (expected=" + expected + ", actual=" + actual + ")");
        }
    }

    private static void runTest(String name, Runnable fn) {
        try {
            fn.run();
            passed++;
            System.out.println("  [PASS] " + name);
        } catch (Throwable t) {
            failed++;
            System.out.println("  [FAIL] " + name + " -> " + t.getMessage());
            t.printStackTrace(System.out);
        }
    }

    static class MockReq implements HttpServletRequest {
        String method = "POST";
        String uri = "/rest/digital-employee/chat";
        String contextPath = "";
        String queryString = null;
        String contentType = "application/json";
        Map<String, String> headers = new HashMap<>();
        String remoteAddr = "127.0.0.1";
        Locale locale = Locale.ENGLISH;
        byte[] body = "{}".getBytes(StandardCharsets.UTF_8);

        public String getMethod() { return method; }
        public String getRequestURI() { return uri; }
        public String getContextPath() { return contextPath; }
        public String getQueryString() { return queryString; }
        public String getContentType() { return contentType; }
        public String getHeader(String name) { return headers.get(name); }
        public String getRemoteAddr() { return remoteAddr; }
        public Locale getLocale() { return locale; }
        public ServletInputStream getInputStream() { return new ServletInputStream(body); }
    }

    static class MockResp implements HttpServletResponse {
        int status = 200;
        String contentType;
        String encoding;
        Map<String, String> headers = new HashMap<>();
        ByteArrayOutputStream baos = new ByteArrayOutputStream();
        PrintWriter writer = new PrintWriter(new OutputStreamWriter(baos, StandardCharsets.UTF_8), true);

        public void setStatus(int sc) { this.status = sc; }
        public void setContentType(String type) { this.contentType = type; }
        public void setCharacterEncoding(String charset) { this.encoding = charset; }
        public void setHeader(String name, String value) { headers.put(name, value); }
        public boolean isCommitted() { return false; }
        public PrintWriter getWriter() { return writer; }
        public ServletOutputStream getOutputStream() { return new ServletOutputStream(baos); }
        public String bodyString() {
            writer.flush();
            return baos.toString(StandardCharsets.UTF_8);
        }
    }

    static Authentication makeAuth(boolean authenticated, String... authorities) {
        return new Authentication() {
            public boolean isAuthenticated() { return authenticated; }
            public Collection<? extends GrantedAuthority> getAuthorities() {
                List<GrantedAuthority> list = new ArrayList<>();
                for (String a : authorities) {
                    list.add(() -> a);
                }
                return list;
            }
        };
    }

    public static void main(String[] args) throws Exception {
        final String SHARED_SECRET = "qa-test-bridge-shared-secret-2026";

        // Start a real local upstream HTTP server simulating Python FastAPI Agent
        AtomicInteger upstreamHits = new AtomicInteger(0);
        AtomicReference<String> lastPath = new AtomicReference<>("");
        AtomicReference<String> lastCtx = new AtomicReference<>("");
        AtomicReference<String> lastTs = new AtomicReference<>("");
        AtomicReference<String> lastSig = new AtomicReference<>("");
        AtomicReference<String> lastBody = new AtomicReference<>("");

        HttpServer upstream = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        int port = upstream.getAddress().getPort();
        upstream.createContext("/internal/v1/", exchange -> {
            upstreamHits.incrementAndGet();
            String q = exchange.getRequestURI().getRawQuery();
            lastPath.set(exchange.getRequestURI().getPath() + (q != null ? "?" + q : ""));
            lastCtx.set(exchange.getRequestHeaders().getFirst("X-OE-Agent-Context"));
            lastTs.set(exchange.getRequestHeaders().getFirst("X-OE-Agent-Timestamp"));
            lastSig.set(exchange.getRequestHeaders().getFirst("X-OE-Agent-Signature"));
            lastBody.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));

            byte[] respBytes = "{\"status\":\"ok\",\"proxied\":true}".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.getResponseHeaders().set("X-Request-Id", "req_upstream_123");
            exchange.sendResponseHeaders(200, respBytes.length);
            try (OutputStream os = exchange.getResponseBody()) {
                os.write(respBytes);
            }
        });
        upstream.start();

        try {
            // 1. Test DigitalEmployeeProperties
            runTest("DigitalEmployeeProperties getters/setters & trailing slash trim", () -> {
                DigitalEmployeeProperties props = new DigitalEmployeeProperties();
                assertTrue(props.isEnabled(), "enabled default true");
                props.setBaseUrl("http://127.0.0.1:" + port + "///");
                assertEquals("http://127.0.0.1:" + port, props.getBaseUrl(), "trailing slashes stripped");
                props.setSharedSecret(SHARED_SECRET);
                assertEquals(SHARED_SECRET, props.getSharedSecret(), "shared secret stored");
                props.setConnectTimeoutMs(2000);
                props.setReadTimeoutMs(10000);
                assertEquals(2000, props.getConnectTimeoutMs(), "connectTimeoutMs");
                assertEquals(10000, props.getReadTimeoutMs(), "readTimeoutMs");
            });

            // 2. Test DigitalEmployeeContextSigner canonical HMAC-SHA256
            runTest("DigitalEmployeeContextSigner HMAC-SHA256 format & determinism", () -> {
                DigitalEmployeeContextSigner signer = new DigitalEmployeeContextSigner();
                SignedContextHeaders signed = signer.signAt(
                        "1001", "qa_admin", "QA", "Admin",
                        List.of("Global Administrator"), List.of("AllLabUnits"), "zh-TW",
                        SHARED_SECRET, 1765000000L);
                assertEquals("1765000000", signed.timestamp(), "timestamp matches");
                assertTrue(signed.signature().startsWith("sha256="), "signature starts with sha256=");
                String expectedHex = DigitalEmployeeContextSigner.computeHmacSha256Hex(
                        SHARED_SECRET, signed.timestamp() + "." + signed.contextBase64());
                assertEquals("sha256=" + expectedHex, signed.signature(), "HMAC recomputation exact match");
                String decodedJson = new String(Base64.getDecoder().decode(signed.contextBase64()), StandardCharsets.UTF_8);
                assertTrue(decodedJson.contains("\"user_id\":\"1001\""), "decoded JSON contains user_id");
                assertTrue(decodedJson.contains("Global Administrator"), "decoded JSON contains role");
                assertTrue(decodedJson.contains("\"locale\":\"zh-TW\""), "decoded JSON contains locale");
            });

            // Shared controller factory
            DigitalEmployeeProperties props = new DigitalEmployeeProperties();
            props.setBaseUrl("http://127.0.0.1:" + port);
            props.setSharedSecret(SHARED_SECRET);
            props.setConnectTimeoutMs(1500);
            props.setReadTimeoutMs(5000);
            DigitalEmployeeContextSigner signer = new DigitalEmployeeContextSigner();

            final boolean[] sessionExpired = { false };
            Map<String, SystemUser> users = new HashMap<>();
            users.put("1001", new SystemUser("1001", "qa_admin", "QA", "Admin", "Y"));
            users.put("1004", new SystemUser("1004", "qa_revoked", "QA", "Revoked", "N"));
            users.put("1005", new SystemUser("1005", "qa_oauth", "QA", "OAuth", "Y"));

            UserModuleService ums = req -> sessionExpired[0];
            SystemUserService sus = users::get;
            UserRoleService urs = new UserRoleService() {
                public List<String> getRoleIdsForUser(String uid) {
                    if ("1001".equals(uid)) return List.of("1");
                    return List.of();
                }
                public UserLabUnitRoles getUserLabUnitRoles(String uid) {
                    if ("1001".equals(uid)) {
                        return new UserLabUnitRoles(List.of(new LabUnitRoleMap("AllLabUnits"), new LabUnitRoleMap("10")));
                    }
                    return null;
                }
            };
            RoleService rs = id -> "1".equals(id) ? new Role("1", "Global Administrator") : null;
            TestSectionService tss = id -> "10".equals(id) ? new TestSection("Hematology") : null;

            DigitalEmployeeBridgeController ctrl = new DigitalEmployeeBridgeController(
                    props, signer, ums, sus, urs, rs, tss);

            // 3. TC-AUTH-001: Unauthenticated (no session / expired / anonymous) -> 401 UNAUTHORIZED, 0 upstream calls
            runTest("TC-AUTH-001 unauthenticated / expired / anonymous requests return 401 and do NOT forward", () -> {
                try {
                    upstreamHits.set(0);
                    // Case A: SecurityContext empty
                    SecurityContextHolder.clearContext();
                    sessionExpired[0] = false;
                    BaseRestController.TEST_SYS_USER_ID = null;
                    MockResp r1 = new MockResp();
                    ctrl.proxyToDigitalEmployee(new MockReq(), r1);
                    assertEquals(401, r1.status, "empty auth -> 401");
                    assertTrue(r1.bodyString().contains("UNAUTHORIZED"), "error code UNAUTHORIZED");

                    // Case B: Session expired
                    SecurityContextHolder.getContext().setAuthentication(makeAuth(true));
                    sessionExpired[0] = true;
                    MockResp r2 = new MockResp();
                    ctrl.proxyToDigitalEmployee(new MockReq(), r2);
                    assertEquals(401, r2.status, "expired session -> 401");

                    // Case C: AnonymousAuthenticationToken
                    sessionExpired[0] = false;
                    SecurityContextHolder.getContext().setAuthentication(new AnonymousAuthenticationToken());
                    MockResp r3 = new MockResp();
                    ctrl.proxyToDigitalEmployee(new MockReq(), r3);
                    assertEquals(401, r3.status, "anonymous token -> 401");

                    // Case D: Inactive OpenELIS user account
                    SecurityContextHolder.getContext().setAuthentication(makeAuth(true));
                    BaseRestController.TEST_SYS_USER_ID = "1004";
                    MockResp r4 = new MockResp();
                    ctrl.proxyToDigitalEmployee(new MockReq(), r4);
                    assertEquals(401, r4.status, "inactive user -> 401");

                    assertEquals(0, upstreamHits.get(), "upstream MUST NOT receive any unauthenticated request");
                } catch (IOException e) {
                    throw new RuntimeException(e);
                }
            });

            // 4. Authenticated request proxies with valid HMAC, roles, lab units, query string, and locale
            runTest("Authenticated proxy signs HMAC-SHA256, extracts roles/labUnits/locale, rewrites path+query", () -> {
                try {
                    upstreamHits.set(0);
                    sessionExpired[0] = false;
                    SecurityContextHolder.getContext().setAuthentication(makeAuth(true));
                    BaseRestController.TEST_SYS_USER_ID = "1001";

                    MockReq req = new MockReq();
                    req.method = "POST";
                    req.uri = "/OpenELIS-Global/rest/digital-employee/chat";
                    req.contextPath = "/OpenELIS-Global";
                    req.queryString = "stream=false";
                    req.headers.put("X-OE-Locale", "zh-TW");
                    req.body = "{\"message\":\"Show weekly lab volume\"}".getBytes(StandardCharsets.UTF_8);

                    MockResp resp = new MockResp();
                    ctrl.proxyToDigitalEmployee(req, resp);

                    assertEquals(200, resp.status, "proxied response 200");
                    assertEquals(1, upstreamHits.get(), "upstream hit once");
                    assertEquals("/internal/v1/chat?stream=false", lastPath.get(), "path & query rewritten");
                    assertTrue(resp.bodyString().contains("\"proxied\":true"), "response body streamed");

                    // Verify signature and print canonical headers for cross-language Python verification
                    String recomputed = "sha256=" + DigitalEmployeeContextSigner.computeHmacSha256Hex(
                            SHARED_SECRET, lastTs.get() + "." + lastCtx.get());
                    assertEquals(recomputed, lastSig.get(), "forwarded HMAC valid");

                    String decoded = new String(Base64.getDecoder().decode(lastCtx.get()), StandardCharsets.UTF_8);
                    assertTrue(decoded.contains("Global Administrator"), "roles extracted");
                    assertTrue(decoded.contains("AllLabUnits"), "AllLabUnits extracted");
                    assertTrue(decoded.contains("Hematology"), "Hematology TestSection extracted");
                    assertTrue(decoded.contains("\"locale\":\"zh-TW\""), "zh-TW locale extracted");

                    // Emit JSON line for external Python verifier check
                    System.out.println("JAVA_SIGNED_HEADERS=" + lastCtx.get() + "|" + lastTs.get() + "|" + lastSig.get());
                } catch (IOException e) {
                    throw new RuntimeException(e);
                }
            });

            // 5. SAML/OAuth fallback role extraction when DB roles empty
            runTest("SAML/OAuth GrantedAuthority fallback role extraction", () -> {
                try {
                    upstreamHits.set(0);
                    SecurityContextHolder.getContext().setAuthentication(
                            makeAuth(true, "ROLE_Reports", "Hematology-Validation"));
                    BaseRestController.TEST_SYS_USER_ID = "1005";
                    MockReq req = new MockReq();
                    req.method = "GET";
                    req.uri = "/rest/digital-employee/context";
                    MockResp resp = new MockResp();
                    ctrl.proxyToDigitalEmployee(req, resp);
                    assertEquals(200, resp.status, "200 OK");
                    String decoded = new String(Base64.getDecoder().decode(lastCtx.get()), StandardCharsets.UTF_8);
                    assertTrue(decoded.contains("Reports"), "ROLE_Reports extracted");
                    assertTrue(decoded.contains("Validation"), "LabUnit-Validation extracted");
                } catch (IOException e) {
                    throw new RuntimeException(e);
                }
            });

            // 6. Disabled property -> 503 AGENT_UNAVAILABLE
            runTest("Disabled bridge returns 503 AGENT_UNAVAILABLE", () -> {
                try {
                    props.setEnabled(false);
                    MockResp resp = new MockResp();
                    ctrl.proxyToDigitalEmployee(new MockReq(), resp);
                    assertEquals(503, resp.status, "disabled -> 503");
                    assertTrue(resp.bodyString().contains("AGENT_UNAVAILABLE"), "AGENT_UNAVAILABLE code");
                } catch (IOException e) {
                    throw new RuntimeException(e);
                } finally {
                    props.setEnabled(true);
                }
            });

            // 7. TC-NFR-001: Graceful 503 when upstream Python Agent is offline
            runTest("TC-NFR-001 upstream agent offline returns graceful 503 JSON without crashing", () -> {
                try {
                    upstream.stop(0); // Shut down upstream server
                    SecurityContextHolder.getContext().setAuthentication(makeAuth(true));
                    BaseRestController.TEST_SYS_USER_ID = "1001";
                    MockReq req = new MockReq();
                    req.method = "GET";
                    req.uri = "/rest/digital-employee/health";
                    MockResp resp = new MockResp();
                    ctrl.proxyToDigitalEmployee(req, resp);
                    assertEquals(503, resp.status, "offline upstream -> 503");
                    String body = resp.bodyString();
                    assertTrue(body.contains("AGENT_UNAVAILABLE"), "AGENT_UNAVAILABLE error code");
                    assertTrue(body.contains("OpenELIS"), "friendly bilingual isolation message");
                } catch (IOException e) {
                    throw new RuntimeException(e);
                }
            });

        } finally {
            upstream.stop(0);
        }

        System.out.println("[QA-JAVA] SUMMARY: passed=" + passed + ", failed=" + failed);
        if (failed > 0) {
            System.exit(1);
        }
    }
}
