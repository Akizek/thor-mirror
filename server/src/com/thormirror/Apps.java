/*
 * Thor Mirror - MIT License, see LICENSE.
 * Portions adapted from scrcpy (setting ActivityThread.mInitialApplication), Copyright (C) Genymobile and Romain Vimont,
 * licensed under the Apache License 2.0 (see licenses/scrcpy-Apache-2.0.txt).
 */
package com.thormirror;

import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Bitmap;
import android.annotation.TargetApi;
import android.graphics.Canvas;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.drawable.AdaptiveIconDrawable;
import android.graphics.drawable.Drawable;
import android.os.Build;
import android.os.Looper;
import android.util.Base64;

import java.io.ByteArrayOutputStream;
import java.util.List;

/**
 * The games and apps of the device, for the app launcher of Thor Mirror.
 *
 * Started by the PC with:
 *   CLASSPATH=/data/local/tmp/thor-mirror-server.jar app_process / com.thormirror.Apps
 *
 * Prints one line per screen, then one line per app, then its icon:
 *   SCREEN <index> <logical display id>
 *   APP <tab> label <tab> package/activity <tab> game|app|system
 *   ICON <tab> package/activity <tab> PNG in base64 (64 x 64)
 *   END
 * The PC starts an app with "am start --display <id> -n package/activity".
 * License: MIT. Written with the help of an AI assistant.
 */
public final class Apps {

    private static final int ICON_SIZE = 64;

    private Apps() {
    }

    public static void main(String[] args) {
        try {
            Looper.prepareMainLooper();
        } catch (Throwable ignored) {
            // already prepared
        }
        int[] displays = Control.displayIds();
        for (int i = 0; i < displays.length; i++) {
            System.out.println("SCREEN " + i + " " + displays[i]);
        }
        boolean icons = !(args.length > 0 && args[0].equals("--no-icons"));
        if (icons) {
            giveApplication();
        }
        try {
            PackageManager pm = FakeContext.get().getPackageManager();
            Intent intent = new Intent(Intent.ACTION_MAIN);
            intent.addCategory(Intent.CATEGORY_LAUNCHER);
            List<ResolveInfo> found = pm.queryIntentActivities(intent, 0);
            for (ResolveInfo info : found) {
                String component = info.activityInfo.packageName + "/" + info.activityInfo.name;
                String label = clean(String.valueOf(info.loadLabel(pm)));
                ApplicationInfo app = info.activityInfo.applicationInfo;
                String kind = "app";
                if (isGame(app)) {
                    kind = "game";
                } else if ((app.flags & ApplicationInfo.FLAG_SYSTEM) != 0) {
                    kind = "system";
                }
                System.out.println("APP\t" + label + "\t" + component + "\t" + kind);
                if (icons) {
                    String png = icon(info, pm);
                    if (png != null) {
                        System.out.println("ICON\t" + component + "\t" + png);
                    }
                }
                System.out.flush();
            }
        } catch (Throwable t) {
            System.out.println("ERR " + Server.describe(t));
        }
        if (icons) {
            System.out.println("INFO icons made: " + iconsMade + ", missing: " + iconsMissing);
        }
        System.out.println("END");
        System.out.flush();
        System.exit(0);
    }

    /**
     * Android draws adaptive icons (and its default icon) with the resources of
     * "the current application". A program started with app_process has none,
     * so every such icon failed with a NullPointerException. This gives the
     * process an Application built on the shell context (as scrcpy does).
     */
    private static void giveApplication() {
        try {
            android.app.Application app = new android.app.Application();
            java.lang.reflect.Method attach = android.content.ContextWrapper.class
                    .getDeclaredMethod("attachBaseContext", android.content.Context.class);
            attach.setAccessible(true);
            attach.invoke(app, FakeContext.get());
            Class<?> threadClass = Class.forName("android.app.ActivityThread");
            java.lang.reflect.Field current = threadClass.getDeclaredField("sCurrentActivityThread");
            current.setAccessible(true);
            Object thread = current.get(null);
            if (thread != null) {
                java.lang.reflect.Field initial = threadClass.getDeclaredField("mInitialApplication");
                initial.setAccessible(true);
                initial.set(thread, app);
            }
        } catch (Throwable t) {
            System.out.println("INFO no application for the icons: " + Server.describe(t));
        }
    }

    @SuppressWarnings("deprecation")
    private static boolean isGame(ApplicationInfo app) {
        if (Build.VERSION.SDK_INT >= 26 && app.category == ApplicationInfo.CATEGORY_GAME) {
            return true;
        }
        return (app.flags & ApplicationInfo.FLAG_IS_GAME) != 0;
    }

