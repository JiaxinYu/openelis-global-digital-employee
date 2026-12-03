package org.springframework.security.core;
import java.util.Collection;
public interface Authentication {
    boolean isAuthenticated();
    Collection<? extends GrantedAuthority> getAuthorities();
}
