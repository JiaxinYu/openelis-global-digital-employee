package org.openelisglobal.common.rest;
import jakarta.servlet.http.HttpServletRequest;
public class BaseRestController {
    public static String TEST_SYS_USER_ID = null;
    protected String getSysUserId(HttpServletRequest request) {
        return TEST_SYS_USER_ID;
    }
}
