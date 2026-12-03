package com.fasterxml.jackson.core;

import java.io.IOException;

public class JsonProcessingException extends IOException {
    public JsonProcessingException(String msg) {
        super(msg);
    }
}
