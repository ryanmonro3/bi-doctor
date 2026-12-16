# A Blue Iris user for bi-doctor

bi-doctor reads most of what it needs from the Windows registry, the Blue Iris
log files and the Windows event log. For live camera status (signal, frame rate)
it asks Blue Iris through its web API, which needs a Blue Iris user.

Give bi-doctor its own user **without administrator rights**. bi-doctor only
sends read commands (`login`, `status`, `camlist`, `logout`), and a limited user
means the stored password cannot change your settings.

## Create the user

1. In Blue Iris, open **Settings > Users** and click **Add**.
2. Pick a user name (for example `bidoctor`) and a long random password.
3. Leave **Administrator** unticked.
4. Allow it to view all cameras, or the cameras bi-doctor checks are limited to
   the ones it can see.
5. Make sure the web server is on (**Settings > Web server**). bi-doctor connects
   to `127.0.0.1` on this PC, so nothing has to be opened on your router.

## Save it in bi-doctor

Run these in an administrator window (or use the Start menu shortcut Set Blue Iris user):

```
bidoctor set-credentials
bidoctor api-probe
```

`set-credentials` asks for the user name and password. The password is not shown
while you type. `api-probe` logs in, lists your cameras with their live state,
and says whether the user is an administrator.

## How the password is stored

* Encrypted with Windows DPAPI (machine scope) in
  `%ProgramData%\bi-doctor\secret\bi-credentials.bin`. Machine scope is needed so
  the monitor can read it when it runs as SYSTEM.
* That folder is readable only by SYSTEM and Administrators.
* The password is never written to reports, logs or the console. Login uses Blue
  Iris's challenge (an MD5 hash of user, session and password), so the password
  itself is not sent over the network.

## Failed logins

Blue Iris can ban an address after repeated failed logins, which would also lock
out other apps on this PC. bi-doctor stops after **two** failed logins in a row and
waits before trying again: **15 minutes**, then 1 hour, 4 hours, and at most a day
(since 0.4.1; a working login starts over). The wait and when the next try is are shown
by [API-004](rules/API-004.md). Saving new credentials clears the wait.

To remove the saved user: `bidoctor set-credentials --remove`.
