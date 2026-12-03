package jakarta.servlet.http;
import jakarta.servlet.ServletOutputStream;
import java.io.*;
public interface HttpServletResponse {
    void setStatus(int sc);
    void setContentType(String type);
    void setCharacterEncoding(String charset);
    void setHeader(String name, String value);
    boolean isCommitted();
    PrintWriter getWriter() throws IOException;
    ServletOutputStream getOutputStream() throws IOException;
}
