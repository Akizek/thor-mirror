package com.thormirror;

import android.content.ClipData;
import android.os.IBinder;

import java.lang.reflect.Method;

/**
 * The console's clipboard, read and written with the rights of the adb shell
 * through Android's clipboard service (hidden API, so reached by reflection).
 *
 * The methods' parameters change between Android versions (package name,
 * attribution tag, user id, device id...). Instead of listing every version,
 * the arguments are filled by type: the first String is the package name,
 * other Strings are null, ints are 0 (main user, main device).
 */
final class Clipboard {

    private static Object service;

    private Clipboard() {
    }

    private static synchronized Object service() throws Exception {
        if (service == null) {
            Class<?> serviceManager = Class.forName("android.os.ServiceManager");
            Object binder = serviceManager.getMethod("getService", String.class)
                    .invoke(null, "clipboard");
            Class<?> stub = Class.forName("android.content.IClipboard$Stub");
            service = stub.getMethod("asInterface", IBinder.class).invoke(null, binder);
        }
        return service;
    }

    private static Object[] arguments(Class<?>[] types, Object first) {
        Object[] values = new Object[types.length];
        int start = 0;
        if (first != null) {
            values[0] = first;
            start = 1;
        }
        boolean packageGiven = false;
        for (int i = start; i < types.length; i++) {
            Class<?> type = types[i];
            if (type == String.class) {
                values[i] = packageGiven ? null : FakeContext.PACKAGE_NAME;
                packageGiven = true;
            } else if (type == int.class) {
                values[i] = 0;
            } else if (type == boolean.class) {
                values[i] = false;
            } else {
                values[i] = null;
            }
        }
        return values;
    }

    /** The console's clipboard text, or null. */
    static String getText() {
        try {
            Object clipboard = service();
            for (Method method : clipboard.getClass().getMethods()) {
                if (!method.getName().equals("getPrimaryClip")) {
                    continue;
                }
                try {
                    Object result = method.invoke(clipboard, arguments(method.getParameterTypes(), null));
                    if (!(result instanceof ClipData)) {
                        return null;
                    }
                    ClipData clip = (ClipData) result;
                    if (clip.getItemCount() == 0) {
                        return null;
                    }
                    CharSequence text = clip.getItemAt(0).getText();
                    return text == null ? null : text.toString();
                } catch (IllegalArgumentException wrongVersion) {
                    // another overload: try the next one
                }
            }
        } catch (Exception e) {
            System.out.println("INFO clipboard not read: " + Server.describe(e));
        }
        return null;
    }

    /** Puts text in the console's clipboard. Returns false when it failed. */
    static boolean setText(String text) {
        try {
            Object clipboard = service();
            ClipData clip = ClipData.newPlainText("Thor Mirror", text);
            for (Method method : clipboard.getClass().getMethods()) {
                if (!method.getName().equals("setPrimaryClip")) {
                    continue;
                }
                Class<?>[] types = method.getParameterTypes();
                if (types.length == 0 || types[0] != ClipData.class) {
                    continue;
                }
                try {
                    method.invoke(clipboard, arguments(types, clip));
                    return true;
                } catch (IllegalArgumentException wrongVersion) {
                    // another overload: try the next one
                }
            }
        } catch (Exception e) {
            System.out.println("INFO clipboard not set: " + Server.describe(e));
        }
        return false;
    }
}
