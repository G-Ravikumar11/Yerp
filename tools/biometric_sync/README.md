# Y ERP biometric sync

Sends punches from the office's eSSL eTimeTrackLite attendance system to Y ERP, so attendance shows there within a
minute or two. It runs on the office computer that holds the attendance database and only **reads** it.

## Set up (about a minute)

1. **On the office computer** (over AnyDesk is fine), open Y ERP in its browser, sign in as the Master, and go to
   People > Attendance > **Biometric** > **Download set-up package**.
2. **Unzip it** and double-click **`SETUP.bat`**. Click **Yes** when Windows asks for permission.

That is all. `SETUP.bat`:
- makes the program (`YerpBiometric.exe`) on the spot with the C# compiler that comes with Windows' .NET Framework -
  **nothing is downloaded and nothing is installed**;
- looks at **every** SQL Server on the computer and takes the attendance database with the newest punch (an old copy,
  such as `etimetracklite1` with punches up to 2020, often sits beside the live `etimetracklite`);
- when eTimeTrackLite's live database will not open for this Windows account, asks for the SQL login eTimeTrackLite
  itself uses there (its Database Settings, often `sa`). That login is used **once**, in the set-up window, and never saved;
- gives the sync **read-only** access for the computer's own SYSTEM account, which the every-minute task runs as, so
  **no password is kept at all**. Only if that cannot be given does it make a read-only SQL login (`yerp_reader`).
  If `config.ini` ever holds another login's password, the program swaps it for its own access on its next run and
  takes the password out;
- sends the last 7 days' punches, starts an every-minute Windows task that keeps going with nobody signed in, and runs
  it once to prove it works.

### Which Windows

Any Windows from **Windows 7 SP1 / Server 2008 R2 to Windows 11 / Server 2025, 32- or 64-bit**. It needs the
Microsoft .NET Framework 4.5 or newer, which Windows 8, 10 and 11 already have. On Windows 7, if `SETUP.bat` says .NET
is missing, install ".NET Framework 4.8" (the offline installer from microsoft.com) and run it again. It talks to SQL
Server 2005 or newer through .NET's own client, so no ODBC driver is needed, and to Y ERP over TLS 1.2.

Internet is needed only for reaching Y ERP itself.

To bring in more history later: `YerpBiometric.exe --backfill 30` (in this folder).

## eTimeTrackLite closed? The machines are read directly

