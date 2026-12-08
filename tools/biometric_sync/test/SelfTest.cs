// Tests for YerpBiometric.cs, with a fake database standing in for SQL Server (which is not on a build machine) so what
// it sends is what the real one would. Compiled together with the program and run by backend/tests/test_biometric_tool.py
// on Windows:  csc /main:YerpBiometric.SelfTest /out:selftest.exe /r:System.Web.Extensions.dll YerpBiometric.cs test\SelfTest.cs
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;

namespace YerpBiometric
{
    /// <summary>Answers the few queries the program makes, from tables given as name -> (columns, rows).</summary>
    class FakeDb : IDb
    {
        readonly Dictionary<string, KeyValuePair<string[], List<object[]>>> tables;

        public FakeDb(Dictionary<string, KeyValuePair<string[], List<object[]>>> tables) { this.tables = tables; }

        public List<object[]> Query(string sql, params object[] args)
        {
            var s = string.Join(" ", sql.Split(new[] { ' ', '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries));
            if (s.Contains("FROM INFORMATION_SCHEMA.COLUMNS"))
            {
                KeyValuePair<string[], List<object[]>> t;
                return tables.TryGetValue((string)args[0], out t) ? t.Key.Select(c => new object[] { c }).ToList() : new List<object[]>();
            }
            if (s.Contains("FROM INFORMATION_SCHEMA.TABLES"))
            {
                var pattern = (string)args[0];
                var prefix = pattern.Split('[')[0];
                return tables.Keys.Where(n => pattern.Contains("[") ? n.StartsWith(prefix) : n == pattern).Select(n => new object[] { n }).ToList();
            }
            if (s.StartsWith("SELECT MAX("))
            {
                // SELECT MAX([col]) FROM [table]
                var col = s.Split(new[] { "MAX([" }, StringSplitOptions.None)[1].Split(']')[0];
                var name = s.Split(new[] { "FROM [" }, StringSplitOptions.None)[1].Split(']')[0];
                var t = tables[name];
                var at = Array.IndexOf(t.Key, col);
                var times = t.Value.Select(r => r[at]).OfType<DateTime>().Where(v => args.Length == 0 || v <= (DateTime)args[0]).ToList();
                return new List<object[]> { new object[] { times.Count > 0 ? (object)times.Max() : null } };
            }
            if (s.Contains("FROM Employees")) return tables["Employees"].Value;
            if (s.Contains("FROM [DeviceLogs_")) return tables[s.Split(new[] { "FROM [" }, StringSplitOptions.None)[1].Split(']')[0]].Value;
            if (s.Contains("FROM AttendanceLogs")) return tables["AttendanceLogs"].Value;
            throw new Exception("unexpected query: " + s);
        }
    }

    /// <summary>A database that will not let the program in, as SQL Server does when the SYSTEM account was never given access.</summary>
    class BrokenDb : IDb
    {
        public List<object[]> Query(string sql, params object[] args) { throw new InvalidOperationException("Login failed for user 'NT AUTHORITY\\SYSTEM'."); }
    }

    static class SelfTest
    {
        static int failed, passed;

        static void Check(string name, bool ok, string detail = "")
        {
            if (ok) passed++; else failed++;
            Console.WriteLine((ok ? "PASS " : "FAIL ") + name + (ok || detail.Length == 0 ? "" : "  -> " + detail));
        }

        static KeyValuePair<string[], List<object[]>> T(string[] cols, params object[][] rows) { return new KeyValuePair<string[], List<object[]>>(cols, rows.ToList()); }

        // Rows come back in the order the program selects them: id, code, number on the machine, name.
        static KeyValuePair<string[], List<object[]>> Employees()
        {
            return T(new[] { "EmployeeId", "EmployeeName", "EmployeeCode", "EmployeeCodeInDevice" },
                     new object[] { 11, "E-77", "5", "RAVI  KUMAR" }, new object[] { 12, "E-78", "6", "Sita Rao" }, new object[] { 13, "", "7", "No Code" },
                     new object[] { 14, "0", "100482", "MANASA BONGURU" });
        }

        static Settings Cfg(string send = "code")
        {
            var c = Settings.Read(Path.Combine(Path.GetTempPath(), "no-such-yerp-config.ini"));
            c.Set("database", "send", send);
            return c;
        }

        public static int Main()
        {
            var now = DateTime.Now;
            var today = DateTime.Today;
            var month = string.Format("DeviceLogs_{0}_{1}", now.Month, now.Year);

            // The machines' raw logs carry the HR code and the name; a number nobody has is sent as it is.
            var raw = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "Employees", Employees() },
                { month, T(new[] { "UserId", "LogDate", "DeviceId", "Direction" }, new object[] { "5", now, 3, "In" }, new object[] { "9", now, 3, null }) },
            };
            var got = Attendance.Gather(Cfg(), new FakeDb(raw), today);
            Check("raw logs are read when they exist", got.Key == "DeviceLogs", got.Key);
            var p = got.Value;
            Check("a raw punch carries the HR code and the tidied name", p[0].Code == "E-77" && p[0].Name == "RAVI KUMAR" && p[0].Direction == "in", p[0].Code + "/" + p[0].Name);
            Check("a number nobody has is sent as it is, with no name", p[1].Code == "9" && p[1].Name == "" && p[1].Device == "3");
            Check("send = device sends the number on the machine", Attendance.Gather(Cfg("device"), new FakeDb(raw), today).Value[0].Code == "5");

            // Without raw logs, the daily table gives an in and an out; "1900-01-01" is no out.
            var day = new DateTime(2026, 11, 16);
            var daily = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "Employees", Employees() },
                { "AttendanceLogs", T(new[] { "EmployeeId", "AttendanceDate", "InTime", "OutTime", "InDeviceId", "OutDeviceId" },
                    new object[] { 12, day, "09:02", "18:31", 1, 1 }, new object[] { 11, day, "09:10", "1900-01-01 00:00:00", 1, null },
                    new object[] { 13, day, new DateTime(2026, 11, 16, 8, 55, 0), new TimeSpan(17, 5, 0), 2, 2 },
                    new object[] { 14, day, "09:08", null, 68, null }) },
            };
            got = Attendance.Gather(Cfg(), new FakeDb(daily), day);
            var by = got.Value.ToDictionary(x => x.Code + "/" + x.Direction);
            Check("the daily table is read when there are no raw logs", got.Key == "AttendanceLogs");
            Check("a day's in and out, as times on that day", by["E-78/in"].Time == "2026-11-16 09:02:00" && by["E-78/out"].Time == "2026-11-16 18:31:00");
            Check("no out when the out is 1900", !by.ContainsKey("E-77/out") && by["E-77/in"].Name == "RAVI KUMAR");
            Check("real datetime and time columns are read too", by["7/in"].Time == "2026-11-16 08:55:00" && by["7/out"].Time == "2026-11-16 17:05:00");
            // Somebody with no code in eTimeTrackLite (or "0", which many share) is sent by the number on the machine - not
            // as "0", which gave their punch to whoever had 0 in Y ERP.
            Check("no code: sent by the number on the machine, never as 0", by.ContainsKey("100482/in") && by["100482/in"].Number == "100482"
                  && by["100482/in"].Name == "MANASA BONGURU" && !got.Value.Any(x => x.Code == "0" || x.Code == "14"));
            Check("the machine's number goes with every punch", by["E-78/in"].Number == "6" && by["E-77/in"].Number == "5");

