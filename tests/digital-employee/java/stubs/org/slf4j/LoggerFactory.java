package org.slf4j;
public class LoggerFactory {
    public static Logger getLogger(Class<?> cls) {
        return new Logger() {
            public void debug(String m, Object... a) {}
            public void info(String m, Object... a) {}
            public void warn(String m, Object... a) {}
            public void error(String m, Object... a) {}
        };
    }
}
