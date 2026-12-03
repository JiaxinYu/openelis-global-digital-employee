package org.springframework.http;
public enum HttpStatus {
    OK(200), UNAUTHORIZED(401), FORBIDDEN(403), SERVICE_UNAVAILABLE(503);
    private final int code;
    HttpStatus(int c) { this.code = c; }
    public int value() { return code; }
}
