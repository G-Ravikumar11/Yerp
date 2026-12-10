# Android

The generated Android Studio / Gradle project. Everything here is Android only; iOS lives in `../ios/`.

- Package: `com.yerp.app` (`app/build.gradle`)
- Permissions: `app/src/main/AndroidManifest.xml` (internet, camera, notifications)
- Push: put Firebase's `app/google-services.json` here (git-ignored). Without it the app builds and push stays off.
  The Firebase project is **Y ERP** (`y-erp-2498a`). The server sends through it once Railway has `FCM_PROJECT_ID`
  and `FCM_SERVICE_ACCOUNT_JSON` (the project's service-account key, as one line); `GET /api/devices/status` says whether it can.
  Notices use the white Y (`res/drawable/ic_stat_yerp.xml`), the logo blue and the "Notifications" channel (`res/values/notifications.xml`).
- Release signing: copy `keystore.properties.example` to `keystore.properties` (git-ignored), or let CI use the secrets below.

Build on a laptop with the Android SDK: `cd mobile && npx cap sync android && cd android && ./gradlew assembleDebug`.
CI needs no setup: `.github/workflows/mobile-build.yml` builds the debug APK and the release AAB.

CI secrets (all optional): `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD` (the keystore is PKCS12: one password opens the store and the key), `GOOGLE_SERVICES_JSON`.
