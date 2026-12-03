"""Generates minimal compile-time API stubs for Jakarta/Spring/SLF4J/OpenELIS interfaces
under tests/digital-employee/java/stubs/ so we can compile and execute the ACTUAL
production Java Bridge classes (DigitalEmployeeContextSigner, DigitalEmployeeProperties,
DigitalEmployeeBridgeController) without downloading the entire OpenELIS Maven dependency graph.
"""

from pathlib import Path

STUBS_DIR = Path(__file__).resolve().parent / "stubs"

FILES = {
    "org/slf4j/Logger.java": """package org.slf4j;
public interface Logger {
    void debug(String msg, Object... args);
    void info(String msg, Object... args);
    void warn(String msg, Object... args);
    void error(String msg, Object... args);
}
""",
    "org/slf4j/LoggerFactory.java": """package org.slf4j;
public class LoggerFactory {
    public static Logger getLogger(Class<?> cls) {
        return new Logger() {
            public void debug(String m, Object... a) {}
            public void info(String m, Object... a) {}
            public void warn(String m, Object... a) {}
            public void error(String m, Object... a) {}
        };
    }
}
""",
    "org/springframework/stereotype/Service.java": """package org.springframework.stereotype;
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME)
public @interface Service {}
""",
    "org/springframework/stereotype/Component.java": """package org.springframework.stereotype;
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME)
public @interface Component {}
""",
    "org/springframework/beans/factory/annotation/Autowired.java": """package org.springframework.beans.factory.annotation;
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME)
public @interface Autowired {}
""",
    "org/springframework/beans/factory/annotation/Value.java": """package org.springframework.beans.factory.annotation;
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME)
public @interface Value { String value(); }
""",
    "org/springframework/http/HttpHeaders.java": """package org.springframework.http;
public class HttpHeaders {
    public static final String CONTENT_TYPE = "Content-Type";
    public static final String ACCEPT = "Accept";
    public static final String CONTENT_DISPOSITION = "Content-Disposition";
    public static final String CACHE_CONTROL = "Cache-Control";
}
""",
    "org/springframework/http/HttpStatus.java": """package org.springframework.http;
public enum HttpStatus {
    OK(200), UNAUTHORIZED(401), FORBIDDEN(403), SERVICE_UNAVAILABLE(503);
    private final int code;
    HttpStatus(int c) { this.code = c; }
    public int value() { return code; }
}
""",
    "org/springframework/http/MediaType.java": """package org.springframework.http;
public class MediaType {
    public static final String APPLICATION_JSON_VALUE = "application/json";
    public static final String TEXT_EVENT_STREAM_VALUE = "text/event-stream";
}
""",
    "org/springframework/web/bind/annotation/RestController.java": """package org.springframework.web.bind.annotation;
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME)
public @interface RestController {}
""",
    "org/springframework/web/bind/annotation/RequestMethod.java": """package org.springframework.web.bind.annotation;
public enum RequestMethod { GET, POST, PUT, DELETE, PATCH }
""",
    "org/springframework/web/bind/annotation/RequestMapping.java": """package org.springframework.web.bind.annotation;
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME)
public @interface RequestMapping {
    String[] value() default {};
    RequestMethod[] method() default {};
}
""",
    "org/springframework/security/core/GrantedAuthority.java": """package org.springframework.security.core;
public interface GrantedAuthority { String getAuthority(); }
""",
    "org/springframework/security/core/Authentication.java": """package org.springframework.security.core;
import java.util.Collection;
public interface Authentication {
    boolean isAuthenticated();
    Collection<? extends GrantedAuthority> getAuthorities();
}
""",
    "org/springframework/security/authentication/AnonymousAuthenticationToken.java": """package org.springframework.security.authentication;
import java.util.Collection;
import java.util.List;
import org.springframework.security.core.*;
public class AnonymousAuthenticationToken implements Authentication {
    public boolean isAuthenticated() { return true; }
    public Collection<? extends GrantedAuthority> getAuthorities() { return List.of(); }
}
""",
    "org/springframework/security/core/context/SecurityContext.java": """package org.springframework.security.core.context;
import org.springframework.security.core.Authentication;
public class SecurityContext {
    private Authentication auth;
    public Authentication getAuthentication() { return auth; }
    public void setAuthentication(Authentication a) { this.auth = a; }
}
""",
    "org/springframework/security/core/context/SecurityContextHolder.java": """package org.springframework.security.core.context;
public class SecurityContextHolder {
    private static final SecurityContext CTX = new SecurityContext();
    public static SecurityContext getContext() { return CTX; }
    public static void clearContext() { CTX.setAuthentication(null); }
}
""",
    "jakarta/servlet/ServletInputStream.java": """package jakarta.servlet;
import java.io.*;
public class ServletInputStream extends InputStream {
    private final ByteArrayInputStream in;
    public ServletInputStream(byte[] data) { this.in = new ByteArrayInputStream(data != null ? data : new byte[0]); }
    public int read() { return in.read(); }
}
""",
    "jakarta/servlet/ServletOutputStream.java": """package jakarta.servlet;
import java.io.*;
public class ServletOutputStream extends OutputStream {
    private final ByteArrayOutputStream out;
    public ServletOutputStream(ByteArrayOutputStream out) { this.out = out; }
    public void write(int b) { out.write(b); }
}
""",
    "jakarta/servlet/http/HttpServletRequest.java": """package jakarta.servlet.http;
import jakarta.servlet.ServletInputStream;
import java.io.IOException;
import java.util.Locale;
public interface HttpServletRequest {
    String getMethod();
    String getRequestURI();
    String getContextPath();
    String getQueryString();
    String getContentType();
    String getHeader(String name);
    String getRemoteAddr();
    Locale getLocale();
    ServletInputStream getInputStream() throws IOException;
}
""",
    "jakarta/servlet/http/HttpServletResponse.java": """package jakarta.servlet.http;
import jakarta.servlet.ServletOutputStream;
import java.io.*;
public interface HttpServletResponse {
    void setStatus(int sc);
    void setContentType(String type);
    void setCharacterEncoding(String charset);
    void setHeader(String name, String value);
    boolean isCommitted();
    PrintWriter getWriter() throws IOException;
    ServletOutputStream getOutputStream() throws IOException;
}
""",
    "org/openelisglobal/common/rest/BaseRestController.java": """package org.openelisglobal.common.rest;
import jakarta.servlet.http.HttpServletRequest;
public class BaseRestController {
    public static String TEST_SYS_USER_ID = null;
    protected String getSysUserId(HttpServletRequest request) {
        return TEST_SYS_USER_ID;
    }
}
""",
    "org/openelisglobal/login/dao/UserModuleService.java": """package org.openelisglobal.login.dao;
import jakarta.servlet.http.HttpServletRequest;
public interface UserModuleService {
    boolean isSessionExpired(HttpServletRequest request);
}
""",
    "org/openelisglobal/role/valueholder/Role.java": """package org.openelisglobal.role.valueholder;
public class Role {
    private String id;
    private String name;
    public Role(String id, String name) { this.id = id; this.name = name; }
    public String getId() { return id; }
    public String getName() { return name; }
}
""",
    "org/openelisglobal/role/service/RoleService.java": """package org.openelisglobal.role.service;
import org.openelisglobal.role.valueholder.Role;
public interface RoleService {
    Role getRoleById(String id);
}
""",
    "org/openelisglobal/systemuser/valueholder/SystemUser.java": """package org.openelisglobal.systemuser.valueholder;
public class SystemUser {
    private String id, loginName, firstName, lastName, isActive;
    public SystemUser(String id, String loginName, String firstName, String lastName, String isActive) {
        this.id = id; this.loginName = loginName; this.firstName = firstName; this.lastName = lastName; this.isActive = isActive;
    }
    public String getId() { return id; }
    public String getLoginName() { return loginName; }
    public String getFirstName() { return firstName; }
    public String getLastName() { return lastName; }
    public String getIsActive() { return isActive; }
}
""",
    "org/openelisglobal/systemuser/service/SystemUserService.java": """package org.openelisglobal.systemuser.service;
import org.openelisglobal.systemuser.valueholder.SystemUser;
public interface SystemUserService {
    SystemUser get(String id);
}
""",
    "org/openelisglobal/test/valueholder/TestSection.java": """package org.openelisglobal.test.valueholder;
public class TestSection {
    private String localizedName;
    public TestSection(String name) { this.localizedName = name; }
    public String getLocalizedName() { return localizedName; }
}
""",
    "org/openelisglobal/test/service/TestSectionService.java": """package org.openelisglobal.test.service;
import org.openelisglobal.test.valueholder.TestSection;
public interface TestSectionService {
    TestSection get(String id);
}
""",
    "org/openelisglobal/userrole/valueholder/LabUnitRoleMap.java": """package org.openelisglobal.userrole.valueholder;
public class LabUnitRoleMap {
    private String labUnit;
    public LabUnitRoleMap(String labUnit) { this.labUnit = labUnit; }
    public String getLabUnit() { return labUnit; }
}
""",
    "org/openelisglobal/userrole/valueholder/UserLabUnitRoles.java": """package org.openelisglobal.userrole.valueholder;
import java.util.List;
public class UserLabUnitRoles {
    private List<LabUnitRoleMap> maps;
    public UserLabUnitRoles(List<LabUnitRoleMap> maps) { this.maps = maps; }
    public List<LabUnitRoleMap> getLabUnitRoleMap() { return maps; }
}
""",
    "org/openelisglobal/userrole/service/UserRoleService.java": """package org.openelisglobal.userrole.service;
import java.util.List;
import org.openelisglobal.userrole.valueholder.UserLabUnitRoles;
public interface UserRoleService {
    List<String> getRoleIdsForUser(String userId);
    UserLabUnitRoles getUserLabUnitRoles(String userId);
}
""",
}

for rel_path, content in FILES.items():
    p = STUBS_DIR / rel_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")

print(f"Generated {len(FILES)} Java stub files under {STUBS_DIR}")
