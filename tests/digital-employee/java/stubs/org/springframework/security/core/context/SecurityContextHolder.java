package org.springframework.security.core.context;
public class SecurityContextHolder {
    private static final SecurityContext CTX = new SecurityContext();
    public static SecurityContext getContext() { return CTX; }
    public static void clearContext() { CTX.setAuthentication(null); }
}