eTimeTrackLite saves punches only while it is open and downloading. When it is closed on the computer the sync runs on,
or has saved nothing for 20 minutes, the sync reads the machines **itself**, every 5 minutes, the way eTimeTrackLite does
(ZKTeco's protocol, network port 4370, with the address and comm key eTimeTrackLite has for each machine). It only
**reads**: it never clears a machine's log, sets its clock or switches it off, so eTimeTrackLite still finds every punch
when it is opened. A punch sent this way is the same punch eTimeTrackLite later saves (person, time, machine number), so
nothing arrives twice. A machine that does not answer is tried again after 30 minutes; Y ERP's Biometric tab names it.
Machines on a USB lead, or that send over the internet themselves, cannot be read this way. In `config.ini`, `[machines]`
`read = off` turns it off, `always` reads them every few minutes whatever eTimeTrackLite does.
The list of machines and everybody's number on them is kept in `machines.json` beside the program, so the machines are
still read when the attendance database itself cannot be opened.

## Machines that send to Y ERP themselves

A machine can also be given Y ERP as its cloud server (Menu > Comm. > Cloud Server Setting: yalavartiinfra.com, port 443,
HTTPS on). It then sends each punch to Y ERP the moment it is made, with no office computer in between. Y ERP knows a
machine by its serial number: from version 11 this program reports each machine's serial number from eTimeTrackLite's
Devices table, so nobody types them. On the Biometric tab the Master gives the address the machines sent to before
(the office's eTimeTrackLite); Y ERP passes every message on to it unchanged, so eTimeTrackLite keeps getting every punch,
and keeps what it missed while that server was off until it is back. A punch that arrives both ways is kept once.

## It updates itself

Every answer from Y ERP names the version of this program it has. When that is not the one here, the program fetches
the new source with its key, makes it with the same compiler `build.bat` uses, checks the new one starts, and puts it in
place (the one before is kept as `YerpBiometric.old.exe`). The next minute's run is the new program, so fixes reach the
office without anybody reinstalling. A version that will not build or start is left alone for six hours and this one
keeps running; `sync.log` says which. By hand: `YerpBiometric.exe --update-from some.cs`.

## In Y ERP afterwards

The Biometric tab says **Working** when punches are arriving.

- **Machines:** each appears the first time it sends a punch. Give it a name and the site it stands at.
- **Punches belonging to nobody:** a number from the machines that matches no employee code. Where the machine's name
  for the person plainly matches an employee, a **"Looks like ... - match"** button is shown; press it. Otherwise put the
  number against the person in the list below.

## If something is wrong

- **Y ERP's Biometric tab says it first.** Every run tells Y ERP how it went: an error reading the attendance database,
  the newest punch in that database (long ago = eTimeTrackLite is not downloading from the machines), punches dated
  ahead of this computer's clock, and how far this computer's clock is from Y ERP's. "Silent" there means the task is
  not running here or cannot reach the internet: run `run_now.bat`, which says why, and `SETUP.bat` again.
- `sync.log` in this folder says what happened each minute (kept to about 2 MB; the one before is `sync.log.1`).
- **Could not reach Y ERP ... date and time / certificate**: set this computer's date and time right; then run
  Windows Update. **... TLS 1.2**: on Windows 7 / Server 2008 R2 install .NET Framework 4.8 and the TLS 1.2 updates.
- **A web proxy**: the set-up copies the one Windows uses into `config.ini` (`proxy = http://host:port`), because the
  every-minute task, running as SYSTEM, does not see it. Put it there by hand if it was added later.
- Each run reads two days back (`overlap_minutes`), so punches a machine uploads late still arrive; nothing is sent twice.
- A machine whose clock runs fast: its punches are not sent until the time comes, and they do not stop the others.
- **".NET Framework 4.5 or newer"**: see *Which Windows* above.
- **"key is not in use"** or **401**: a new package or key was made in Y ERP. Download the package again and run
  `SETUP.bat`.
- **The task reads no punches** although `run_check.bat` shows them: SQL Server shows the computer's SYSTEM account, which
  the every-minute task runs as, less than the person signed in. The set-up notices this and offers to run the task as
  that Windows account (it asks for its password once). Y ERP's Biometric tab shows what the task sees.
- **Login failed** in `sync.log`: run `SETUP.bat` again; it gives the access afresh.
- **"newest punch ... days ago"** in the set-up: the database found is an old copy; eTimeTrackLite saves today's
  punches somewhere else. The set-up looks at every SQL Server and database on the computer and takes the one with the
  newest punch; if even that is old, it lists any Access files (.mdb) in eSSL folders - eTimeTrackLite may be keeping
  attendance in one of those, or it may run on another computer (then run `SETUP.bat` there). eTimeTrackLite's own
  Database Settings, on its sign-in screen, say which it uses.
- **Cannot open database**: leave `name =` empty in `config.ini` and the program finds the database by itself, or run
  `SETUP.bat` as administrator.
- **Nothing new although people punched:** with eTimeTrackLite closed the sync reads the machines within 5 minutes (see
  above); `run_check.bat` shows each machine and what it holds. A machine it cannot reach is named on the Biometric tab.

## Other files

| File | What it does |
|---|---|
| `YerpBiometric.cs` | The program, as readable source. `build.bat` turns it into `YerpBiometric.exe`. |
| `run_check.bat` | Looks at the database, the key and each machine, shows what it found, sends nothing. |
| `run_now.bat` | Sends once. |
| `install_task.bat` / `remove_task.bat` | Starts / stops the every-minute task (as administrator). |
| `make_reader_login.sql` | The read-only access, to give by hand in Management Studio if the set-up could not. |
| `machines.json` | The machines and people's numbers, kept by the program for reading the machines when the database is shut. |
| `config.ini` | The settings. Holds a key (and a password if a SQL login is used): keep the folder where only administrators can open it. |
| `test\SelfTest.cs` | Tests, run by the Y ERP test suite on Windows; not part of the package. |