            // Times written every way the attendance system has been seen to write them.
            Check("clock: 24-hour with seconds", Attendance.Clock(day, "09:02:07") == "2026-11-16 09:02:07");
            Check("clock: 12-hour", Attendance.Clock(day, "6:31 PM") == "2026-11-16 18:31:00");
            Check("clock: a whole date and time", Attendance.Clock(day, "16/11/2026 09:02:00") == "2026-11-16 09:02:00");
            Check("clock: blanks are no time", Attendance.Clock(day, "") == null && Attendance.Clock(day, "--:--") == null && Attendance.Clock(day, null) == null);

            // The month tables to look in run across a year's end.
            var tables = Attendance.MonthTables(new DateTime(2025, 12, 20), new DateTime(2026, 1, 5));
            Check("month tables across a year's end", tables.SequenceEqual(new[] { "DeviceLogs_12_2025", "DeviceLogs_1_2026" }), string.Join(",", tables));

            // Punch tables are put in order by month and year, not by name.
            var ordered = new[] { "DeviceLogs_9_2019", "DeviceLogs_11_2026", "DeviceLogs_8_2017", "DeviceLogs_1_2026" }.OrderBy(Attendance.MonthOrder).ToArray();
            Check("punch tables in order of month and year", ordered.SequenceEqual(new[] { "DeviceLogs_8_2017", "DeviceLogs_9_2019", "DeviceLogs_1_2026", "DeviceLogs_11_2026" }), string.Join(",", ordered));

