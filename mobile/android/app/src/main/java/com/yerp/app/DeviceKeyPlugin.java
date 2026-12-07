package com.yerp.app;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.provider.Settings;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyPermanentlyInvalidatedException;
import android.security.keystore.KeyProperties;
import android.security.keystore.UserNotAuthenticatedException;
import android.util.Base64;

import androidx.activity.result.ActivityResult;
import androidx.biometric.BiometricManager;
import androidx.biometric.BiometricPrompt;
import androidx.core.content.ContextCompat;
import androidx.fragment.app.FragmentActivity;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.util.UUID;

/**
 * The phone's own clock-in key.
 *
 * Y ERP makes an EC P-256 key inside the phone's secure hardware (the Android Keystore). The key can sign only after the
 * person unlocks the phone (fingerprint, face, or the PIN, pattern or password), and it never leaves the phone: the server
 * is given the public half, once, and the Master approves it. Every clock-in and clock-out is then a signature over text
 * the server made up, so a punch cannot be made by anything but this phone after its owner unlocked it.
 *
 *   status()        -> { hasKey, invalidated, deviceSecure, canAuthenticate, deviceId, publicKey }
 *   createKey()     -> { publicKey (base64 of the X.509 form), deviceId, strongBox }   (replaces any key made before)
 *   sign({ text })  -> { signature (base64, DER) }   (asks for the unlock first)
 *
 * Which way the unlock is asked depends on the Android version:
 *   30 and later  the key needs an unlock for every signature (fingerprint, face or the lock-screen credential), asked with
 *                 BiometricPrompt over the signature itself;
 *   28 and 29     the key is good for 10 seconds after an unlock; BiometricPrompt asks, then the signature is made;
 *   23 to 27      the same 10 seconds, asked with the system's "confirm your PIN or pattern" screen.
 */
@CapacitorPlugin(name = "DeviceKey")
public class DeviceKeyPlugin extends Plugin {
    private static final String ALIAS = "yerp_clock_key";
    private static final String PROVIDER = "AndroidKeyStore";
    private static final String PREFS = "devicekey";
    private static final String DEVICE_ID = "device_id";
    private static final int VALID_SECONDS = 10;
    private static final int STRONG = BiometricManager.Authenticators.BIOMETRIC_STRONG;
    private static final int CREDENTIAL = BiometricManager.Authenticators.DEVICE_CREDENTIAL;

    private KeyStore store() throws Exception {
        KeyStore ks = KeyStore.getInstance(PROVIDER);
        ks.load(null);
        return ks;
    }

    private boolean deviceSecure() {
        KeyguardManager km = (KeyguardManager) getContext().getSystemService(Context.KEYGUARD_SERVICE);
        return km != null && km.isDeviceSecure();
    }

    private boolean canAuthenticate() {
        if (!deviceSecure()) return false;
        if (Build.VERSION.SDK_INT >= 30) {
            return BiometricManager.from(getContext()).canAuthenticate(STRONG | CREDENTIAL) == BiometricManager.BIOMETRIC_SUCCESS;
        }
        return true;   // a screen lock is set, and every older version can ask for it
    }

