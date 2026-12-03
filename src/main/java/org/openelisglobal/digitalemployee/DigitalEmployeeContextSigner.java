package org.openelisglobal.digitalemployee;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.InvalidKeyException;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.stereotype.Service;

/**
 * Builds and signs OpenELIS user context headers for internal Bridge-to-Agent calls.
 *
 * Canonical signing format shared with Python FastAPI verifier (app/core/auth.py):
 *   X-OE-Agent-Context:   Base64(UTF-8 JSON payload)
 *   X-OE-Agent-Timestamp: Epoch seconds
 *   X-OE-Agent-Signature: sha256=<HEX(HMAC_SHA256(sharedSecret, timestamp + "." + contextBase64))>
 */
@Service
public class DigitalEmployeeContextSigner {

    public static final String HEADER_CONTEXT = "X-OE-Agent-Context";
    public static final String HEADER_TIMESTAMP = "X-OE-Agent-Timestamp";
    public static final String HEADER_SIGNATURE = "X-OE-Agent-Signature";

    private static final String HMAC_ALGORITHM = "HmacSHA256";

    private final ObjectMapper objectMapper;

    public DigitalEmployeeContextSigner() {
        this.objectMapper = new ObjectMapper();
    }

    public SignedContextHeaders sign(
            String userId,
            String loginName,
            String firstName,
            String lastName,
            List<String> roles,
            List<String> labUnits,
            String locale,
            String sharedSecret) {
        return signAt(
                userId,
                loginName,
                firstName,
                lastName,
                roles,
                labUnits,
                locale,
                sharedSecret,
                Instant.now().getEpochSecond());
    }

    public SignedContextHeaders signAt(
            String userId,
            String loginName,
            String firstName,
            String lastName,
            List<String> roles,
            List<String> labUnits,
            String locale,
            String sharedSecret,
            long epochSeconds) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("user_id", userId);
        payload.put("login_name", loginName != null ? loginName : "");
        payload.put("first_name", firstName != null ? firstName : "");
        payload.put("last_name", lastName != null ? lastName : "");
        payload.put("roles", roles != null ? roles : List.of());
        payload.put("lab_units", labUnits != null ? labUnits : List.of());
        payload.put("locale", (locale != null && !locale.isBlank()) ? locale : "en");
        payload.put("nonce", UUID.randomUUID().toString());

        byte[] jsonBytes;
        try {
            jsonBytes = objectMapper.writeValueAsBytes(payload);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Failed to serialize Digital Employee context payload", e);
        }

        String contextBase64 = Base64.getEncoder().encodeToString(jsonBytes);
        String timestamp = String.valueOf(epochSeconds);
        String signingInput = timestamp + "." + contextBase64;
        String hexDigest = computeHmacSha256Hex(sharedSecret, signingInput);

        return new SignedContextHeaders(contextBase64, timestamp, "sha256=" + hexDigest);
    }

    public static String computeHmacSha256Hex(String secret, String message) {
        try {
            Mac mac = Mac.getInstance(HMAC_ALGORITHM);
            SecretKeySpec keySpec = new SecretKeySpec(
                    (secret != null ? secret : "").getBytes(StandardCharsets.UTF_8),
                    HMAC_ALGORITHM);
            mac.init(keySpec);
            byte[] rawHmac = mac.doFinal(message.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(rawHmac.length * 2);
            for (byte b : rawHmac) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (NoSuchAlgorithmException | InvalidKeyException e) {
            throw new IllegalStateException("Failed to compute HMAC-SHA256 bridge signature", e);
        }
    }

    public record SignedContextHeaders(String contextBase64, String timestamp, String signature) {
    }
}
