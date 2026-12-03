package org.springframework.security.core.context;
import org.springframework.security.core.Authentication;
public class SecurityContext {
    private Authentication auth;
    public Authentication getAuthentication() { return auth; }
    public void setAuthentication(Authentication a) { this.auth = a; }
}
