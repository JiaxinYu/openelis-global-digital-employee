package org.springframework.security.authentication;
import java.util.Collection;
import java.util.List;
import org.springframework.security.core.*;
public class AnonymousAuthenticationToken implements Authentication {
    public boolean isAuthenticated() { return true; }
    public Collection<? extends GrantedAuthority> getAuthorities() { return List.of(); }
}