            // Server names to try start with the one given and have no repeats.
            var servers = Setup.ServerCandidates("OFFICE-PC\\SQLEXPRESS");
            Check("server names start with the one given, no repeats", servers[0] == "OFFICE-PC\\SQLEXPRESS" && servers.Count == servers.Distinct().Count());
            var withInstances = Setup.ServerCandidates("", new[] { "MSSQLSERVER", "SQLEXPRESS", "ETIME" });
            Check("every installed SQL Server is tried", withInstances.Contains(".\\ETIME") && withInstances.Count(x => x == ".") == 1
                  && withInstances.Count(x => x.Equals(".\\SQLEXPRESS", StringComparison.OrdinalIgnoreCase)) == 1, string.Join(",", withInstances));

            // config.ini is written and read back as it was.
            var path = Path.Combine(Path.GetTempPath(), "yerp-selftest-" + Guid.NewGuid().ToString("N") + ".ini");
            var c = Cfg();
            c.Set("yerp", "url", "https://example.test"); c.Set("yerp", "api_key", "k-123");
            c.Set("database", "server", ".\\SQLEXPRESS"); c.Set("database", "user", "");
            c.Write(path);
            var back = Settings.Read(path);
            File.Delete(path);
            Check("config.ini round trip", back.Get("yerp", "api_key") == "k-123" && back.Get("database", "server") == ".\\SQLEXPRESS"
                  && back.Get("database", "user") == "" && back.Get("database", "send") == "code" && back.GetInt("yerp", "every_seconds", 0) == 60);

