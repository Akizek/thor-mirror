package com.thormirror;

import android.os.SystemClock;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;

/**
 * Touch and key events from the PC, injected on the chosen screen.
 *
 * Messages (big-endian):
 *   TOUCH: 1, action (0 down, 1 up, 2 move), screen (0 main, 1 second),
 *          x (u16, 0..65535 across the screen), y (u16)
 *   KEY:   2, action (0 down, 1 up), screen, keycode (i32), meta state (i32)
 *   PASTE: 3, screen, length (i32), UTF-8 text
 *          -> puts the text in the console's clipboard and pastes it
 *   PAD KEY: 4, action (0 down, 1 up), screen, keycode (i32)
 *          -> a gamepad button (KEYCODE_BUTTON_A, DPAD_UP...), as if it came
 *             from the console's own gamepad
 *   PAD AXES: 5, screen, then 6 x i16 (-32767..32767): left stick X, Y,
 *          right stick X, Y, left trigger, right trigger (0..32767)
 *   EVDEV OPEN: 6, length (u16), path of the console's gamepad (/dev/input/eventN)
 *   EVDEV: 7, count (u8), then count x (type u16, code u16, value i32)
 *          -> written to the gamepad's device, then a SYN_REPORT: Android and
 *             the games see them exactly as presses of the console's own pad
 *
 * And from the console to the PC, after the "OK" line:
 *   CLIPBOARD: 1, length (i32), UTF-8 text  (something was copied on the console)
 */
final class Control {

    private static final int TYPE_TOUCH = 1;
    private static final int TYPE_KEY = 2;
    private static final int TYPE_PASTE = 3;
    private static final int TYPE_PAD_KEY = 4;
    private static final int TYPE_PAD_AXES = 5;
    private static final int TYPE_EVDEV_OPEN = 6;
    private static final int TYPE_EVDEV = 7;
    private static final int TO_PC_CLIPBOARD = 1;
    private static final int KEYCODE_PASTE = 279;
    private static final int MAX_TEXT = 1 << 20;

