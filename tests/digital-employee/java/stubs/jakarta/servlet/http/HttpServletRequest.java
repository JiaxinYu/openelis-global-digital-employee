package jakarta.servlet.http;
import jakarta.servlet.ServletInputStream;
import java.io.IOException;
import java.util.Locale;
public interface HttpServletRequest {
    String getMethod();
    String getRequestURI();
    String getContextPath();
    String getQueryString();
    String getContentType();
    String getHeader(String name);
    String getRemoteAddr();
    Locale getLocale();
    ServletInputStream getInputStream() throws IOException;
}