            // Sending: only what is new, in batches, remembered so a second run sends nothing again but still says it is alive.
            if (File.Exists(Program.StatePath)) File.Delete(Program.StatePath);
            var bodies = new List<Dictionary<string, object>>();
            Func<string, object, Dictionary<string, object>> send = (route, body) => {
                var d = (Dictionary<string, object>)body;
                bodies.Add(d);
                var n = ((System.Collections.ICollection)d["punches"]).Count;
                var answer = new Dictionary<string, object>();
                answer["new"] = n; answer["unmatched"] = new List<object>();
                return answer;
            };
            var added = Program.RunOnce(Cfg(), 0, new FakeDb(raw), send);
            Check("the first run sends today's punches", added == 2 && bodies.Count == 1 && ((string)bodies[0]["agent"]).EndsWith("(DeviceLogs)"));
            Program.RunOnce(Cfg(), 0, new FakeDb(raw), send);
            Check("a second run sends nothing twice but still calls in", bodies.Count == 2 && ((System.Collections.ICollection)bodies[1]["punches"]).Count == 0);
            var state = State.Load(Program.StatePath);
            Check("what was sent is remembered", state.Recent.Count == 2 && state.Last == now.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture));
            var report = (Dictionary<string, object>)bodies[1]["report"];
            Check("each run reports where it read, the newest punch in the database and this computer's clock",
                  (string)report["source"] == "DeviceLogs" && (string)report["newest_in_db"] == now.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture)
                  && (string)report["error"] == "" && ((string)report["computer_time"]).Length == 19, string.Join(",", report.Select(kv => kv.Key + "=" + kv.Value)));
            File.Delete(Program.StatePath);

            // A machine whose clock runs fast: its punch is not sent, and "last sent" is not moved into the future - or
            // nothing after it would be read again until that time came.
            var fast = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "Employees", Employees() },
                { month, T(new[] { "UserId", "LogDate", "DeviceId", "Direction" }, new object[] { "5", now, 3, "In" }, new object[] { "6", now.AddDays(3), 4, "In" }) },
            };
            bodies.Clear();
            Program.RunOnce(Cfg(), 0, new FakeDb(fast), send);
            var sentCodes = ((System.Collections.IEnumerable)bodies[0]["punches"]).Cast<Dictionary<string, object>>().Select(x => (string)x["employee_code"]).ToList();
            state = State.Load(Program.StatePath);
            Check("a punch dated in the future is not sent", sentCodes.SequenceEqual(new[] { "E-77" }), string.Join(",", sentCodes));
            Check("a punch dated in the future does not move 'last sent' on", state.Last == now.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture), state.Last);
            Check("it is counted in the report", Convert.ToInt32(((Dictionary<string, object>)bodies[0]["report"])["ahead"]) == 1);
            File.Delete(Program.StatePath);

            // A punch a machine uploads late, hours older than the last one sent, is still read: the program reads two days back.
            var late = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "Employees", Employees() },
                { month, T(new[] { "UserId", "LogDate", "DeviceId", "Direction" }, new object[] { "5", now, 3, "In" }) },
            };
            bodies.Clear();
            Program.RunOnce(Cfg(), 0, new FakeDb(late), send);
            late[month].Value.Add(new object[] { "6", now.AddHours(-5), 4, "In" });
            Program.RunOnce(Cfg(), 0, new FakeDb(late), send);
            Check("a punch uploaded late, hours older than the last sent, is still sent", ((System.Collections.ICollection)bodies[1]["punches"]).Count == 1);

            // The Master's "send again from" a day: Y ERP hands it over in an answer, the next run reads from that day and
            // sends everything, already sent or not, and then goes back to sending only what is new.
            var old = now.AddDays(-3).Date.AddHours(9);
            var oldTable = string.Format("DeviceLogs_{0}_{1}", old.Month, old.Year);
            if (!late.ContainsKey(oldTable)) late[oldTable] = T(new[] { "UserId", "LogDate", "DeviceId", "Direction" });
            late[oldTable].Value.Add(new object[] { "5", old, 3, "In" });
            Func<string, object, Dictionary<string, object>> askAgain = (route, body) => {
                var answer = send(route, body); answer["resend_from"] = old.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture); return answer;
            };
            bodies.Clear();
            Program.RunOnce(Cfg(), 0, new FakeDb(late), askAgain);
            state = State.Load(Program.StatePath);
            Check("a 'send again from' in Y ERP's answer is kept for the next run", state.From == old.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture), state.From);
            bodies.Clear();
            Program.RunOnce(Cfg(), 0, new FakeDb(late), send);
            var swept = ((System.Collections.IEnumerable)bodies[0]["punches"]).Cast<Dictionary<string, object>>().Select(x => (string)x["time"]).ToList();
            Check("the next run sends everything from that day, the punches sent before too",
                  swept.Count == 3 && swept.Contains(old.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture)), string.Join(",", swept));
            state = State.Load(Program.StatePath);
            Check("and the request is done with", state.From == "", state.From);
            bodies.Clear();
            Program.RunOnce(Cfg(), 0, new FakeDb(late), send);
            Check("the run after that sends nothing again", ((System.Collections.ICollection)bodies[0]["punches"]).Count == 0);
            File.Delete(Program.StatePath);

            // DeviceLogs tables left from years ago do not hide today's attendance in AttendanceLogs.
            var stale = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "Employees", Employees() },
                { "DeviceLogs_5_2019", T(new[] { "UserId", "LogDate", "DeviceId" }, new object[] { "5", new DateTime(2019, 5, 2, 9, 0, 0), 1 }) },
                { "AttendanceLogs", T(new[] { "EmployeeId", "AttendanceDate", "InTime", "OutTime", "InDeviceId", "OutDeviceId" }, new object[] { 12, today, "09:02", null, 1, null }) },
            };
            got = Attendance.Gather(Cfg(), new FakeDb(stale), today);
            Check("old DeviceLogs tables do not hide today's AttendanceLogs", got.Key == "AttendanceLogs" && got.Value.Count == 1, got.Key);
            Check("the newest punch in the database is read", Attendance.NewestPunch(new FakeDb(stale)) == "2019-05-02 09:00:00");
            Check("the newest day in AttendanceLogs counts too (set-up and check do not call this office stale)",
                  Attendance.NewestAny(new FakeDb(stale)) == today.Date.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture), Attendance.NewestAny(new FakeDb(stale)));
            // Reading AttendanceLogs, the run reports the newest punch it read, not the 2019 raw table's.
            if (File.Exists(Program.StatePath)) File.Delete(Program.StatePath);
            bodies.Clear();
            Program.RunOnce(Cfg(), 0, new FakeDb(stale), send);
            var dailyReport = (Dictionary<string, object>)bodies[0]["report"];
            Check("an AttendanceLogs office is not reported as stale", (string)dailyReport["source"] == "AttendanceLogs"
                  && (string)dailyReport["newest_in_db"] == today.Date.AddHours(9).AddMinutes(2).ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture), (string)dailyReport["newest_in_db"]);
            Check("the report counts today's punches and says whether the attendance software is running",
                  Convert.ToInt32(dailyReport["today"]) == 1 && ((string)dailyReport["software"]).Length > 0 && (int)dailyReport["version"] == 9,
                  dailyReport["today"] + " / " + dailyReport["software"]);
            File.Delete(Program.StatePath);

            // The office's database: punches arrive in this month's table, but a table named for a month still to come (empty)
            // and an old one from 2020 sit beside it. It must not be read as "newest punch 2020".
            var nowT = DateTime.Now;
            var thisMonth = string.Format("DeviceLogs_{0}_{1}", nowT.Month, nowT.Year);
            var later = nowT.AddMonths(3);
            var live = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "DeviceLogs_12_2020", T(new[] { "UserId", "LogDate", "DeviceId" }, new object[] { "5", new DateTime(2020, 12, 27, 8, 32, 0), 1 }) },
                { string.Format("DeviceLogs_{0}_{1}", later.Month, later.Year), T(new[] { "UserId", "LogDate", "DeviceId" }) },
                { thisMonth, T(new[] { "UserId", "LogDate", "DeviceId" }, new object[] { "5", nowT.Date.AddHours(8).AddMinutes(25), 82 },
                               new object[] { "6", nowT.AddYears(5), 82 }) },
            };
            Check("a live database is not read as years old", Attendance.NewestPunch(new FakeDb(live)) == nowT.Date.AddHours(8).AddMinutes(25).ToString(Attendance.TimeFormat), Attendance.NewestPunch(new FakeDb(live)));

            // When the database cannot be read, Y ERP is told why - so its Biometric tab shows it.
            bodies.Clear();
            bool threw = false;
            try { Program.RunOnce(Cfg(), 0, new BrokenDb(), send); }
            catch (Exception) { threw = true; }
            var said = bodies.Count == 1 ? (Dictionary<string, object>)bodies[0]["report"] : null;
            Check("a database that cannot be read is reported to Y ERP", threw && said != null && ((string)said["error"]).Contains("Login failed")
                  && ((string)bodies[0]["agent"]).EndsWith("(not read)"));
            if (File.Exists(Program.StatePath)) File.Delete(Program.StatePath);

            // What to do when Y ERP cannot be reached, in words.
            Check("hints when Y ERP cannot be reached", Erp.Hint(System.Net.WebExceptionStatus.TrustFailure).Contains("date and time")
                  && Erp.Hint(System.Net.WebExceptionStatus.SecureChannelFailure).Contains("TLS 1.2") && Erp.Hint(System.Net.WebExceptionStatus.ConnectFailure).Contains("proxy"));

            // The proxy is kept in config.ini.
            var pc = Cfg();
            pc.Set("yerp", "proxy", "http://10.0.0.1:8080");
            var ppath = Path.Combine(Path.GetTempPath(), "yerp-selftest-" + Guid.NewGuid().ToString("N") + ".ini");
            pc.Write(ppath);
            var pback = Settings.Read(ppath);
            File.Delete(ppath);
            Check("the proxy is kept in config.ini", pback.Get("yerp", "proxy") == "http://10.0.0.1:8080" && Cfg().GetInt("yerp", "overlap_minutes", 0) == 2880);

            // Of several attendance databases the one with the newest punch is taken: an old copy (punches up to 2020) must not
            // win over the one eTimeTrackLite writes to now, whatever their names.
            var dbsFound = new List<string> { "etimetracklite", "etimetracklite1", "empty" };
            var newestBy = new Dictionary<string, string> { { "etimetracklite", "2020-12-27 08:32:00" }, { "etimetracklite1", "2026-12-07 09:15:00" }, { "empty", "" } };
            string newestFound;
            Check("the database with the newest punch is taken", Setup.Freshest(dbsFound, newestBy, out newestFound) == "etimetracklite1" && newestFound == "2026-12-07 09:15:00");
            Check("one database with no punches is still taken", Setup.Freshest(new List<string> { "x" }, new Dictionary<string, string> { { "x", "" } }, out newestFound) == "x" && newestFound == "");
            Check("no database: none taken", Setup.Freshest(new List<string>(), newestBy, out newestFound) == null);
            Check("a punch from 2020 is stale, today's is not", Setup.Stale("2020-12-27 08:32:00") && !Setup.Stale(DateTime.Now.ToString(Attendance.TimeFormat)) && Setup.Stale(""));
            Check("age in words", Setup.Age("2020-12-27 08:32:00").StartsWith("27 Dec 2020 08:32 (") && Setup.Age("") == "no punches");
            Check("a database error says what to do", Program.Explain(new ApplicationException("Cannot open database \"etimetracklite\" requested by the login.")).Contains("SETUP.bat as administrator"));

            // Updating itself: a version is the same whatever the line ends, and differs when the program does.
            var lf = "class A {}\nclass B {}\n";
            Check("a version does not depend on line ends", Updater.VersionOf(lf) == Updater.VersionOf(lf.Replace("\n", "\r\n")) && Updater.VersionOf(lf).Length == 16);
            Check("a changed program has another version", Updater.VersionOf(lf) != Updater.VersionOf(lf + "// fix\n"));
            Check("a run says who it ran as and which program it is", bodies.Count > 0 && ((Dictionary<string, object>)bodies[bodies.Count - 1]["report"]).ContainsKey("account")
                  && ((Dictionary<string, object>)bodies[bodies.Count - 1]["report"]).ContainsKey("program"));

            Console.WriteLine(string.Format("{0} passed, {1} failed", passed, failed));
            return failed == 0 ? 0 : 1;
        }
    }
}