    /** Text the PC put in the clipboard: not sent back to the PC. */
    private static volatile String fromPc;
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
        Thread watcher = watchClipboard(out);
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
                } else if (type == TYPE_PASTE) {
                    int screen = in.readUnsignedByte();
                    int length = in.readInt();
                    if (length < 0 || length > MAX_TEXT) {
                        throw new IOException("text too long: " + length);
                    }
                    byte[] bytes = new byte[length];
                    in.readFully(bytes);
                    paste(displays, screen, new String(bytes, StandardCharsets.UTF_8));
                } else if (type == TYPE_PAD_KEY) {
                    int action = in.readUnsignedByte();
                    int screen = in.readUnsignedByte();
                    int keycode = in.readInt();
                    padKey(displays, action, screen, keycode);
                } else if (type == TYPE_PAD_AXES) {
                    int screen = in.readUnsignedByte();
                    float[] axes = new float[6];
                    for (int i = 0; i < 6; i++) {
                        axes[i] = in.readShort() / 32767f;
                    }
                    padAxes(displays, screen, axes);
                } else if (type == TYPE_EVDEV_OPEN) {
                    byte[] path = new byte[in.readUnsignedShort()];
                    in.readFully(path);
                    evdevOpen(new String(path, StandardCharsets.UTF_8));
                } else if (type == TYPE_EVDEV) {
                    int count = in.readUnsignedByte();
                    int[] events = new int[count * 3];
                    for (int i = 0; i < count; i++) {
                        events[i * 3] = in.readUnsignedShort();
                        events[i * 3 + 1] = in.readUnsignedShort();
                        events[i * 3 + 2] = in.readInt();
                    }
                    evdevWrite(events);
                } else {
                    throw new IOException("unknown message " + type);
                }
            }
        } catch (EOFException closed) {
            // the PC closed the connection
        } finally {
            watcher.interrupt();
        }
    }

    /** Sends what is copied on the console to the PC (checked once a second). */
    private static Thread watchClipboard(final OutputStream out) {
        Thread thread = new Thread(new Runnable() {
            @Override
            public void run() {
                String last = Clipboard.getText();    // not the old content
                while (!Thread.currentThread().isInterrupted()) {
                    try {
                        Thread.sleep(1000);
                    } catch (InterruptedException e) {
                        return;
                    }
                    String text = Clipboard.getText();
                    if (text == null || text.equals(last)) {
                        continue;
                    }
                    last = text;
                    if (text.equals(fromPc)) {
                        continue;                      // it came from the PC
                    }
                    byte[] bytes = text.getBytes(StandardCharsets.UTF_8);
                    if (bytes.length > MAX_TEXT) {
                        continue;
                    }
                    try {
                        synchronized (out) {
                            DataOutputStream data = new DataOutputStream(out);
                            data.writeByte(TO_PC_CLIPBOARD);
                            data.writeInt(bytes.length);
                            data.write(bytes);
                            data.flush();
                        }
                    } catch (IOException closed) {
                        return;
                    }
                }
            }
        });
        thread.setDaemon(true);
        thread.start();
        return thread;
    }

    /** Puts the text in the console's clipboard and pastes it. If the clipboard
     *  cannot be set, types the text instead (letters the keyboard map knows). */
    private static void paste(int[] displays, int screen, String text) {
        if (Clipboard.setText(text)) {
            fromPc = text;
            key(displays, 0, screen, KEYCODE_PASTE, 0);
            key(displays, 1, screen, KEYCODE_PASTE, 0);
            return;
        }
        KeyCharacterMap map = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD);
        int displayId = displayFor(displays, screen);
        for (char c : text.toCharArray()) {
            KeyEvent[] events = map.getEvents(new char[]{c});
            if (events == null) {
                continue;                          // no key for this letter
            }
            for (KeyEvent event : events) {
                inject(event, displayId);
            }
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
    static int[] displayIds() {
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

    // -- gamepad -------------------------------------------------------------

    private static java.io.FileOutputStream evdev;
    private static String evdevPath;
    private static int evdevLogged;

    /** Opens the console's gamepad device to write events into it. */
    private static void evdevOpen(String path) {
        if (path.equals(evdevPath) && evdev != null) {
            return;
        }
        try {
            if (evdev != null) {
                evdev.close();
            }
            evdev = new java.io.FileOutputStream(path);
            evdevPath = path;
            System.out.println("INFO gamepad device open: " + path);
        } catch (IOException e) {
            evdev = null;
            evdevPath = null;
            System.out.println("INFO gamepad device NOT open: " + path + ": " + e);
        }
    }

    /** struct input_event, little-endian, then SYN_REPORT. 64-bit Android:
     *  16 bytes of time (left at 0: the kernel puts its own) + type, code, value. */
    private static void evdevWrite(int[] events) {
        if (evdev == null) {
            return;
        }
        boolean wide = String.valueOf(System.getProperty("os.arch")).contains("64");
        int timeSize = wide ? 16 : 8;
        int size = timeSize + 8;
        int count = events.length / 3 + 1;
        java.nio.ByteBuffer buffer = java.nio.ByteBuffer.allocate(size * count)
                .order(java.nio.ByteOrder.LITTLE_ENDIAN);
        for (int i = 0; i < count; i++) {
            boolean syn = i == count - 1;
            buffer.position(i * size + timeSize);
            buffer.putShort((short) (syn ? 0 : events[i * 3]));
            buffer.putShort((short) (syn ? 0 : events[i * 3 + 1]));
            buffer.putInt(syn ? 0 : events[i * 3 + 2]);
        }
        try {
            evdev.write(buffer.array());
            evdev.flush();
            if (evdevLogged < 6) {
                evdevLogged++;
                System.out.println("INFO gamepad device: " + (count - 1) + " event(s), first "
                        + events[0] + "/" + events[1] + "=" + events[2]);
            }
        } catch (IOException e) {
            System.out.println("INFO gamepad device write failed: " + e);
            evdev = null;
            evdevPath = null;
        }
    }

    private static int padDevice = Integer.MIN_VALUE;
    private static long padDown;

    /** The console's own gamepad (games listen to it), or -1 (virtual). */
    private static int padDeviceId() {
        if (padDevice != Integer.MIN_VALUE) {
            return padDevice;
        }
        padDevice = KeyCharacterMap.VIRTUAL_KEYBOARD;
        try {
            for (int id : InputDevice.getDeviceIds()) {
                InputDevice device = InputDevice.getDevice(id);
                if (device == null || device.isVirtual()) {
                    continue;
                }
                int sources = device.getSources();
                if ((sources & InputDevice.SOURCE_GAMEPAD) == InputDevice.SOURCE_GAMEPAD
                        || (sources & InputDevice.SOURCE_JOYSTICK) == InputDevice.SOURCE_JOYSTICK) {
                    padDevice = id;
                    System.out.println("INFO gamepad: " + device.getName() + " (" + id + ")");
                    break;
                }
            }
        } catch (Exception e) {
            System.out.println("INFO no gamepad found: " + e);
        }
        return padDevice;
    }

    private static int padLogged;

    /** Like a real gamepad: no screen given (Android sends it to the app that
     *  has the focus), source gamepad + keyboard, the console's pad device. */
    private static void padKey(int[] displays, int action, int screen, int keycode) {
        long now = SystemClock.uptimeMillis();
        int device = padDeviceId();
        KeyEvent event = new KeyEvent(now, now,
                action == 0 ? KeyEvent.ACTION_DOWN : KeyEvent.ACTION_UP,
                keycode, 0, 0, device, 0, 0,
                InputDevice.SOURCE_GAMEPAD | InputDevice.SOURCE_KEYBOARD);
        boolean done = injectFocused(event);
        if (padLogged < 6) {
            padLogged++;
            System.out.println("INFO pad key " + keycode + (action == 0 ? " down" : " up")
                    + " device " + device + (done ? "" : " NOT injected"));
        }
    }

    private static void padAxes(int[] displays, int screen, float[] axes) {
        long now = SystemClock.uptimeMillis();
        if (padDown == 0) {
            padDown = now;
        }
        MotionEvent.PointerProperties[] props = {new MotionEvent.PointerProperties()};
        props[0].id = 0;
        props[0].toolType = MotionEvent.TOOL_TYPE_UNKNOWN;
        MotionEvent.PointerCoords[] coords = {new MotionEvent.PointerCoords()};
        coords[0].setAxisValue(MotionEvent.AXIS_X, axes[0]);
        coords[0].setAxisValue(MotionEvent.AXIS_Y, axes[1]);
        coords[0].setAxisValue(MotionEvent.AXIS_Z, axes[2]);
        coords[0].setAxisValue(MotionEvent.AXIS_RZ, axes[3]);
        coords[0].setAxisValue(MotionEvent.AXIS_LTRIGGER, axes[4]);
        coords[0].setAxisValue(MotionEvent.AXIS_RTRIGGER, axes[5]);
        coords[0].setAxisValue(MotionEvent.AXIS_BRAKE, axes[4]);
        coords[0].setAxisValue(MotionEvent.AXIS_GAS, axes[5]);
        MotionEvent event = MotionEvent.obtain(padDown, now, MotionEvent.ACTION_MOVE, 1,
                props, coords, 0, 0, 1f, 1f, padDeviceId(), 0,
                InputDevice.SOURCE_JOYSTICK, 0);
        injectFocused(event);
        event.recycle();
    }

    /** Injects without a screen id: goes where a real gamepad's events go. */
    private static boolean injectFocused(InputEvent event) {
        try {
            Object result = injectMethod.invoke(inputManager, event, INJECT_ASYNC);
            return !(result instanceof Boolean) || (Boolean) result;
        } catch (Exception e) {
            System.out.println("INFO inject failed: " + Server.describe(e));
            return false;
        }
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
