package com.thormirror;

import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Bitmap;
import android.graphics.Canvas;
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
        System.out.println("END");
        System.out.flush();
        System.exit(0);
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

    private static String icon(ResolveInfo info, PackageManager pm) {
        try {
            Drawable drawable = info.loadIcon(pm);
            if (drawable == null) {
                return null;
            }
            Bitmap bitmap = Bitmap.createBitmap(ICON_SIZE, ICON_SIZE, Bitmap.Config.ARGB_8888);
            Canvas canvas = new Canvas(bitmap);
            drawable.setBounds(0, 0, ICON_SIZE, ICON_SIZE);
            drawable.draw(canvas);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            bitmap.compress(Bitmap.CompressFormat.PNG, 100, out);
            bitmap.recycle();
            return Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
        } catch (Throwable t) {
            return null;
        }
    }
}
