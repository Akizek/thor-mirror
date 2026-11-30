package com.thormirror;

import android.os.SystemClock;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;

import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

/**
 * Touch and key events from the PC, injected on the chosen screen.
 *
 * Messages (big-endian):
 *   TOUCH: 1, action (0 down, 1 up, 2 move), screen (0 main, 1 second),
 *          x (u16, 0..65535 across the screen), y (u16)
 *   KEY:   2, action (0 down, 1 up), screen, keycode (i32), meta state (i32)
 */
final class Control {

    private static final int TYPE_TOUCH = 1;
    private static final int TYPE_KEY = 2;
    private static final int INJECT_ASYNC = 0;

    private static Object inputManager;
    private static Method injectMethod;
    private static Method setDisplayIdMethod;

    private Control() {
    }

    static void serve(InputStream rawIn, OutputStream out) throws IOException {
        try {
            prepare();
        } catch (Exception e) {
            Server.writeLine(out, "ERR control is not possible: " + e);
            return;
        }
        int[] displays = displayIds();
        Server.writeLine(out, "OK " + displays.length);
        System.out.println("INFO control started, screens: " + displays.length);
        DataInputStream in = new DataInputStream(rawIn);
        long[] downTime = new long[2];
        try {
            while (true) {
                int type = in.readUnsignedByte();
                if (type == TYPE_TOUCH) {
                    int action = in.readUnsignedByte();
                    int screen = in.readUnsignedByte();
                    int x = in.readUnsignedShort();
                    int y = in.readUnsignedShort();
                    touch(displays, downTime, action, screen, x, y);
                } else if (type == TYPE_KEY) {
                    int action = in.readUnsignedByte();
                    int screen = in.readUnsignedByte();
                    int keycode = in.readInt();
                    int meta = in.readInt();
                    key(displays, action, screen, keycode, meta);
                } else {
                    throw new IOException("unknown message " + type);
                }
            }
        } catch (EOFException closed) {
            // the PC closed the connection
        }
    }

    private static void prepare() throws Exception {
        if (injectMethod != null) {
            return;
        }
        Class<?> managerClass;
        try {
            // Android 14+
            managerClass = Class.forName("android.hardware.input.InputManagerGlobal");
        } catch (ClassNotFoundException e) {
            managerClass = Class.forName("android.hardware.input.InputManager");
        }
        inputManager = managerClass.getDeclaredMethod("getInstance").invoke(null);
        injectMethod = managerClass.getMethod("injectInputEvent", InputEvent.class, int.class);
        try {
            setDisplayIdMethod = InputEvent.class.getMethod("setDisplayId", int.class);
        } catch (NoSuchMethodException e) {
            setDisplayIdMethod = null;   // old Android: main screen only
        }
    }

    /** Logical ids of the screens: [main, second...]. */
    private static int[] displayIds() {
        try {
            Object global = displayManagerGlobal();
            int[] ids = (int[]) global.getClass().getMethod("getDisplayIds").invoke(global);
            int second = -1;
            for (int id : ids) {
                if (id != 0) {
                    second = id;
                    break;
                }
            }
            return second >= 0 ? new int[]{0, second} : new int[]{0};
        } catch (Exception e) {
            System.out.println("INFO screens not read: " + e);
            return new int[]{0};
        }
    }

    private static Object displayManagerGlobal() throws Exception {
        Class<?> globalClass = Class.forName("android.hardware.display.DisplayManagerGlobal");
        return globalClass.getDeclaredMethod("getInstance").invoke(null);
    }

    /** Size of a screen as apps see it (turns with the screen). */
    private static int[] displaySize(int displayId) {
        try {
            Object global = displayManagerGlobal();
            Object info = global.getClass().getMethod("getDisplayInfo", int.class)
                    .invoke(global, displayId);
            Field width = info.getClass().getDeclaredField("logicalWidth");
            Field height = info.getClass().getDeclaredField("logicalHeight");
            width.setAccessible(true);
            height.setAccessible(true);
            return new int[]{width.getInt(info), height.getInt(info)};
        } catch (Exception e) {
            return null;
        }
    }

    private static int displayFor(int[] displays, int screen) {
        return screen < displays.length ? displays[screen] : displays[0];
    }

    private static void touch(int[] displays, long[] downTime, int action, int screen,
                              int x, int y) {
        int displayId = displayFor(displays, screen);
        int[] size = displaySize(displayId);
        if (size == null) {
            return;
        }
        float px = x / 65535f * (size[0] - 1);
        float py = y / 65535f * (size[1] - 1);
        int slot = screen == 0 ? 0 : 1;
        long now = SystemClock.uptimeMillis();
        int motionAction;
        if (action == 0) {
            downTime[slot] = now;
            motionAction = MotionEvent.ACTION_DOWN;
        } else if (action == 1) {
            motionAction = MotionEvent.ACTION_UP;
        } else {
            motionAction = MotionEvent.ACTION_MOVE;
        }
        if (downTime[slot] == 0) {
            downTime[slot] = now;
        }
        MotionEvent event = MotionEvent.obtain(downTime[slot], now, motionAction, px, py, 0);
        event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        inject(event, displayId);
        event.recycle();
        if (action == 1) {
            downTime[slot] = 0;
        }
    }

    private static void key(int[] displays, int action, int screen, int keycode, int meta) {
        long now = SystemClock.uptimeMillis();
        KeyEvent event = new KeyEvent(now, now,
                action == 0 ? KeyEvent.ACTION_DOWN : KeyEvent.ACTION_UP,
                keycode, 0, meta, KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0,
                InputDevice.SOURCE_KEYBOARD);
        inject(event, displayFor(displays, screen));
    }

    private static void inject(InputEvent event, int displayId) {
        try {
            if (setDisplayIdMethod != null) {
                setDisplayIdMethod.invoke(event, displayId);
            }
            injectMethod.invoke(inputManager, event, INJECT_ASYNC);
        } catch (Exception e) {
            System.out.println("INFO inject failed: " + e);
        }
    }
}
