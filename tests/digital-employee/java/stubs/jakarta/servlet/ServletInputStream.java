package jakarta.servlet;
import java.io.*;
public class ServletInputStream extends InputStream {
    private final ByteArrayInputStream in;
    public ServletInputStream(byte[] data) { this.in = new ByteArrayInputStream(data != null ? data : new byte[0]); }
    public int read() { return in.read(); }
}
