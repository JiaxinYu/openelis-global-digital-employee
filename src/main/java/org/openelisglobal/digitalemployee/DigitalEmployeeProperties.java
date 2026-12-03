package org.openelisglobal.digitalemployee;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * Configuration properties for the OpenELIS Digital Employee Auth/RBAC Bridge.
 */
@Component
public class DigitalEmployeeProperties {

    @Value("${org.openelisglobal.digitalemployee.enabled:${DIGITAL_EMPLOYEE_ENABLED:true}}")
    private boolean enabled = true;

    @Value("${org.openelisglobal.digitalemployee.base-url:${DIGITAL_EMPLOYEE_URL:http://digital-employee-api:8000}}")
    private String baseUrl = "http://digital-employee-api:8000";

    @Value("${org.openelisglobal.digitalemployee.shared-secret:${DIGITAL_EMPLOYEE_BRIDGE_SECRET:${BRIDGE_SHARED_SECRET:dev-only-bridge-secret-change-in-production}}}")
    private String sharedSecret = "dev-only-bridge-secret-change-in-production";

    @Value("${org.openelisglobal.digitalemployee.connect-timeout-ms:5000}")
    private int connectTimeoutMs = 5000;

    @Value("${org.openelisglobal.digitalemployee.read-timeout-ms:60000}")
    private int readTimeoutMs = 60000;

    public boolean isEnabled() {
        return enabled;
    }

    public void setEnabled(boolean enabled) {
        this.enabled = enabled;
    }

    public String getBaseUrl() {
        return baseUrl != null ? baseUrl.replaceAll("/+$", "") : "";
    }

    public void setBaseUrl(String baseUrl) {
        this.baseUrl = baseUrl;
    }

    public String getSharedSecret() {
        return sharedSecret;
    }

    public void setSharedSecret(String sharedSecret) {
        this.sharedSecret = sharedSecret;
    }

    public int getConnectTimeoutMs() {
        return connectTimeoutMs;
    }

    public void setConnectTimeoutMs(int connectTimeoutMs) {
        this.connectTimeoutMs = connectTimeoutMs;
    }

    public int getReadTimeoutMs() {
        return readTimeoutMs;
    }

    public void setReadTimeoutMs(int readTimeoutMs) {
        this.readTimeoutMs = readTimeoutMs;
    }
}