    private SharedPreferences prefs() {
        return getContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /** One id for this phone's key: made with the key, gone with it. */
    private String deviceId(boolean make) {
        String id = prefs().getString(DEVICE_ID, "");
        if ((id == null || id.isEmpty()) && make) {
            id = UUID.randomUUID().toString().replace("-", "").substring(0, 24);
            prefs().edit().putString(DEVICE_ID, id).apply();
        }
        return id == null ? "" : id;
    }

    /**
     * The phone itself, as Android knows it: the ANDROID_ID (one per phone, app signing key and user; it survives uninstalling and
     * installing the app again, and changes only on a factory reset), kept as a hash so the raw value never leaves the phone.
     * The server uses it to see that an app put on again is the phone the Master already approved.
     */
    private String hardwareId() {
        try {
            String raw = Settings.Secure.getString(getContext().getContentResolver(), Settings.Secure.ANDROID_ID);
            if (raw == null || raw.isEmpty()) return "";
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(("yerp-phone|" + raw).getBytes(StandardCharsets.UTF_8));
            StringBuilder out = new StringBuilder();
            for (int i = 0; i < 16; i++) out.append(String.format("%02x", hash[i]));
            return out.toString();
        } catch (Throwable e) {
            return "";
        }
    }

    private String publicKeyText() {
        try {
            KeyStore ks = store();
            if (!ks.containsAlias(ALIAS)) return "";
            PublicKey key = ks.getCertificate(ALIAS).getPublicKey();
            return Base64.encodeToString(key.getEncoded(), Base64.NO_WRAP);
        } catch (Throwable e) {
            return "";
        }
    }

    /** A fingerprint or face was added since the key was made: Android has killed the key, and it can never sign again. */
    private boolean invalidated() {
        try {
            Signature probe = Signature.getInstance("SHA256withECDSA");
            probe.initSign(privateKey());
            return false;
        } catch (KeyPermanentlyInvalidatedException e) {
            return true;
        } catch (Throwable other) {
            return false;   // for example "needs an unlock first", which is a healthy key
        }
    }

    @PluginMethod
    public void status(PluginCall call) {
        String key = publicKeyText();
        JSObject out = new JSObject();
        out.put("hasKey", !key.isEmpty());
        out.put("invalidated", !key.isEmpty() && invalidated());
        out.put("deviceSecure", deviceSecure());
        out.put("canAuthenticate", canAuthenticate());
        out.put("deviceId", key.isEmpty() ? "" : deviceId(false));
        out.put("publicKey", key);
        out.put("hardwareId", hardwareId());
        call.resolve(out);
    }

    @PluginMethod
    public void createKey(PluginCall call) {
        if (!deviceSecure()) {
            call.reject("Set a PIN or pattern on your phone first.", "NO_LOCK");
            return;
        }
        try {
            KeyStore ks = store();
            if (ks.containsAlias(ALIAS)) ks.deleteEntry(ALIAS);
            boolean strongBox = false;
            PublicKey pub;
            try {
                pub = generate(true).generateKeyPair().getPublic();
                strongBox = Build.VERSION.SDK_INT >= 28;
            } catch (Throwable noStrongBox) {
                // StrongBox is a separate secure chip some phones do not have; the ordinary secure hardware does the same job.
                if (ks.containsAlias(ALIAS)) ks.deleteEntry(ALIAS);
                pub = generate(false).generateKeyPair().getPublic();
            }
            JSObject out = new JSObject();
            out.put("publicKey", Base64.encodeToString(pub.getEncoded(), Base64.NO_WRAP));
            out.put("deviceId", deviceId(true));
            out.put("strongBox", strongBox);
            call.resolve(out);
        } catch (Throwable e) {
            call.reject("This phone could not make its clock-in key: " + e.getMessage(), "FAILED");
        }
    }

    private KeyPairGenerator generate(boolean tryStrongBox) throws Exception {
        KeyGenParameterSpec.Builder spec = new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true);
        if (Build.VERSION.SDK_INT >= 30) {
            spec.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG | KeyProperties.AUTH_DEVICE_CREDENTIAL);
        } else {
            spec.setUserAuthenticationValidityDurationSeconds(VALID_SECONDS);
        }
        // A fingerprint added later kills the key: somebody who knows the PIN cannot add their own finger and clock in as the owner.
        if (Build.VERSION.SDK_INT >= 24) spec.setInvalidatedByBiometricEnrollment(true);
        if (tryStrongBox && Build.VERSION.SDK_INT >= 28) spec.setIsStrongBoxBacked(true);
        KeyPairGenerator gen = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER);
        gen.initialize(spec.build());
        return gen;
    }

    @PluginMethod
    public void sign(final PluginCall call) {
        final String text = call.getString("text", "");
        if (text == null || text.isEmpty()) {
            call.reject("There is nothing to sign.", "FAILED");
            return;
        }
        try {
            if (!store().containsAlias(ALIAS)) {
                call.reject("This phone has no clock-in key yet.", "NO_KEY");
                return;
            }
        } catch (Throwable e) {
            call.reject("This phone's key store could not be read.", "FAILED");
            return;
        }
        if (!deviceSecure()) {
            call.reject("Set a PIN or pattern on your phone first.", "NO_LOCK");
            return;
        }
        final Activity activity = getActivity();
        if (Build.VERSION.SDK_INT >= 30) {
            activity.runOnUiThread(() -> askWithSignature(call, text));
        } else if (Build.VERSION.SDK_INT >= 28) {
            activity.runOnUiThread(() -> askThenSign(call, text));
        } else {
            confirmCredential(call, text);
        }
    }

    private static final String TITLE = "Confirm it's you to clock in";

    private BiometricPrompt.PromptInfo.Builder prompt(int allowed) {
        BiometricPrompt.PromptInfo.Builder b = new BiometricPrompt.PromptInfo.Builder()
            .setTitle(TITLE)
            .setSubtitle("Y ERP")
            .setAllowedAuthenticators(allowed);
        return b;
    }

    private String failure(int code, CharSequence message) {
        return message == null ? "The phone's unlock was not confirmed." : message.toString();
    }

    private boolean cancelled(int code) {
        return code == BiometricPrompt.ERROR_USER_CANCELED || code == BiometricPrompt.ERROR_NEGATIVE_BUTTON || code == BiometricPrompt.ERROR_CANCELED;
    }

    private PrivateKey privateKey() throws Exception {
        return (PrivateKey) store().getKey(ALIAS, null);
    }

    private void keyProblem(PluginCall call, Throwable e) {
        if (e instanceof KeyPermanentlyInvalidatedException) {
            call.reject("A fingerprint or face was added to this phone, so its clock-in key stopped working. It has to be set up again and approved by the Master.", "KEY_INVALIDATED");
        } else if (e instanceof UserNotAuthenticatedException) {
            call.reject("Unlock with your fingerprint, PIN or pattern (a face unlock alone may not count).", "NOT_AUTHENTICATED");
        } else {
            call.reject("The phone could not sign: " + e.getMessage(), "FAILED");
        }
    }

    private String signed(Signature signature, String text) throws Exception {
        signature.update(text.getBytes(StandardCharsets.UTF_8));
        return Base64.encodeToString(signature.sign(), Base64.NO_WRAP);
    }

    private void done(PluginCall call, String signature) {
        JSObject out = new JSObject();
        out.put("signature", signature);
        call.resolve(out);
    }

    /** Android 11 and later: the unlock is for this one signature. */
    private void askWithSignature(final PluginCall call, final String text) {
        try {
            final Signature signature = Signature.getInstance("SHA256withECDSA");
            signature.initSign(privateKey());
            BiometricPrompt.PromptInfo info = prompt(STRONG | CREDENTIAL).build();
            BiometricPrompt p = new BiometricPrompt((FragmentActivity) getActivity(), ContextCompat.getMainExecutor(getContext()), new BiometricPrompt.AuthenticationCallback() {
                @Override
                public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                    try {
                        done(call, signed(result.getCryptoObject().getSignature(), text));
                    } catch (Throwable e) {
                        keyProblem(call, e);
                    }
                }

                @Override
                public void onAuthenticationError(int code, CharSequence message) {
                    call.reject(failure(code, message), cancelled(code) ? "CANCELLED" : "FAILED");
                }
            });
            p.authenticate(info, new BiometricPrompt.CryptoObject(signature));
        } catch (Throwable e) {
            keyProblem(call, e);
        }
    }

    /** Android 9 and 10: BiometricPrompt, then the signature within the key's ten seconds. */
    private void askThenSign(final PluginCall call, final String text) {
        try {
            BiometricPrompt.PromptInfo info = prompt(BiometricManager.Authenticators.BIOMETRIC_WEAK | CREDENTIAL).build();
            BiometricPrompt p = new BiometricPrompt((FragmentActivity) getActivity(), ContextCompat.getMainExecutor(getContext()), new BiometricPrompt.AuthenticationCallback() {
                @Override
                public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                    signNow(call, text);
                }

                @Override
                public void onAuthenticationError(int code, CharSequence message) {
                    call.reject(failure(code, message), cancelled(code) ? "CANCELLED" : "FAILED");
                }
            });
            p.authenticate(info);
        } catch (Throwable e) {
            keyProblem(call, e);
        }
    }

    private void signNow(PluginCall call, String text) {
        try {
            Signature signature = Signature.getInstance("SHA256withECDSA");
            signature.initSign(privateKey());
            done(call, signed(signature, text));
        } catch (Throwable e) {
            keyProblem(call, e);
        }
    }

    /** Android 6 to 8: the system's own "confirm your PIN or pattern" screen, then the signature within ten seconds. */
    private void confirmCredential(PluginCall call, String text) {
        KeyguardManager km = (KeyguardManager) getContext().getSystemService(Context.KEYGUARD_SERVICE);
        Intent intent = km == null ? null : km.createConfirmDeviceCredentialIntent(TITLE, "Y ERP");
        if (intent == null) {
            call.reject("Set a PIN or pattern on your phone first.", "NO_LOCK");
            return;
        }
        startActivityForResult(call, intent, "credentialResult");
    }

    @ActivityCallback
    private void credentialResult(PluginCall call, ActivityResult result) {
        if (call == null) return;
        if (result.getResultCode() != Activity.RESULT_OK) {
            call.reject("The phone's unlock was not confirmed.", "CANCELLED");
            return;
        }
        signNow(call, call.getString("text", ""));
    }
}
