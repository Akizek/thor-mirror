package com.thormirror;

import android.os.IBinder;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;

/**
 * Turns the console's screens off while mirroring, and on again.
 *
 * Only the panels are turned off: Android keeps running as if they were on,
 * so the picture still goes to the PC, apps keep running and touches from
 * the PC still work. Same idea as scrcpy's "turn screen off" (Apache 2.0),
 * written here with Android's hidden SurfaceControl API.
 *
 * Request "POWER", then one byte per change:
 *   0 -> screens off, 2 -> screens on (normal)
 * Answer per change: 1 = done, 0 = failed.
 * When the PC closes the connection (end of mirroring, or the PC program
 * stops), the screens are turned on again.
 */
final class Power {

    static final int MODE_OFF = 0;
    static final int MODE_NORMAL = 2;

    /** Left on the console while its screens are off, in case this program
     *  is killed: the next start turns them on again. */
    private static final File MARKER = new File("/data/local/tmp/thor-mirror-screen-off");

    private static volatile boolean off = false;

    private Power() {
    }

    static void serve(InputStream in, OutputStream out) throws IOException {
        List<IBinder> tokens;
        try {
            tokens = displayTokens();
        } catch (Throwable t) {
            Server.writeLine(out, "ERR screen off is not possible: " + Server.describe(t));
            return;
        }
        if (tokens.isEmpty()) {
            Server.writeLine(out, "ERR screen off is not possible: no screen found");
            return;
        }
        Server.writeLine(out, "OK " + tokens.size());
        try {
            while (true) {
                int mode = in.read();
                if (mode < 0) {
                    break;                            // the PC closed the connection
                }
                boolean done = set(mode == MODE_OFF ? MODE_OFF : MODE_NORMAL);
                out.write(done ? 1 : 0);
                out.flush();
            }
        } finally {
            restore();
        }
    }

    /** Turns the screens on again if this program turned them off. */
    static void restore() {
        if (off) {
            set(MODE_NORMAL);
        }
    }

    /** At start: an earlier run was killed with the screens off. */
    static void restoreAfterCrash() {
        if (MARKER.exists()) {
            System.out.println("INFO turning the screens on again (left off by an earlier run)");
            set(MODE_NORMAL);
        }
    }

    static synchronized boolean set(int mode) {
        boolean done = false;
        try {
            Method setMode = Class.forName("android.view.SurfaceControl")
                    .getMethod("setDisplayPowerMode", IBinder.class, int.class);
            for (IBinder token : displayTokens()) {
                try {
                    setMode.invoke(null, token, mode);
                    done = true;
                } catch (Throwable t) {
                    System.out.println("INFO screen power: " + Server.describe(t));
                }
            }
        } catch (Throwable t) {
            System.out.println("INFO screen power: " + Server.describe(t));
        }
        if (done) {
            off = mode == MODE_OFF;
            try {
                if (off) {
                    MARKER.createNewFile();
                } else {
                    MARKER.delete();
                }
            } catch (IOException | SecurityException ignored) {
                // only a safety net
            }
            System.out.println("INFO screens " + (off ? "off" : "on"));
        }
        return done;
    }

    /** Tokens of every physical screen (both screens of the AYN Thor). */
    private static List<IBinder> displayTokens() throws Exception {
        List<IBinder> tokens = new ArrayList<>();
        Class<?> surfaceControl = Class.forName("android.view.SurfaceControl");
        try {
            // Android 10 to 13
            long[] ids = (long[]) surfaceControl.getMethod("getPhysicalDisplayIds").invoke(null);
            Method token = surfaceControl.getMethod("getPhysicalDisplayToken", long.class);
            for (long id : ids) {
                IBinder binder = (IBinder) token.invoke(null, id);
                if (binder != null) {
                    tokens.add(binder);
                }
            }
            return tokens;
        } catch (NoSuchMethodException e) {
            // Android 14+: moved to DisplayControl, in services.jar
        }
        Class<?> displayControl = loadDisplayControl();
        long[] ids = (long[]) displayControl.getMethod("getPhysicalDisplayIds").invoke(null);
        Method token = displayControl.getMethod("getPhysicalDisplayToken", long.class);
        for (long id : ids) {
            IBinder binder = (IBinder) token.invoke(null, id);
            if (binder != null) {
                tokens.add(binder);
            }
        }
        return tokens;
    }

    private static Class<?> displayControlClass;

    private static Class<?> loadDisplayControl() throws Exception {
        if (displayControlClass != null) {
            return displayControlClass;
        }
        Class<?> factory = Class.forName("com.android.internal.os.ClassLoaderFactory");
        Method create = factory.getDeclaredMethod("createClassLoader", String.class,
                String.class, String.class, ClassLoader.class, int.class, boolean.class,
                String.class);
        ClassLoader loader = (ClassLoader) create.invoke(null,
                "/system/framework/services.jar", null, null,
                ClassLoader.getSystemClassLoader(), 0, true, null);
        Class<?> cls = loader.loadClass("com.android.server.display.DisplayControl");
        Method loadLibrary = Runtime.class.getDeclaredMethod("loadLibrary0", Class.class,
                String.class);
        loadLibrary.setAccessible(true);
        loadLibrary.invoke(Runtime.getRuntime(), cls, "android_servers");
        displayControlClass = cls;
        return cls;
    }
}
