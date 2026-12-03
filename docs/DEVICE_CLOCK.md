# Device-locked clock-in

Everyone who is paid clocks in from **one phone the Master has approved**, and every clock-in and clock-out needs that phone's own unlock (fingerprint, face, or the phone's PIN, pattern or passcode).

| | Android | iPhone |
|---|---|---|
| Where | The Y ERP app | The website, https://yalavartiinfra.com |
| Proof | An EC P-256 key kept in the Android Keystore; each punch is a signature made after the unlock | A passkey (WebAuthn); each punch is the passkey's answer after Face ID, Touch ID or the passcode |
| Selfie | Optional | Compulsory for a clock-in |

Only the **Master** approves, rejects or revokes a phone, and switches the rule on. A colleague invited as an admin cannot (`refuse_colleague`). Approving a new phone revokes the old one (one approved phone per person, whichever kind). Deactivating or deleting an employee revokes or removes their phone; a password reset does not change it.

## How a punch works

1. The phone asks `POST /api/employee/attendance/challenge` with `{purpose: in|out, lat, lng, accuracy}`. The server saves the position with a one-time code (good for two minutes, once).
2. The phone signs it. Android signs the text `yerp-clock|<in|out>|<client_id>|<employee_id>|<device_id>|<nonce>|<lat 6dp>|<lng 6dp>|<signed_at ISO>`; the position in it is the one the server saved, never one sent with the punch. An iPhone answers the passkey challenge.
3. `POST /api/employee/attendance/clock-in` (or `-out`) carries the code and the proof. The server checks the code (exists, is theirs, right purpose, unused, not expired, made for the approved phone), the proof, and for Android that `signed_at` is within two minutes of the server's clock; then the existing Job Lock and same-device checks run on the saved position.
4. Anything turned away is written to the Job Lock refusals list with its reason (Attendance, Job Lock).

Code: `backend/app/services/device_clock.py`, `backend/app/routers/phone_clock.py`, the gate in `backend/app/routers/employee_portal.py`. Tests: `backend/tests/test_device_clock.py` (a real EC key and a software passkey sign real responses; nothing in the checks is mocked).

## Release and rollout

1. **Ship the server and the screens first.** The switch *Only phone-signed clock-ins count* (Attendance, Settings) is **off**, so the server still accepts a punch with no code while people register.
2. **A new APK is needed.** The Android key is native code (`DeviceKeyPlugin`, plus `androidx.biometric`). Once that APK is **signed and published** (not before), set `mobile/web-min-native.txt` to its build's run number so phones on an older APK are asked to update. Set it earlier and older phones stop receiving new screens while there is nothing for them to update to; the screens already run on them with the ordinary clock while the switch is off. The screens also check for the plugin themselves and say "Update the Y ERP app".
3. **Everyone registers.** An Android phone makes its key and asks the Master the first time the app is opened after signing in. An iPhone user opens *My work, My Phone* on the website and makes a passkey. The Master approves from Approvals ("Phone registration") or from the person's page (People).
4. **Switch it on** once Settings, Attendance shows *Everybody who is paid has an approved phone*. The switch refuses while somebody paid has none, unless the Master chooses *Switch on anyway*.

While the switch is off, anybody without an approved phone (or on an older APK) keeps the ordinary clock buttons, so releasing the screens locks nobody out. Approved phones sign from the start.

The release APK is signed from the four release-signing secrets in GitHub (see `mobile/android/app/build.gradle`). Those secrets are not set up yet, so until they are, the APK a build produces cannot be released to people.

## Known limits

- A phone with no screen lock cannot make the key ("Set a PIN or pattern on your phone first").
- Adding a fingerprint or face to an Android phone invalidates the key (`setInvalidatedByBiometricEnrollment`): the phone makes a new key and the Master approves it again. Reinstalling the app does the same.
- Android 9 and 10: a face unlock alone may not authorise the key; the person is asked to use their fingerprint or PIN.
- The website clock for an iPhone depends on Safari allowing a passkey on `yalavartiinfra.com` only; `www.` redirects to it. There is no other address.
- A rooted phone with a hook on the app could ask the key to sign, but only after the owner unlocks the phone each time. Mock locations are reported by the app, as before.
- Gang attendance (one person clocking for a crew) is not covered by this.
