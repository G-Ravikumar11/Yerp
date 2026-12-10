package com.yerp.app;

import android.content.Context;
import android.os.Build;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Says whether this copy of the app was installed by the Google Play Store. A copy from Play must be updated only by Play
 * (its Device and Network Abuse policy), so the page then never offers the APK from our own server; a copy installed
 * from that APK keeps the offer.
 */
@CapacitorPlugin(name = "InstallSource")
public class InstallSourcePlugin extends Plugin {
    static final String PLAY_STORE = "com.android.vending";

    @PluginMethod
    public void get(PluginCall call) {
        String installer = installer(getContext());
        JSObject out = new JSObject();
        out.put("installer", installer == null ? "" : installer);
        out.put("fromPlay", PLAY_STORE.equals(installer));
        call.resolve(out);
    }

    @SuppressWarnings("deprecation")
    static String installer(Context context) {
        try {
            String pkg = context.getPackageName();
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                return context.getPackageManager().getInstallSourceInfo(pkg).getInstallingPackageName();
            }
            return context.getPackageManager().getInstallerPackageName(pkg);
        } catch (Exception e) {
            return null;
        }
    }
}