    private static String clean(String text) {
        return text.replace('\t', ' ').replace('\n', ' ').replace('\r', ' ').trim();
    }

    private static int iconFailures;
    private static int iconsMade;
    private static int iconsMissing;

    /** The app's icon as a PNG in base64, or null. Several ways are tried one
     *  after the other, because some launchers and Android builds give
     *  icons that one way cannot draw. */
    private static String icon(ResolveInfo info, PackageManager pm) {
        Drawable[] drawables = new Drawable[3];
        String[] names = {"activity icon", "app icon", "unbadged icon"};
        try {
            drawables[0] = info.loadIcon(pm);
        } catch (Throwable t) {
            failed(info, names[0], t);
        }
        try {
            drawables[1] = pm.getApplicationIcon(info.activityInfo.applicationInfo);
        } catch (Throwable t) {
            failed(info, names[1], t);
        }
        try {
            drawables[2] = info.activityInfo.loadUnbadgedIcon(pm);
        } catch (Throwable t) {
            failed(info, names[2], t);
        }
        for (int i = 0; i < drawables.length; i++) {
            Drawable drawable = drawables[i];
            if (drawable == null) {
                continue;
            }
            String png = toPng(info, names[i], drawable);
            if (png != null) {
                iconsMade++;
                return png;
            }
        }
        iconsMissing++;
        return null;
    }

    private static String toPng(ResolveInfo info, String name, Drawable drawable) {
        Bitmap bitmap = null;
        // Adaptive icons (most apps since Android 8): their two layers are drawn
        // one after the other, clipped to a rounded square.
        if (Build.VERSION.SDK_INT >= 26 && drawable instanceof AdaptiveIconDrawable) {
            try {
                bitmap = adaptive((AdaptiveIconDrawable) drawable);
            } catch (Throwable t) {
                failed(info, name + ", adaptive", t);
            }
            if (bitmap != null && empty(bitmap)) {
                bitmap = null;
            }
        }
        if (bitmap == null) {
            try {
                bitmap = Bitmap.createBitmap(ICON_SIZE, ICON_SIZE, Bitmap.Config.ARGB_8888);
                Canvas canvas = new Canvas(bitmap);
                drawable.setBounds(0, 0, ICON_SIZE, ICON_SIZE);
                drawable.draw(canvas);
            } catch (Throwable t) {
                failed(info, name + ", draw", t);
                return null;
            }
            if (empty(bitmap)) {
                failed(info, name, new IllegalStateException(
                        "drawn empty (" + drawable.getClass().getSimpleName() + ")"));
                return null;
            }
        }
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            if (!bitmap.compress(Bitmap.CompressFormat.PNG, 100, out) || out.size() == 0) {
                throw new IllegalStateException("PNG not made");
            }
            bitmap.recycle();
            return Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
        } catch (Throwable t) {
            failed(info, name + ", png", t);
            return null;
        }
    }

    /** True when nothing at all was drawn on the bitmap. */
    private static boolean empty(Bitmap bitmap) {
        for (int y = 4; y < ICON_SIZE; y += 6) {
            for (int x = 4; x < ICON_SIZE; x += 6) {
                if ((bitmap.getPixel(x, y) >>> 24) != 0) {
                    return false;
                }
            }
        }
        return true;
    }

    @TargetApi(26)
    private static Bitmap adaptive(AdaptiveIconDrawable icon) {
        Bitmap bitmap = Bitmap.createBitmap(ICON_SIZE, ICON_SIZE, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bitmap);
        Path round = new Path();
        float r = ICON_SIZE * 0.22f;
        round.addRoundRect(new RectF(0, 0, ICON_SIZE, ICON_SIZE), r, r, Path.Direction.CW);
        canvas.clipPath(round);
        // layers are 108 units wide, of which the middle 72 show
        int extra = ICON_SIZE * 18 / 72;
        Drawable[] layers = {icon.getBackground(), icon.getForeground()};
        for (Drawable layer : layers) {
            if (layer != null) {
                layer.setBounds(-extra, -extra, ICON_SIZE + extra, ICON_SIZE + extra);
                layer.draw(canvas);
            }
        }
        return bitmap;
    }

    private static void failed(ResolveInfo info, String step, Throwable t) {
        if (iconFailures++ < 12) {
            System.out.println("INFO icon " + info.activityInfo.packageName + " (" + step + "): "
                    + Server.describe(t));
        }
    }
}
