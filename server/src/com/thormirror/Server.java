package com.thormirror;

import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Looper;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * Thor Mirror - the part that runs on the device.
 *
 * Started by the PC with:
 *   CLASSPATH=/data/local/tmp/thor-mirror-server.jar app_process / com.thormirror.Server
 *
 * It runs with the rights of the adb shell, listens on the local socket
 * "thormirror" (reached from the PC with "adb forward"), and serves:
 *   "AUDIO pc"   -> the device's sound, the device stays silent
 *   "AUDIO both" -> the device's sound, the device keeps playing it
 *   "CONTROL"    -> touch and key events from the PC
 *   "POWER"      -> turns the device's screens off / on while mirroring
 *
 * It stops by itself when the PC closes every connection.
 * License: MIT. Written with the help of an AI assistant.
 */
public final class Server {

    public static final String SOCKET_NAME = "thormirror";
    public static final String VERSION = "0.10.2";

    private static final Object LOCK = new Object();
    private static int clients = 0;
    private static boolean hadClient = false;

    private Server() {
    }

    public static void main(String[] args) {
        try {
            Looper.prepareMainLooper();
        } catch (Throwable ignored) {
            // already prepared
        }
        // The audio classes need a Context. It must be made here, on the
        // main thread: Android's ActivityThread creates a Handler, which
        // needs the Looper prepared above.
        try {
            FakeContext.get();
        } catch (Throwable t) {
            System.out.println("INFO no context: " + describe(t));
        }
        final LocalServerSocket server;
        try {
            server = new LocalServerSocket(SOCKET_NAME);
        } catch (IOException e) {
            System.out.println("ERROR cannot listen: " + e.getMessage());
            System.exit(1);
            return;
        }
        // Screens left off by a run that was killed: on again.
        Power.restoreAfterCrash();
        Runtime.getRuntime().addShutdownHook(new Thread(new Runnable() {
            @Override
            public void run() {
                Power.restore();
            }
        }));
        System.out.println("READY " + VERSION);
        System.out.flush();
        startWatchdog();

        while (true) {
            final LocalSocket socket;
            try {
                socket = server.accept();
            } catch (IOException e) {
                System.out.println("ERROR accept: " + e.getMessage());
                System.exit(1);
                return;
            }
            synchronized (LOCK) {
                clients++;
                hadClient = true;
            }
            Thread thread = new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        handle(socket);
                    } catch (Throwable t) {
                        System.out.println("ERROR " + describe(t));
                    } finally {
                        try {
                            socket.close();
                        } catch (IOException ignored) {
                            // closing anyway
                        }
                        clientGone();
                    }
                }
            });
            thread.setDaemon(true);
            thread.start();
        }
    }

    /** Quits when nobody connected within 20 s. */
    private static void startWatchdog() {
        Thread watchdog = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    Thread.sleep(20000);
                } catch (InterruptedException ignored) {
                    return;
                }
                synchronized (LOCK) {
                    if (!hadClient) {
                        System.out.println("BYE no client");
                        System.exit(0);
                    }
                }
            }
        });
        watchdog.setDaemon(true);
        watchdog.start();
    }

    /** Quits when the last connection is closed. */
    private static void clientGone() {
        synchronized (LOCK) {
            clients--;
            if (clients <= 0) {
                Power.restore();
                System.out.println("BYE");
                System.out.flush();
                System.exit(0);
            }
        }
    }

    private static void handle(LocalSocket socket) throws IOException {
        InputStream in = socket.getInputStream();
        OutputStream out = socket.getOutputStream();
        String request = readLine(in);
        if (request == null) {
            return;
        }
        if (request.startsWith("AUDIO")) {
            boolean keepOnDevice = request.endsWith("both");
            AudioCapture.serve(out, keepOnDevice);
        } else if (request.startsWith("CONTROL")) {
            Control.serve(in, out);
        } else if (request.startsWith("POWER")) {
            Power.serve(in, out);
        } else {
            out.write(("ERR unknown request\n").getBytes(StandardCharsets.US_ASCII));
        }
    }

    /** An exception and its real cause, for the log. */
    static String describe(Throwable t) {
        StringBuilder text = new StringBuilder(t.toString());
        Throwable cause = t.getCause();
        int depth = 0;
        while (cause != null && depth++ < 4) {
            text.append(" <- ").append(cause);
            cause = cause.getCause();
        }
        return text.toString();
    }

    static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        while (line.size() < 200) {
            int b = in.read();
            if (b < 0) {
                return null;
            }
            if (b == '\n') {
                return new String(line.toByteArray(), StandardCharsets.US_ASCII).trim();
            }
            line.write(b);
        }
        return null;
    }

    static void writeLine(OutputStream out, String text) throws IOException {
        out.write((text + "\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
    }
}
