package com.fasterxml.jackson.databind;

import com.fasterxml.jackson.core.JsonProcessingException;
import java.nio.charset.StandardCharsets;
import java.util.Collection;
import java.util.Iterator;
import java.util.Map;

/** Minimal RFC 8259 JSON serializer for standalone Java Bridge QA compilation. */
public class ObjectMapper {
    public byte[] writeValueAsBytes(Object value) throws JsonProcessingException {
        return writeValueAsString(value).getBytes(StandardCharsets.UTF_8);
    }

    public String writeValueAsString(Object value) throws JsonProcessingException {
        StringBuilder sb = new StringBuilder();
        writeJson(value, sb);
        return sb.toString();
    }

    private void writeJson(Object v, StringBuilder sb) {
        if (v == null) {
            sb.append("null");
        } else if (v instanceof String s) {
            sb.append('"');
            for (int i = 0; i < s.length(); i++) {
                char c = s.charAt(i);
                switch (c) {
                    case '"' -> sb.append("\\\"");
                    case '\\' -> sb.append("\\\\");
                    case '\n' -> sb.append("\\n");
                    case '\r' -> sb.append("\\r");
                    case '\t' -> sb.append("\\t");
                    default -> sb.append(c);
                }
            }
            sb.append('"');
        } else if (v instanceof Number || v instanceof Boolean) {
            sb.append(v);
        } else if (v instanceof Map<?, ?> map) {
            sb.append('{');
            Iterator<? extends Map.Entry<?, ?>> it = map.entrySet().iterator();
            while (it.hasNext()) {
                Map.Entry<?, ?> e = it.next();
                writeJson(String.valueOf(e.getKey()), sb);
                sb.append(':');
                writeJson(e.getValue(), sb);
                if (it.hasNext()) sb.append(',');
            }
            sb.append('}');
        } else if (v instanceof Collection<?> col) {
            sb.append('[');
            Iterator<?> it = col.iterator();
            while (it.hasNext()) {
                writeJson(it.next(), sb);
                if (it.hasNext()) sb.append(',');
            }
            sb.append(']');
        } else {
            writeJson(String.valueOf(v), sb);
        }
    }
}
