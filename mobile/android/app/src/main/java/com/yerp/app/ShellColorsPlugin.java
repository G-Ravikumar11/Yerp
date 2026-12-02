package com.yerp.app;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.view.View;
import android.view.Window;

import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Paints what is behind the page: the window under the status bar, under the gesture bar and in a turned phone's side margins,
 * and the light or dark look of the bar icons. On Android 15 and later the status bar has no colour of its own (the page is
 * drawn edge to edge), so the colour behind it is this window; the page asks for the one that matches its theme.
 * The last colour is kept, so the next start paints it before the page is up and there is no black flash.
 */
@CapacitorPlugin(name = "ShellColors")
public class ShellColorsPlugin extends Plugin {
    private static final String PREFS = "shell";
    private static final String COLOR = "color";
    private static final String DARK = "dark";

    @PluginMethod
    public void paint(final PluginCall call) {
        final String color = call.getString("color", "#f1efea");
        final boolean dark = Boolean.TRUE.equals(call.getBoolean("dark", false));
        final Activity activity = getActivity();
        activity.runOnUiThread(() -> {
            try {
                apply(activity, Color.parseColor(color), dark);
                activity.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putInt(COLOR, Color.parseColor(color)).putBoolean(DARK, dark).apply();
            } catch (Throwable ignored) {
                // A colour that cannot be read, or a phone that refuses: leave the bars as they are.
            }
            call.resolve();
        });
    }

    /** Called as the app starts, with what was painted last time. */
    static void applyLast(Activity activity) {
        try {
            SharedPreferences p = activity.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            if (p.contains(COLOR)) apply(activity, p.getInt(COLOR, 0), p.getBoolean(DARK, false));
        } catch (Throwable ignored) {
            // Never stop the app opening because of this.
        }
    }

    private static void apply(Activity activity, int color, boolean dark) {
        Window window = activity.getWindow();
        window.setBackgroundDrawable(new ColorDrawable(color));
        window.getDecorView().setBackgroundColor(color);
        View content = window.getDecorView().findViewById(android.R.id.content);
        if (content != null) content.setBackgroundColor(color);
        WindowInsetsControllerCompat controller = WindowCompat.getInsetsController(window, window.getDecorView());
        controller.setAppearanceLightStatusBars(!dark);
        controller.setAppearanceLightNavigationBars(!dark);
    }
}
