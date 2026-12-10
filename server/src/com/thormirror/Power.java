/*
 * Thor Mirror - MIT License, see LICENSE.
 * Portions adapted from scrcpy (loading DisplayControl to turn the screens off), Copyright (C) Genymobile and Romain Vimont,
 * licensed under the Apache License 2.0 (see licenses/scrcpy-Apache-2.0.txt).
 */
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
 * The console's screens while mirroring: dark, off, or on again.
 *
 *  - DARK: every screen's backlight at its lowest. The panels stay powered,
 *    so the console's own buttons and touch keep working. On the AYN Thor,
 *    the drivers of the buttons and of the touch screens go to sleep with
 *    the panels: that is why DARK is the mode to use while playing on it.
 *  - OFF: the panels are turned off (Android's hidden SurfaceControl API,
 *    same idea as scrcpy's "turn screen off", Apache 2.0). Android keeps
 *    running as if they were on: the picture still goes to the PC, and the
 *    PC can still control the console.
 *  - NORMAL: back to how it was.
 *
 * Request "POWER", then one byte per change:
 *   0 -> off, 1 -> dark, 2 -> normal
 * Answer per change: 1 = done, 0 = failed.
 * When the PC closes the connection (end of mirroring, or the PC program
 * stops), the screens are back to normal.
 */
final class Power {

    static final int MODE_OFF = 0;
    static final int MODE_DARK = 1;
    static final int MODE_NORMAL = 2;

    /** Left on the console while the screens are changed, in case this
     *  program is killed: the next start puts them back to normal. */
    private static final File MARKER = new File("/data/local/tmp/thor-mirror-screen-off");

    private static volatile int mode = MODE_NORMAL;
    private static Thread keeper;

    private Power() {
    }

    static void serve(InputStream in, OutputStream out) throws IOException {
        List<IBinder> tokens;
        try {
            tokens = displayTokens();
        } catch (Throwable t) {
            tokens = new ArrayList<>();
            System.out.println("INFO screen power not available: " + Server.describe(t));
        }
        Server.writeLine(out, "OK " + tokens.size());
        try {
            while (true) {
                int wanted = in.read();
                if (wanted < 0) {
                    break;                            // the PC closed the connection
                }
                boolean done = set(wanted == MODE_OFF ? MODE_OFF
                        : wanted == MODE_DARK ? MODE_DARK : MODE_NORMAL);
                out.write(done ? 1 : 0);
                out.flush();
            }
        } finally {
            restore();
        }
    }

    /** Back to normal if this program changed the screens. */
    static void restore() {
        if (mode != MODE_NORMAL) {
            set(MODE_NORMAL);
        }
    }

    /** At start: an earlier run was killed with the screens changed. */
    static void restoreAfterCrash() {
        if (MARKER.exists()) {
            System.out.println("INFO screens back to normal (left changed by an earlier run)");
            mode = MODE_OFF;                          // undo both, whatever it was
            setPower(MODE_NORMAL);
            setDark(false);
            mode = MODE_NORMAL;
            MARKER.delete();
        }
    }

    static synchronized boolean set(int wanted) {
        boolean done;
        if (wanted == MODE_NORMAL) {
            boolean a = mode != MODE_OFF || setPower(MODE_NORMAL);
            boolean b = mode != MODE_DARK || setDark(false);
            done = a && b;
        } else if (wanted == MODE_DARK) {
            if (mode == MODE_OFF) {
                setPower(MODE_NORMAL);
            }
            done = setDark(true);
        } else {
            if (mode == MODE_DARK) {
                setDark(false);
            }
            done = setPower(MODE_OFF);
        }
        if (done) {
            mode = wanted;
            try {
                if (wanted == MODE_NORMAL) {
                    MARKER.delete();
                } else {
                    MARKER.createNewFile();
                }
            } catch (IOException | SecurityException ignored) {
                // only a safety net
            }
            System.out.println("INFO screens: "
                    + (wanted == MODE_OFF ? "off" : wanted == MODE_DARK ? "dark" : "normal"));
            keepApplied();
        }
        return done;
    }

    /** Some firmwares turn a screen back on by themselves (seen with the
     *  bottom screen of the AYN Thor): the mode is applied again every 2 s. */
    private static synchronized void keepApplied() {
        if (keeper != null || mode == MODE_NORMAL) {
            return;
        }
        keeper = new Thread(new Runnable() {
            @Override
            public void run() {
                while (true) {
                    try {
                        Thread.sleep(2000);
                    } catch (InterruptedException e) {
                        return;
                    }
                    synchronized (Power.class) {
                        if (mode == MODE_NORMAL) {
                            keeper = null;
                            return;
                        }
                        if (mode == MODE_OFF) {
                            setPowerQuiet(MODE_OFF);
                        } else {
                            setDarkQuiet();
                        }
                    }
                }
            }
        });
        keeper.setDaemon(true);
        keeper.start();
    }

    // -- panels off / on --------------------------------------------------

    private static boolean setPower(int powerMode) {
        boolean done = false;
        try {
            Method setMode = Class.forName("android.view.SurfaceControl")
                    .getMethod("setDisplayPowerMode", IBinder.class, int.class);
            List<IBinder> tokens = displayTokens();
            int index = 0;
            for (IBinder token : tokens) {
                try {
                    setMode.invoke(null, token, powerMode);
                    done = true;
                    System.out.println("INFO screen " + index + " power " + powerMode + ": ok");
                } catch (Throwable t) {
                    System.out.println("INFO screen " + index + " power: " + Server.describe(t));
                }
                index++;
            }
        } catch (Throwable t) {
            System.out.println("INFO screen power: " + Server.describe(t));
        }
        return done;
    }

    private static void setPowerQuiet(int powerMode) {
        try {
            Method setMode = Class.forName("android.view.SurfaceControl")
                    .getMethod("setDisplayPowerMode", IBinder.class, int.class);
            for (IBinder token : displayTokens()) {
                try {
                    setMode.invoke(null, token, powerMode);
                } catch (Throwable ignored) {
                    // logged the first time
                }
            }
        } catch (Throwable ignored) {
            // logged the first time
        }
    }

    // -- backlight at its lowest ------------------------------------------

    /** Every screen's brightness at its minimum (true), or back (false).
     *  "Temporary" brightness: the user's own brightness setting is never
     *  changed, and Android drops it by itself when the screen sleeps. */
    private static boolean setDark(boolean dark) {
        boolean done = false;
        try {
            Object global = displayManagerGlobal();
            int[] ids = (int[]) global.getClass().getMethod("getDisplayIds").invoke(global);
            Method temporary = global.getClass().getMethod("setTemporaryBrightness",
                    int.class, float.class);
            for (int id : ids) {
                try {
                    temporary.invoke(global, id, dark ? 0.0f : Float.NaN);
                    done = true;
                    System.out.println("INFO display " + id + (dark ? " dark: ok" : " brightness back: ok"));
                } catch (Throwable t) {
                    System.out.println("INFO display " + id + " brightness: " + Server.describe(t));
                }
            }
        } catch (Throwable t) {
            System.out.println("INFO brightness: " + Server.describe(t));
        }
        return done;
    }

    private static void setDarkQuiet() {
        try {
            Object global = displayManagerGlobal();
            int[] ids = (int[]) global.getClass().getMethod("getDisplayIds").invoke(global);
            Method temporary = global.getClass().getMethod("setTemporaryBrightness",
                    int.class, float.class);
            for (int id : ids) {
                try {
                    temporary.invoke(global, id, 0.0f);
                } catch (Throwable ignored) {
                    // logged the first time
                }
            }
        } catch (Throwable ignored) {
            // logged the first time
        }
    }

    private static Object displayManagerGlobal() throws Exception {
        Class<?> globalClass = Class.forName("android.hardware.display.DisplayManagerGlobal");
        return globalClass.getDeclaredMethod("getInstance").invoke(null);
    }

    /** Tokens of every physical screen (both screens of the AYN Thor). */
    private static List<IBinder> displayTokens() throws Exception {
        List<IBinder> tokens = new ArrayList<>();
        Class<?> surfaceControl = Class.forName("android.view.SurfaceControl");
        Class<?> source = surfaceControl;
        long[] ids;
        try {
            // Android 10 to 13
            ids = (long[]) surfaceControl.getMethod("getPhysicalDisplayIds").invoke(null);
        } catch (NoSuchMethodException e) {
            // Android 14+: moved to DisplayControl, in services.jar
            source = loadDisplayControl();
            ids = (long[]) source.getMethod("getPhysicalDisplayIds").invoke(null);
        }
        Method token = source.getMethod("getPhysicalDisplayToken", long.class);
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
