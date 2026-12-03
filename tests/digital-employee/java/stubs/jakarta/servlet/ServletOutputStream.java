package jakarta.servlet;
import java.io.*;
public class ServletOutputStream extends OutputStream {
    private final ByteArrayOutputStream out;
    public ServletOutputStream(ByteArrayOutputStream out) { this.out = out; }
    public void write(int b) { out.write(b); }
}
