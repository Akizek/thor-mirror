/*
 * Thor Mirror - MIT License, see LICENSE.
 * Portions adapted from scrcpy (the shell context), Copyright (C) Genymobile and Romain Vimont,
 * licensed under the Apache License 2.0 (see licenses/scrcpy-Apache-2.0.txt).
 * Modified for Thor Mirror: own protocol, mix rules for games, error reporting.
 */
package com.thormirror;

import android.annotation.TargetApi;
import android.content.AttributionSource;
import android.content.Context;
import android.content.ContextWrapper;
import android.os.Build;

import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

/**
 * A Context that says it is the adb shell ("com.android.shell", uid 2000).
 * Android's audio classes need a Context to check permissions; a program
 * started with app_process has none, so this one is built from the system
 * context. (The same approach as scrcpy, Apache License 2.0.)
 */
public final class FakeContext extends ContextWrapper {

    public static final String PACKAGE_NAME = "com.android.shell";
    public static final int SHELL_UID = 2000;

    private static FakeContext instance;

    public static synchronized FakeContext get() {
        if (instance == null) {
            instance = new FakeContext(systemContext());
        }
        return instance;
    }

    private FakeContext(Context base) {
        super(base);
    }

    /** ActivityThread.systemMain()-like: a system Context for this process. */
    private static Context systemContext() {
        try {
            Class<?> activityThreadClass = Class.forName("android.app.ActivityThread");
            Constructor<?> constructor = activityThreadClass.getDeclaredConstructor();
            constructor.setAccessible(true);
            Object activityThread = constructor.newInstance();

            Field current = activityThreadClass.getDeclaredField("sCurrentActivityThread");
            current.setAccessible(true);
            current.set(null, activityThread);

            Field systemThread = activityThreadClass.getDeclaredField("mSystemThread");
            systemThread.setAccessible(true);
            systemThread.setBoolean(activityThread, true);

            Method getSystemContext = activityThreadClass.getDeclaredMethod("getSystemContext");
            return (Context) getSystemContext.invoke(activityThread);
        } catch (java.lang.reflect.InvocationTargetException e) {
            throw new RuntimeException("No system context: " + e.getCause(), e.getCause());
        } catch (Exception e) {
            throw new RuntimeException("No system context: " + e, e);
        }
    }

    @Override
    public String getPackageName() {
        return PACKAGE_NAME;
    }

    @Override
    public String getOpPackageName() {
        return PACKAGE_NAME;
    }

    @TargetApi(Build.VERSION_CODES.S)
    @Override
    public AttributionSource getAttributionSource() {
        AttributionSource.Builder builder = new AttributionSource.Builder(SHELL_UID);
        builder.setPackageName(PACKAGE_NAME);
        return builder.build();
    }

    @Override
    public Context getApplicationContext() {
        return this;
    }
}
