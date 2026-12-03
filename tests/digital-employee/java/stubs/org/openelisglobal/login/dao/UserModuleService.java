package org.openelisglobal.login.dao;
import jakarta.servlet.http.HttpServletRequest;
public interface UserModuleService {
    boolean isSessionExpired(HttpServletRequest request);
}
