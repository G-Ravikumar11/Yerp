// Y ERP biometric sync: reads new punches from the eSSL eTimeTrackLite database and sends them to Y ERP.
//
// It runs on the office computer that can reach the attendance system's SQL Server, and only READS that database.
// It needs nothing but Windows: SETUP.bat compiles this file with the C# compiler that comes with the .NET Framework
// (Windows 8 and later have it; Windows 7 SP1 has it once .NET Framework 4.5 or newer is installed), talks to SQL Server
// through .NET's own SqlClient - no ODBC driver - and to Y ERP over TLS 1.2. 32- and 64-bit alike.
//
//     YerpBiometric.exe --setup         guided set-up: finds the database, gives the sync read-only access, sends the
//                                       first punches and starts the every-minute task (SETUP.bat runs this)
//     YerpBiometric.exe --check         look at the database and the key, send nothing
//     YerpBiometric.exe --once          send what is new, then stop    (what the Windows scheduled task runs)
//     YerpBiometric.exe                 keep running, sending every `every_seconds`
//     YerpBiometric.exe --backfill 30   also send the last 30 days
//
// Settings are in config.ini beside the program. What has been sent is remembered in state.json, so a restart sends
// nothing twice - and Y ERP ignores a punch it already has.
//
// Written for the C# 5 compiler that Windows carries (no string interpolation, no ?. and the like).
using System;
using System.Collections.Generic;
using System.Data.SqlClient;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace YerpBiometric
{
    // --- settings -----------------------------------------------------------------------------------------------------

    /// <summary>config.ini: [yerp] and [database], "key = value", ";" or "#" starting a note.</summary>
    public class Settings
    {
        public readonly Dictionary<string, Dictionary<string, string>> Sections = new Dictionary<string, Dictionary<string, string>>();

        static readonly string[][] Defaults = {
            new[] { "yerp", "url", "" }, new[] { "yerp", "api_key", "" }, new[] { "yerp", "every_seconds", "60" },
            new[] { "yerp", "overlap_minutes", "2880" }, new[] { "yerp", "proxy", "" },
            new[] { "database", "server", "" }, new[] { "database", "name", "etimetracklite" }, new[] { "database", "user", "" },
            new[] { "database", "password", "" }, new[] { "database", "source", "auto" }, new[] { "database", "send", "code" },
            new[] { "machines", "read", "auto" }, new[] { "machines", "every_minutes", "5" },
        };

        public static Settings Read(string path)
        {
            var s = new Settings();
            if (File.Exists(path))
            {
                string section = "";
                foreach (var raw in File.ReadAllLines(path, Encoding.UTF8))
                {
                    var line = raw.Trim();
                    if (line.Length == 0 || line.StartsWith(";") || line.StartsWith("#")) continue;
                    if (line.StartsWith("[") && line.EndsWith("]")) { section = line.Substring(1, line.Length - 2).Trim().ToLowerInvariant(); continue; }
                    int eq = line.IndexOf('=');
                    if (eq < 0 || section.Length == 0) continue;
                    s.Set(section, line.Substring(0, eq).Trim().ToLowerInvariant(), line.Substring(eq + 1).Trim());
                }
            }
            foreach (var d in Defaults)
                if (s.Get(d[0], d[1], null) == null) s.Set(d[0], d[1], d[2]);
            return s;
        }

        public string Get(string section, string key, string fallback = "")
        {
            Dictionary<string, string> sec;
            string v;
            if (Sections.TryGetValue(section, out sec) && sec.TryGetValue(key, out v)) return v;
            return fallback;
        }

        public void Set(string section, string key, string value)
        {
            Dictionary<string, string> sec;
            if (!Sections.TryGetValue(section, out sec)) { sec = new Dictionary<string, string>(); Sections[section] = sec; }
            sec[key] = value ?? "";
        }

        public int GetInt(string section, string key, int fallback)
        {
            int n;
            return int.TryParse(Get(section, key), out n) ? n : fallback;
        }

        /// <summary>Written whole, with a note at the top: it holds only what the set-up asked.</summary>
        public void Write(string path)
        {
            var b = new StringBuilder();
            b.Append("; Settings for the Y ERP biometric sync. Made by the set-up; safe to edit by hand.\r\n");
            b.Append("; This file holds a key (and a password if a SQL login is used): keep the folder where only administrators can open it.\r\n\r\n");
            b.Append("[yerp]\r\n");
            foreach (var k in new[] { "url", "api_key", "every_seconds", "overlap_minutes" }) b.Append(k + " = " + Get("yerp", k) + "\r\n");
            b.Append("; The office's web proxy, if it has one: the every-minute task does not see the one Windows keeps for people.\r\n");
            b.Append("proxy = " + Get("yerp", "proxy") + "\r\n");
            b.Append("\r\n[database]\r\n");
            b.Append("; user empty = sign in to SQL Server as the Windows account the sync runs as (the every-minute task runs as SYSTEM).\r\n");
            foreach (var k in new[] { "server", "name", "user", "password" }) b.Append(k + " = " + Get("database", k) + "\r\n");
            b.Append("; auto = the machines' raw logs when they exist, else the daily table.  Or force: devicelogs / attendancelogs\r\n");
            b.Append("source = " + Get("database", "source") + "\r\n");
            b.Append("; code = send each person's HR employee code.  device = send the number enrolled on the machine.\r\n");
            b.Append("send = " + Get("database", "send") + "\r\n");
            b.Append("\r\n[machines]\r\n");
            b.Append("; auto = read the machines directly (only reads) when eTimeTrackLite is closed or has saved nothing for 20 minutes.\r\n");
            b.Append("; always = every few minutes whatever eTimeTrackLite does.  off = never; only eTimeTrackLite's database is read.\r\n");
            b.Append("read = " + Get("machines", "read") + "\r\n");
            b.Append("every_minutes = " + Get("machines", "every_minutes") + "\r\n");
            File.WriteAllText(path, b.ToString(), new UTF8Encoding(false));
        }
    }

    // --- the database ---------------------------------------------------------------------------------------------------

    /// <summary>What the program asks of the attendance database: a query with @p0, @p1 ... and its rows. A fake stands in
    /// for SQL Server in the tests.</summary>
    public interface IDb
    {
        List<object[]> Query(string sql, params object[] args);
    }

    public class SqlDb : IDb, IDisposable
    {
        readonly SqlConnection conn;

        public SqlDb(string server, string database, string user, string password, int timeoutSeconds = 15)
        {
            var b = new SqlConnectionStringBuilder();
            b.DataSource = string.IsNullOrEmpty(server) ? "localhost" : server;
            b.InitialCatalog = string.IsNullOrEmpty(database) ? "master" : database;
            b.ConnectTimeout = timeoutSeconds;
            b.ApplicationName = "Y ERP biometric sync";
            if (string.IsNullOrEmpty(user)) b.IntegratedSecurity = true;     // the Windows account the program runs as
            else { b.UserID = user; b.Password = password ?? ""; }
            conn = new SqlConnection(b.ConnectionString);
            conn.Open();
        }

        public List<object[]> Query(string sql, params object[] args)
        {
            using (var cmd = conn.CreateCommand())
            {
                cmd.CommandText = sql;
                cmd.CommandTimeout = 120;
                for (int i = 0; i < args.Length; i++) cmd.Parameters.AddWithValue("@p" + i, args[i] ?? DBNull.Value);
                var rows = new List<object[]>();
                using (var r = cmd.ExecuteReader())
                {
                    do
                    {
                        while (r.Read())
                        {
                            var row = new object[r.FieldCount];
                            r.GetValues(row);
                            for (int c = 0; c < row.Length; c++) if (row[c] is DBNull) row[c] = null;
                            rows.Add(row);
                        }
                    } while (r.NextResult());
                }
                return rows;
            }
        }

        public void Execute(string sql)
        {
            using (var cmd = conn.CreateCommand()) { cmd.CommandText = sql; cmd.CommandTimeout = 60; cmd.ExecuteNonQuery(); }
        }

        /// <summary>Moves this connection to another database on the same server.</summary>
        public void Use(string database) { conn.ChangeDatabase(database); }

        public void Dispose() { conn.Dispose(); }
    }

    public class Punch
    {
        public string Code, Name, Time, Device, Direction;
        public string Number = "";        // the person's number on the machine, sent beside the code: Y ERP matches either
        public string Key { get { return Code + "|" + Number + "|" + Time + "|" + Device; } }

        public Dictionary<string, object> ToJson()
        {
            var d = new Dictionary<string, object>();
            d["employee_code"] = Code; d["employee_name"] = Name; d["time"] = Time; d["device"] = Device; d["direction"] = Direction;
            d["device_number"] = Number;
            return d;
        }
    }

    /// <summary>Reading eTimeTrackLite's tables. Column names are looked up rather than assumed: versions differ.</summary>
    public static class Attendance
    {
        public const string TimeFormat = "yyyy-MM-dd HH:mm:ss";

        public static Dictionary<string, string> Columns(IDb db, string table)
        {
            var cols = new Dictionary<string, string>();
            foreach (var r in db.Query("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = @p0", table))
                cols[Str(r[0]).ToLowerInvariant()] = Str(r[0]);
            return cols;
        }

        public static List<string> TablesLike(IDb db, string pattern)
        {
            return db.Query("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME LIKE @p0", pattern).Select(r => Str(r[0])).ToList();
        }

        public static string Pick(Dictionary<string, string> cols, params string[] names)
        {
            foreach (var n in names)
            {
                string actual;
                if (cols.TryGetValue(n.ToLowerInvariant(), out actual)) return actual;
            }
            return null;
        }

        public static string Str(object v) { return v == null ? "" : Convert.ToString(v, CultureInfo.InvariantCulture).Trim(); }

        static string Q(string name) { return "[" + name.Replace("]", "]]") + "]"; }

        /// <summary>One person in eTimeTrackLite: the code HR gave (EmployeeCode), the number enrolled on the machine
        /// (EmployeeCodeInDevice) and the name.</summary>
        public class Person { public string Code = "", Number = "", Name = ""; }

        /// <summary>A code that names nobody: empty, or noughts only - what eTimeTrackLite shows where no code was filled
        /// in, and which many people can share.</summary>
        public static bool NoCode(string code) { return (code ?? "").Trim().TrimStart('0').Length == 0; }

        /// <summary>From the Employees table, everybody - with or without a code - by eTimeTrackLite's own EmployeeId (what
        /// a daily row calls the person) and by the number on the machine (what a raw punch calls them).</summary>
        public static void People(IDb db, out Dictionary<string, Person> byId, out Dictionary<string, Person> byNumber)
        {
            byId = new Dictionary<string, Person>(); byNumber = new Dictionary<string, Person>();
            var cols = Columns(db, "Employees");
            string eid = Pick(cols, "EmployeeId"), code = Pick(cols, "EmployeeCode"), inDevice = Pick(cols, "EmployeeCodeInDevice");
            string name = Pick(cols, "EmployeeName", "FullName", "Name");
            if (code == null && inDevice == null) return;
            var sql = string.Format("SELECT {0}, {1}, {2}, {3} FROM Employees", eid == null ? "NULL" : Q(eid), code == null ? "NULL" : Q(code),
                                    inDevice == null ? "NULL" : Q(inDevice), name == null ? "NULL" : Q(name));
            foreach (var r in db.Query(sql))
            {
                var p = new Person { Code = Str(r[1]), Number = Str(r[2]) };
                var n = string.Join(" ", Str(r[3]).Split((char[])null, StringSplitOptions.RemoveEmptyEntries));
                p.Name = n.Length > 100 ? n.Substring(0, 100) : n;
                if (NoCode(p.Code) && p.Number.Length == 0) continue;
                if (r[0] != null && Str(r[0]).Length > 0) byId[Str(r[0])] = p;
                if (p.Number.Length > 0) byNumber[p.Number] = p;
            }
        }

        /// <summary>A DeviceLogs_month_year table's place in time (year * 100 + month); 0 for a name not in that form.</summary>
        public static int MonthOrder(string table)
        {
            var parts = (table ?? "").Split('_');
            int month, year;
            if (parts.Length == 3 && int.TryParse(parts[1], out month) && int.TryParse(parts[2], out year)) return year * 100 + month;
            return 0;
        }

        public static List<string> MonthTables(DateTime since, DateTime until)
        {
            var output = new List<string>();
            for (var d = new DateTime(since.Year, since.Month, 1); d <= until; d = d.AddMonths(1))
                output.Add(string.Format("DeviceLogs_{0}_{1}", d.Month, d.Year));
            return output;
        }

        /// <summary>Every punch since `since` from the monthly DeviceLogs_month_year tables - the machines' own log.</summary>
        public static List<Punch> RawPunches(IDb db, DateTime since, Dictionary<string, Person> byNumber, string use)
        {
            var output = new List<Punch>();
            var have = new Dictionary<string, string>();
            foreach (var t in TablesLike(db, "DeviceLogs[_]%")) have[t.ToLowerInvariant()] = t;
            foreach (var wanted in MonthTables(since, DateTime.Now))
            {
                string table;
                if (!have.TryGetValue(wanted.ToLowerInvariant(), out table)) continue;
                var cols = Columns(db, table);
                string user = Pick(cols, "UserId", "EmployeeCode"), when = Pick(cols, "LogDate", "PunchTime");
                string device = Pick(cols, "DeviceId"), way = Pick(cols, "Direction", "AttDirection", "C1");
                if (user == null || when == null) { Log.Warn(table + " has no UserId/LogDate columns; skipped"); continue; }
                var sql = string.Format("SELECT {0}, {1}, {2}, {3} FROM {4} WHERE {1} > @p0 ORDER BY {1}", Q(user), Q(when),
                                        device == null ? "NULL" : Q(device), way == null ? "NULL" : Q(way), Q(table));
                foreach (var r in db.Query(sql, since))
                {
                    var u = Str(r[0]);
                    if (u.Length == 0 || !(r[1] is DateTime)) continue;
                    Person who;
                    byNumber.TryGetValue(u, out who);
                    var hr = who != null && !NoCode(who.Code) ? who.Code : u;     // no code in eTimeTrackLite: the machine's number
                    output.Add(new Punch {
                        Code = use == "code" ? hr : u, Number = u,
                        Name = who != null ? who.Name : "",
                        Time = ((DateTime)r[1]).ToString(TimeFormat, CultureInfo.InvariantCulture),
                        Device = Str(r[2]), Direction = Str(r[3]).ToLowerInvariant(),
                    });
                }
            }
            return output;
        }

        /// <summary>From AttendanceLogs - one row a person a day with the day's first in and last out - where there are no raw logs.</summary>
        public static List<Punch> DailyPunches(IDb db, DateTime since, Dictionary<string, Person> byId, string use = "code")
        {
            var cols = Columns(db, "AttendanceLogs");
            string day = Pick(cols, "AttendanceDate"), emp = Pick(cols, "EmployeeId"), tIn = Pick(cols, "InTime"), tOut = Pick(cols, "OutTime");
            string dIn = Pick(cols, "InDeviceId"), dOut = Pick(cols, "OutDeviceId");
            if (day == null || emp == null || tIn == null)
                throw new ApplicationException("AttendanceLogs does not have the columns expected (AttendanceDate, EmployeeId, InTime). Run run_check.bat and send what it shows.");
            var sql = string.Format("SELECT {0}, {1}, {2}, {3}, {4}, {5} FROM AttendanceLogs WHERE {1} >= @p0", Q(emp), Q(day), Q(tIn),
                                    tOut == null ? "NULL" : Q(tOut), dIn == null ? "NULL" : Q(dIn), dOut == null ? "NULL" : Q(dOut));
            var output = new List<Punch>();
            foreach (var r in db.Query(sql, since.Date))
            {
                Person who;
                byId.TryGetValue(Str(r[0]), out who);
                // The code HR gave; with none (or "0", which many share), the number on the machine names the person; with
                // neither, eTimeTrackLite's own id, so the punch shows in Y ERP as somebody to match.
                string number = who != null ? who.Number : "", code;
                if (who != null && !NoCode(who.Code) && use != "device") code = who.Code;
                else code = number.Length > 0 ? number : Str(r[0]);
                var on = r[1] is DateTime ? (DateTime)r[1] : DateTime.MinValue;
                foreach (var side in new[] { new { Raw = r[2], Device = r[4], Way = "in" }, new { Raw = r[3], Device = r[5], Way = "out" } })
                {
                    var when = Clock(on, side.Raw);
                    if (when == null) continue;
                    output.Add(new Punch { Code = code, Number = number, Name = who != null ? who.Name : "", Time = when, Device = Str(side.Device), Direction = side.Way });
                }
            }
            return output;
        }

        static readonly string[] DateTimeFormats = { "yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm", "yyyy-MM-ddTHH:mm:ss", "dd-MM-yyyy HH:mm:ss",
                                                     "dd/MM/yyyy HH:mm:ss", "M/d/yyyy h:mm:ss tt", "MM/dd/yyyy hh:mm:ss tt" };
        static readonly string[] TimeFormats = { "HH:mm:ss", "H:mm:ss", "HH:mm", "H:mm", "h:mm tt", "hh:mm tt" };

        /// <summary>AttendanceLogs keeps InTime as a time ("09:02"), a whole date and time, or a real datetime, and
        /// "1900-01-01..." for none.</summary>
        public static string Clock(DateTime day, object raw)
        {
            if (raw == null) return null;
            if (raw is DateTime)
            {
                var t = (DateTime)raw;
                if (t.Year <= 1900) return null;
                return t.ToString(TimeFormat, CultureInfo.InvariantCulture);
            }
            if (raw is TimeSpan)
            {
                if (day == DateTime.MinValue) return null;
                return day.Date.Add((TimeSpan)raw).ToString(TimeFormat, CultureInfo.InvariantCulture);
            }
            var s = Str(raw);
            if (s.Length == 0 || s.StartsWith("1900") || s == "00:00" || s == "00:00:00" || s == "--:--") return null;
            DateTime parsed;
            var head = s.Length > 22 ? s.Substring(0, 22).Trim() : s;
            if (DateTime.TryParseExact(head, DateTimeFormats, CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed))
                return parsed.ToString(TimeFormat, CultureInfo.InvariantCulture);
            if (day != DateTime.MinValue && DateTime.TryParseExact(s, TimeFormats, CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed))
                return day.Date.Add(parsed.TimeOfDay).ToString(TimeFormat, CultureInfo.InvariantCulture);
            return null;
        }

        /// <summary>When the machines' punches last reached this database, "" when none is found. Long ago means the
        /// attendance software is not downloading from the machines. This month's table and the two before are read first,
        /// by the name the program reads punches from, and only then older ones: a table named for a month still to come,
        /// or one whose name does not sort as expected, must not make a live database look years old. A time more than a
        /// day ahead (a machine whose clock was wrong) is not counted.</summary>
        public static string NewestPunch(IDb db)
        {
            try
            {
                var have = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var t in TablesLike(db, "DeviceLogs[_]%")) have[t] = t;
                var now = DateTime.Now;
                var limit = now.AddDays(1);
                var current = now.Year * 100 + now.Month;
                var order = MonthTables(now.AddMonths(-2), now).AsEnumerable().Reverse().Where(have.ContainsKey).Select(n => have[n]).ToList();
                order.AddRange(have.Values.Where(t => MonthOrder(t) > 0 && MonthOrder(t) <= current && !order.Contains(t))
                                          .OrderByDescending(MonthOrder).Take(3));
                foreach (var t in order)
                {
                    var col = Pick(Columns(db, t), "LogDate", "PunchTime", "LogTime");
                    if (col == null) continue;
                    var rows = db.Query("SELECT MAX(" + Q(col) + ") FROM " + Q(t) + " WHERE " + Q(col) + " <= @p0", limit);
                    if (rows.Count > 0 && rows[0][0] is DateTime) return ((DateTime)rows[0][0]).ToString(TimeFormat, CultureInfo.InvariantCulture);
                }
            }
            catch (Exception) { }
            return "";
        }

        /// <summary>What the database looks like to this account when a run reads nothing from AttendanceLogs: who it signed
        /// in as and in which language (a login's language changes how SQL Server reads a date kept as text), the date
        /// column's type, how many rows it sees since `since`, the newest date and a sample in-time. Sent to Y ERP, so why a
        /// run reads nothing can be seen there without anybody at the office.</summary>
        public static string Diagnose(IDb db, DateTime since)
        {
            var parts = new List<string>();
            try
            {
                var r = db.Query("SELECT SUSER_SNAME(), @@LANGUAGE, DB_NAME()")[0];
                parts.Add("signed in as " + Str(r[0]) + ", language " + Str(r[1]) + ", database " + Str(r[2]));
            }
            catch (Exception exc) { parts.Add("who: " + Program.Short(exc)); }
            Dictionary<string, string> cols;
            try { cols = Columns(db, "AttendanceLogs"); } catch (Exception exc) { parts.Add("columns: " + Program.Short(exc)); return string.Join("; ", parts); }
            string day = Pick(cols, "AttendanceDate"), tIn = Pick(cols, "InTime");
            if (day == null) { parts.Add("AttendanceLogs has no AttendanceDate (" + cols.Count + " columns seen)"); return string.Join("; ", parts); }
            try
            {
                foreach (var r in db.Query("SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'AttendanceLogs' AND COLUMN_NAME IN (@p0, @p1)", day, tIn ?? day))
                    parts.Add(Str(r[0]) + " " + Str(r[1]));
            }
            catch (Exception exc) { parts.Add("types: " + Program.Short(exc)); }
            try { parts.Add("rows since " + since.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) + ": " + Str(db.Query("SELECT COUNT(*) FROM AttendanceLogs WHERE " + Q(day) + " >= @p0", since.Date)[0][0])); }
            catch (Exception exc) { parts.Add("rows: " + Program.Short(exc)); }
            try { parts.Add("all rows: " + Str(db.Query("SELECT COUNT(*) FROM AttendanceLogs")[0][0])); }
            catch (Exception exc) { parts.Add("all rows: " + Program.Short(exc)); }
            try { parts.Add("newest date: " + Str(db.Query("SELECT CONVERT(nvarchar(30), MAX(" + Q(day) + "), 120) FROM AttendanceLogs")[0][0])); }
            catch (Exception exc) { parts.Add("newest: " + Program.Short(exc)); }
            if (tIn != null)
            {
                try
                {
                    var rows = db.Query("SELECT TOP 1 CONVERT(nvarchar(30), " + Q(day) + ", 120), CONVERT(nvarchar(40), " + Q(tIn) + ") FROM AttendanceLogs WHERE " + Q(tIn) + " IS NOT NULL ORDER BY " + Q(day) + " DESC");
                    if (rows.Count > 0) parts.Add("latest row: " + Str(rows[0][0]) + " in " + Str(rows[0][1]));
                }
                catch (Exception exc) { parts.Add("sample: " + Program.Short(exc)); }
            }
            return string.Join("; ", parts);
        }

        /// <summary>The newest punch in the database whichever table eTimeTrackLite fills: the raw DeviceLogs, or the daily
        /// AttendanceLogs (its newest day up to now; an office can have stopped filling DeviceLogs years ago). "" when none.</summary>
        public static string NewestAny(IDb db)
        {
            var best = NewestPunch(db);
            try
            {
                var day = Pick(Columns(db, "AttendanceLogs"), "AttendanceDate");
                if (day != null)
                {
                    var rows = db.Query("SELECT MAX(" + Q(day) + ") FROM " + Q("AttendanceLogs") + " WHERE " + Q(day) + " <= @p0", DateTime.Now);
                    if (rows.Count > 0 && rows[0][0] is DateTime)
                    {
                        var d = ((DateTime)rows[0][0]).ToString(TimeFormat, CultureInfo.InvariantCulture);
                        if (string.CompareOrdinal(d, best) > 0) best = d;
                    }
                }
            }
            catch (Exception) { }
            return best;
        }

        /// <summary>The raw logs are used when a month table near the time being read exists (this month or the one before):
        /// DeviceLogs tables left from years ago must not hide today's attendance in AttendanceLogs.</summary>
        public static bool RecentRawLogs(IDb db, DateTime since)
        {
            var have = new HashSet<string>(TablesLike(db, "DeviceLogs[_]%").Select(t => t.ToLowerInvariant()));
            var from = since < DateTime.Now.AddDays(-35) ? since : DateTime.Now.AddDays(-35);
            return MonthTables(from, DateTime.Now).Any(t => have.Contains(t.ToLowerInvariant()));
        }

        /// <summary>(where the punches were read from, the punches since `since`).</summary>
        public static KeyValuePair<string, List<Punch>> Gather(Settings cfg, IDb db, DateTime since)
        {
            Dictionary<string, Person> byId, byNumber;
            People(db, out byId, out byNumber);
            var source = cfg.Get("database", "source", "auto").ToLowerInvariant();
            var use = cfg.Get("database", "send", "code").ToLowerInvariant();         // code = the HR employee code; device = the number on the machine
            var hasRaw = RecentRawLogs(db, since);
            if (source == "devicelogs" || (source == "auto" && hasRaw))
                return new KeyValuePair<string, List<Punch>>("DeviceLogs", RawPunches(db, since, byNumber, use));
            return new KeyValuePair<string, List<Punch>>("AttendanceLogs", DailyPunches(db, since, byId, use));
        }
    }

    // --- the machines themselves ----------------------------------------------------------------------------------------

    /// <summary>A machine as eTimeTrackLite lists it in its Devices table.</summary>
    public class Machine
    {
        public string Id = "", Name = "", Address = "", Kind = "", Direction = "", Serial = "", LastPing = "";
        public int Port = 4370;
        public int Key;          // the machine's comm key (password for the connection); 0 for none
        public string Label { get { return (Name.Length > 0 ? Name : "machine") + " (" + Id + ")" + (Address.Length > 0 ? " " + Address : ""); } }
    }

    /// <summary>One punch as a machine keeps it: the person's number on that machine, and when.</summary>
    public class MachineLog { public string User = ""; public DateTime Time; }

    /// <summary>ZKTeco's machine protocol (eSSL machines are ZKTeco inside), as eTimeTrackLite itself uses it: over the network
    /// on port 4370, by TCP, or UDP for older machines. It only READS the punch log. It never clears it, never sets the
    /// clock, the users or anything else, and never switches the machine off while reading - so whatever happens here, the
    /// machine is left as it was and eTimeTrackLite still finds every punch on it.</summary>
    public class ZkClient : IDisposable
    {
        public const int CONNECT = 1000, EXIT = 1001, AUTH = 1102, ACK_OK = 2000, ACK_UNAUTH = 2005, PREPARE_DATA = 1500, DATA = 1501,
                         FREE_DATA = 1502, PREPARE_BUFFER = 1503, READ_BUFFER = 1504, GET_FREE_SIZES = 50, ATTLOG_RRQ = 13,
                         USERTEMP_RRQ = 9, FCT_USER = 5;
        const int USHRT_MAX = 65535;
        TcpClient tcp; NetworkStream stream; UdpClient udp;
        int session, reply = USHRT_MAX - 1;
        /// <summary>However slowly a machine answers, one reading of it ends by then (Environment.TickCount).</summary>
        int deadline = Environment.TickCount + 180000;
        public bool ByTcp { get { return tcp != null; } }

        public class Reply { public int Code, Session, ReplyId; public byte[] Data; }

        /// <summary>Connects (TCP, then UDP) and signs in with the comm key when the machine asks for it.</summary>
        public static ZkClient Open(string host, int port, int key, int timeoutMs)
        {
            Exception first;
            var z = new ZkClient();
            try
            {
                z.tcp = new TcpClient();
                var wait = z.tcp.BeginConnect(host, port, null, null);
                if (!wait.AsyncWaitHandle.WaitOne(timeoutMs)) throw new TimeoutException("no answer on port " + port);
                z.tcp.EndConnect(wait);
                z.tcp.ReceiveTimeout = z.tcp.SendTimeout = Math.Max(timeoutMs, 8000);
                z.stream = z.tcp.GetStream();
                z.SignIn(key);
                return z;
            }
            catch (Exception exc) { first = exc; z.Dispose(); }
            if (first is ApplicationException) throw first;              // it answered, and said no: UDP would say the same
            z = new ZkClient();
            try
            {
                z.udp = new UdpClient();
                z.udp.Client.ReceiveTimeout = timeoutMs;
                z.udp.Connect(host, port);
                z.SignIn(key);
                return z;
            }
            catch (Exception) { z.Dispose(); }
            throw first;
        }

        void SignIn(int key)
        {
            var r = Command(CONNECT, new byte[0]);
            session = r.Session;
            if (r.Code == ACK_UNAUTH) r = Command(AUTH, CommKey(key, session));
            if (r.Code == ACK_UNAUTH) throw new ApplicationException("it refused the comm key (the one eTimeTrackLite has for it is " + (key == 0 ? "none" : "set") + ")");
            if (r.Code != ACK_OK) throw new ApplicationException("it did not accept the connection (answer " + r.Code + ")");
        }

        /// <summary>Every punch the machine holds, oldest first.</summary>
        public List<MachineLog> ReadLogs()
        {
            deadline = Environment.TickCount + 180000;
            int records = -1, users = -1;
            var sizes = Command(GET_FREE_SIZES, new byte[0]);
            if (sizes.Code == ACK_OK && sizes.Data.Length >= 36) { users = Get32(sizes.Data, 16); records = Get32(sizes.Data, 32); }
            if (records == 0) return new List<MachineLog>();
            var body = Body(ReadBuffer(ATTLOG_RRQ, 0));
            if (body.Length == 0) return new List<MachineLog>();
            // Bytes a punch: the whole log over the count of punches, as the machine's own software works it out.
            int size = records > 0 ? body.Length / records : 0;
            if (size == 0) size = body.Length % 40 == 0 ? 40 : body.Length % 16 == 0 ? 16 : body.Length % 8 == 0 ? 8 : 0;
            // The oldest machines keep their internal number on a punch; their user list turns it into the person's number.
            var numbers = size == 8 ? Users(users) : null;
            return Parse(body, size, numbers);
        }

        /// <summary>A buffer as the machine hands it over: its length in the first four bytes, then that many bytes.</summary>
        static byte[] Body(byte[] all)
        {
            if (all.Length < 4) return new byte[0];
            var total = Math.Max(0, Math.Min(Get32(all, 0), all.Length - 4));
            var body = new byte[total];
            Buffer.BlockCopy(all, 4, body, 0, total);
            return body;
        }

        /// <summary>The machine's internal number for each person (uid) to the number they punch with (user id), from its
        /// user list: 28 bytes a person on older machines, 72 on most, 120 on some.</summary>
        public Dictionary<int, string> Users(int count)
        {
            var output = new Dictionary<int, string>();
            if (count <= 0) return output;
            var body = Body(ReadBuffer(USERTEMP_RRQ, FCT_USER));
            if (body.Length == 0) return output;
            int size = body.Length % count == 0 ? body.Length / count : 72;
            if (size != 28 && size != 120) size = 72;
            for (int i = 0; i + size <= body.Length; i += size)
            {
                var uid = Get16(body, i);
                string user = size == 28 ? ((uint)Get32(body, i + 24)).ToString(CultureInfo.InvariantCulture)
                            : Text(body, i + (size == 120 ? 96 : 48), 24);
                if (user.Length > 0) output[uid] = user;
            }
            return output;
        }

        static string Text(byte[] b, int at, int n) { return Encoding.ASCII.GetString(b, at, n).Split('\0')[0].Trim(); }

        /// <summary>The punch log as the machine hands it over: in one answer, or in chunks it is asked for one by one.</summary>
        byte[] ReadBuffer(int what, int fct)
        {
            var ask = new byte[11];
            ask[0] = 1; Put16(ask, 1, what); Put32(ask, 3, fct);
            var r = Command(PREPARE_BUFFER, ask);
            if (r.Code == DATA) return r.Data;
            if (r.Code == ACK_OK && r.Data.Length >= 5 && Get32(r.Data, 1) == 0) return new byte[0];
            if (r.Code != ACK_OK || r.Data.Length < 5) throw new ApplicationException("it would not hand over its punch log (answer " + r.Code + ")");
            var size = Get32(r.Data, 1);
            var max = ByTcp ? 0xFFC0 : 16 * 1024;
            var output = new MemoryStream();
            for (int start = 0; start < size; start += max)
            {
                var part = ReadChunk(start, Math.Min(max, size - start));
                output.Write(part, 0, part.Length);
            }
            try { Command(FREE_DATA, new byte[0]); } catch (Exception) { }
            return output.ToArray();
        }

        byte[] ReadChunk(int start, int size)
        {
            var ask = new byte[8];
            Put32(ask, 0, start); Put32(ask, 4, size);
            var r = Command(READ_BUFFER, ask);
            if (r.Code == DATA) return r.Data;
            if (r.Code != PREPARE_DATA) throw new ApplicationException("unexpected answer " + r.Code + " while reading its punch log");
            var output = new MemoryStream();
            while (true)
            {
                var d = Receive();
                if (d.Code == DATA) { output.Write(d.Data, 0, d.Data.Length); continue; }
                if (d.Code == ACK_OK) break;
                throw new ApplicationException("unexpected answer " + d.Code + " while reading its punch log");
            }
            return output.ToArray();
        }

        /// <summary>The punch records, read as the machine's own software reads them: 40 bytes or more each on today's
        /// machines (the number as text; a record longer than 40 is stepped over whole, and the 9 bytes "\xff255\0\0\0\0\0"
        /// some firmware puts first are skipped), 16 on some (the number as a number), 8 on the oldest (their internal
        /// number, turned into the person's by `numbers`).</summary>
        public static List<MachineLog> Parse(byte[] body, int size, Dictionary<int, string> numbers = null)
        {
            var output = new List<MachineLog>();
            if (size <= 0) throw new ApplicationException("its punch log could not be made sense of (" + body.Length + " bytes)");
            var filler = new byte[] { 0xFF, (byte)'2', (byte)'5', (byte)'5', 0, 0, 0, 0, 0 };        // 9 bytes
            int i = 0;
            while (true)
            {
                string user; uint stamp;
                if (size == 8)
                {
                    if (i + 8 > body.Length) break;
                    var uid = Get16(body, i);
                    if (numbers == null || !numbers.TryGetValue(uid, out user)) user = uid.ToString(CultureInfo.InvariantCulture);
                    stamp = (uint)Get32(body, i + 3);
                    i += 8;
                }
                else if (size == 16)
                {
                    if (i + 16 > body.Length) break;
                    user = ((uint)Get32(body, i)).ToString(CultureInfo.InvariantCulture); stamp = (uint)Get32(body, i + 4);
                    i += 16;
                }
                else
                {
                    if (i + 40 > body.Length) break;
                    if (i + filler.Length <= body.Length && body.Skip(i).Take(filler.Length).SequenceEqual(filler)) i += filler.Length;
                    if (i + 40 > body.Length) break;
                    user = Text(body, i + 2, 24); stamp = (uint)Get32(body, i + 27);
                    i += Math.Max(size, 40);
                }
                DateTime when;
                if (user.Length == 0 || !Decode(stamp, out when)) continue;
                output.Add(new MachineLog { User = user, Time = when });
            }
            return output;
        }

        /// <summary>A machine's time: seconds counted in months of 31 days and years of 12 such months from 2000.</summary>
        public static bool Decode(uint t, out DateTime when)
        {
            int second = (int)(t % 60); t /= 60;
            int minute = (int)(t % 60); t /= 60;
            int hour = (int)(t % 24); t /= 24;
            int day = (int)(t % 31) + 1; t /= 31;
            int month = (int)(t % 12) + 1; t /= 12;
            int year = (int)t + 2000;
            when = DateTime.MinValue;
            if (year > 2099 || day > DateTime.DaysInMonth(year, month)) return false;
            when = new DateTime(year, month, day, hour, minute, second);
            return true;
        }

        public static uint Encode(DateTime t)
        {
            return (uint)((((t.Year % 100) * 12 * 31 + (t.Month - 1) * 31 + t.Day - 1) * 86400) + (t.Hour * 60 + t.Minute) * 60 + t.Second);
        }

        /// <summary>A packet: command, checksum, session, reply number, data. The checksum is taken with the reply number
        /// before it is counted on, as ZKTeco's own software does.</summary>
        public static byte[] Packet(int command, int session, int reply, byte[] data)
        {
            var buf = new byte[8 + data.Length];
            Put16(buf, 0, command); Put16(buf, 4, session); Put16(buf, 6, reply);
            Buffer.BlockCopy(data, 0, buf, 8, data.Length);
            Put16(buf, 2, Checksum(buf));
            var next = reply + 1;
            if (next >= USHRT_MAX) next -= USHRT_MAX;
            Put16(buf, 6, next);
            return buf;
        }

        public static int Checksum(byte[] p)
        {
            long sum = 0;
            int i = 0;
            for (; i + 1 < p.Length; i += 2) { sum += p[i] | (p[i + 1] << 8); if (sum > USHRT_MAX) sum -= USHRT_MAX; }
            if (i < p.Length) sum += p[p.Length - 1];
            while (sum > USHRT_MAX) sum -= USHRT_MAX;
            sum = ~sum;
            while (sum < 0) sum += USHRT_MAX;
            return (int)sum;
        }

        /// <summary>The comm key as the machine wants it: its bits reversed, the session added, mixed with "ZKSO".</summary>
        public static byte[] CommKey(int key, int session)
        {
            uint k = 0;
            for (int i = 0; i < 32; i++) k = (key & (1 << i)) != 0 ? (k << 1) | 1 : k << 1;
            k = unchecked(k + (uint)session);
            var b = new[] { (byte)(k & 0xFF), (byte)((k >> 8) & 0xFF), (byte)((k >> 16) & 0xFF), (byte)(k >> 24) };
            b = new[] { (byte)(b[0] ^ 'Z'), (byte)(b[1] ^ 'K'), (byte)(b[2] ^ 'S'), (byte)(b[3] ^ 'O') };
            b = new[] { b[2], b[3], b[0], b[1] };
            const byte ticks = 50;
            return new[] { (byte)(b[0] ^ ticks), (byte)(b[1] ^ ticks), ticks, (byte)(b[3] ^ ticks) };
        }

        public Reply Command(int command, byte[] data)
        {
            var pkt = Packet(command, session, reply, data);
            if (tcp != null)
            {
                var framed = new byte[8 + pkt.Length];
                Put16(framed, 0, 0x5050); Put16(framed, 2, 0x7D82); Put32(framed, 4, pkt.Length);
                Buffer.BlockCopy(pkt, 0, framed, 8, pkt.Length);
                stream.Write(framed, 0, framed.Length);
            }
            else udp.Send(pkt, pkt.Length);
            var r = Receive();
            reply = r.ReplyId;
            return r;
        }

        Reply Receive()
        {
            byte[] p;
            if (tcp != null)
            {
                var head = ReadExact(8);
                if (Get16(head, 0) != 0x5050 || Get16(head, 2) != 0x7D82) throw new IOException("the answer is not a ZKTeco machine's");
                var n = Get32(head, 4);
                if (n < 8 || n > 64 * 1024 * 1024) throw new IOException("the answer is not a ZKTeco machine's (length " + n + ")");
                p = ReadExact(n);
            }
            else
            {
                if (Environment.TickCount - deadline > 0) throw new TimeoutException("the machine answered too slowly; left for the next run");
                IPEndPoint from = null;
                p = udp.Receive(ref from);
                if (p.Length < 8) throw new IOException("the answer is not a ZKTeco machine's");
            }
            var data = new byte[p.Length - 8];
            Buffer.BlockCopy(p, 8, data, 0, data.Length);
            return new Reply { Code = Get16(p, 0), Session = Get16(p, 4), ReplyId = Get16(p, 6), Data = data };
        }

        byte[] ReadExact(int n)
        {
            var buf = new byte[n];
            for (int got = 0; got < n; )
            {
                if (Environment.TickCount - deadline > 0) throw new TimeoutException("the machine answered too slowly; left for the next run");
                var k = stream.Read(buf, got, n - got);
                if (k <= 0) throw new IOException("the machine closed the connection");
                got += k;
            }
            return buf;
        }

        public static int Get16(byte[] b, int at) { return b[at] | (b[at + 1] << 8); }
        public static int Get32(byte[] b, int at) { return b[at] | (b[at + 1] << 8) | (b[at + 2] << 16) | (b[at + 3] << 24); }
        public static void Put16(byte[] b, int at, int v) { b[at] = (byte)(v & 0xFF); b[at + 1] = (byte)((v >> 8) & 0xFF); }
        public static void Put32(byte[] b, int at, int v) { Put16(b, at, v & 0xFFFF); Put16(b, at + 2, (v >> 16) & 0xFFFF); }

        public void Dispose()
        {
            try { if (tcp != null || udp != null) { if (tcp != null) tcp.ReceiveTimeout = 2000; else udp.Client.ReceiveTimeout = 2000; Command(EXIT, new byte[0]); } }
            catch (Exception) { }
            try { if (stream != null) stream.Dispose(); } catch (Exception) { }
            try { if (tcp != null) tcp.Close(); } catch (Exception) { }
            try { if (udp != null) udp.Close(); } catch (Exception) { }
            stream = null; tcp = null; udp = null;
        }
    }

    /// <summary>Reading the machines directly, so attendance keeps coming when eTimeTrackLite is closed or not downloading.
    /// eTimeTrackLite's own list of machines (address, comm key) says where they are; their punches are sent as the same
    /// punches eTimeTrackLite would save (same person, time and machine number), so nothing arrives twice.</summary>
    public static class Machines
    {
        /// <summary>eTimeTrackLite's machines as last listed (or kept in machines.json), told to Y ERP with every report: their
        /// serial numbers let Y ERP take the punches a machine sends it over the internet as that machine's.</summary>
        public static List<Machine> Known;

        public static List<Dictionary<string, object>> Describe()
        {
            if (Known == null) return null;
            return Known.Select(m => new Dictionary<string, object> { { "id", m.Id }, { "name", m.Name }, { "serial", m.Serial }, { "direction", m.Direction },
                                                                      { "last_ping", m.LastPing } }).ToList();
        }

        public static List<Machine> List(IDb db)
        {
            var output = new List<Machine>();
            var cols = Attendance.Columns(db, "Devices");
            string id = Attendance.Pick(cols, "DeviceId");
            if (id == null) return output;
            string name = Attendance.Pick(cols, "DeviceFName", "DeviceSName", "DeviceName");
            string ip = Attendance.Pick(cols, "IpAddress", "IPAddress", "DeviceIP", "IP");
            string key = Attendance.Pick(cols, "CommKey", "CommPassword");
            string port = Attendance.Pick(cols, "PortNo", "TcpPort", "IpPort", "Port");
            string kind = Attendance.Pick(cols, "ConnectionType", "CommunicationType");
            string way = Attendance.Pick(cols, "DeviceDirection", "Direction");
            // A machine that sends its punches over the internet (ADMS / iClock "push") is known by its serial number, and
            // eTimeTrackLite notes when it last called (LastPing): Y ERP uses both to take those punches straight from the machine.
            string serial = Attendance.Pick(cols, "SerialNumber", "DeviceSerialNo", "SerialNo", "DeviceSNo");
            string ping = Attendance.Pick(cols, "LastPing", "LastPingTime");
            Func<string, string> col = c => c == null ? "NULL" : "[" + c.Replace("]", "]]") + "]";
            var sql = string.Format("SELECT {0}, {1}, {2}, {3}, {4}, {5}, {6}, {7}, {8} FROM [Devices]", col(id), col(name), col(ip), col(key), col(port), col(kind), col(way),
                                    col(serial), col(ping));
            foreach (var r in db.Query(sql))
            {
                var m = new Machine { Id = Attendance.Str(r[0]), Name = Attendance.Str(r[1]), Address = Attendance.Str(r[2]), Kind = Attendance.Str(r[5]),
                                      Direction = Attendance.Str(r[6]).ToLowerInvariant(), Serial = r.Length > 7 ? Attendance.Str(r[7]) : "" };
                object pv = r.Length > 8 ? r[8] : null;
                DateTime pinged;
                if (pv is DateTime) m.LastPing = ((DateTime)pv).ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
                else if (DateTime.TryParse(Attendance.Str(pv), CultureInfo.InvariantCulture, DateTimeStyles.None, out pinged))
                    m.LastPing = pinged.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
                int n;
                if (int.TryParse(Attendance.Str(r[3]), out n)) m.Key = n;
                if (int.TryParse(Attendance.Str(r[4]), out n) && n >= 1024 && n <= 65535) m.Port = n;    // a COM port number is not it
                if (m.Id.Length > 0) output.Add(m);
            }
            Known = output;
            return output;
        }

        /// <summary>A machine reached over the network: one with an address, not on a USB lead or a serial line.</summary>
        public static bool Networked(Machine m)
        {
            var kind = m.Kind.ToLowerInvariant();
            if (kind.Contains("usb") || kind.Contains("serial") || kind.Contains("232") || kind.Contains("485")) return false;
            var a = m.Address.Trim();
            return a.Length > 0 && a != "0.0.0.0" && !a.Contains(" ");
        }

        /// <summary>How a machine is read; the tests put a fake machine here.</summary>
        public static Func<Machine, List<MachineLog>> Reader = m =>
        {
            ZkClient z;
            try { z = ZkClient.Open(m.Address, m.Port, m.Key, 4000); }
            catch (Exception exc) { throw new MachineAway(Program.Short(exc), exc); }
            using (z) return z.ReadLogs();
        };

        /// <summary>The machine could not be reached or would not let the program in: tried again after 30 minutes. A reading
        /// that fails part way is tried again at the next turn.</summary>
        public class MachineAway : Exception { public MachineAway(string message, Exception inner) : base(message, inner) { } }

        /// <summary>Reads every networked machine and adds to `punches` those since `since` that are not there already.
        /// A machine that did not answer is tried again after 30 minutes, not every run. Says per machine what happened.</summary>
        public static int Add(Settings cfg, IDb db, DateTime since, List<Punch> punches, State state, out string said, out int reached)
        {
            said = ""; reached = 0;
            var machines = List(db);
            if (machines.Count == 0) return 0;
            Dictionary<string, Attendance.Person> byId, byNumber;
            Attendance.People(db, out byId, out byNumber);
            Keep(machines, byNumber);
            return Add(cfg, machines, byNumber, since, punches, state, out said, out reached);
        }

        public static string CachePath { get { return Path.Combine(Program.Here, "machines.json"); } }

        /// <summary>The machines and everybody's number on them, kept beside the program each time they are read from the
        /// database: when the database cannot be opened, the machines are still read from this.</summary>
        public static void Keep(List<Machine> machines, Dictionary<string, Attendance.Person> byNumber)
        {
            try
            {
                var d = new Dictionary<string, object>();
                d["machines"] = machines.Select(m => new Dictionary<string, object> { { "id", m.Id }, { "name", m.Name }, { "address", m.Address }, { "kind", m.Kind },
                                                                                         { "direction", m.Direction }, { "port", m.Port }, { "key", m.Key }, { "serial", m.Serial } }).ToList();
                d["people"] = byNumber.ToDictionary(kv => kv.Key, kv => (object)new List<object> { kv.Value.Code, kv.Value.Name });
                var tmp = CachePath + ".tmp";
                File.WriteAllText(tmp, Erp.Encode(d), new UTF8Encoding(false));
                if (File.Exists(CachePath)) File.Replace(tmp, CachePath, null); else File.Move(tmp, CachePath);
            }
            catch (Exception) { }
        }

        public static bool Kept(out List<Machine> machines, out Dictionary<string, Attendance.Person> byNumber)
        {
            machines = new List<Machine>(); byNumber = new Dictionary<string, Attendance.Person>();
            if (!File.Exists(CachePath)) return false;
            var d = Erp.Decode(File.ReadAllText(CachePath, Encoding.UTF8));
            object v;
            if (d.TryGetValue("machines", out v) && v is System.Collections.IEnumerable)
                foreach (var o in (System.Collections.IEnumerable)v)
                {
                    var m = o as Dictionary<string, object>;
                    if (m == null) continue;
                    Func<string, string> t = k => m.ContainsKey(k) ? Attendance.Str(m[k]) : "";
                    int port, key;
                    machines.Add(new Machine { Id = t("id"), Name = t("name"), Address = t("address"), Kind = t("kind"), Direction = t("direction"), Serial = t("serial"),
                                               Port = int.TryParse(t("port"), out port) ? port : 4370, Key = int.TryParse(t("key"), out key) ? key : 0 });
                }
            if (Known == null && machines.Count > 0) Known = machines;
            if (d.TryGetValue("people", out v) && v is Dictionary<string, object>)
                foreach (var kv in (Dictionary<string, object>)v)
                {
                    var pair = (kv.Value as System.Collections.IEnumerable ?? new object[0]).Cast<object>().Select(x => Attendance.Str(x)).ToList();
                    byNumber[kv.Key] = new Attendance.Person { Number = kv.Key, Code = pair.Count > 0 ? pair[0] : "", Name = pair.Count > 1 ? pair[1] : "" };
                }
            return machines.Count > 0;
        }

        public static int Add(Settings cfg, List<Machine> machines, Dictionary<string, Attendance.Person> byNumber, DateTime since, List<Punch> punches,
                              State state, out string said, out int reached)
        {
            said = ""; reached = 0;
            var use = cfg.Get("database", "send", "code").ToLowerInvariant();
            var have = new HashSet<string>(punches.Select(p => p.Key));
            var parts = new List<string>();
            int added = 0;
            var now = DateTime.Now;
            // Which machines to read now: on the network, and not left 30 minutes after not answering.
            var reasons = new string[machines.Count];
            var todo = new List<int>();
            for (int k = 0; k < machines.Count; k++)
            {
                var m = machines[k];
                if (!Networked(m)) { reasons[k] = m.Label + ": not on the network (" + (m.Kind.Length > 0 ? m.Kind : "no address") + ")"; continue; }
                string away;
                DateTime failedAt;
                if (state.Away.TryGetValue(m.Id, out away) && DateTime.TryParseExact(away, Attendance.TimeFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out failedAt)
                    && failedAt > now.AddMinutes(-30))
                {
                    reasons[k] = m.Label + ": did not answer at " + failedAt.ToString("HH:mm", CultureInfo.InvariantCulture) + ", tried again after 30 minutes";
                    continue;
                }
                todo.Add(k);
            }
            // All at once (16 at a time): one that does not answer costs seconds, and 32 of them one after another cost minutes.
            var logsOf = new List<MachineLog>[machines.Count];
            var errorOf = new Exception[machines.Count];
            System.Threading.Tasks.Parallel.ForEach(todo, new System.Threading.Tasks.ParallelOptions { MaxDegreeOfParallelism = 16 }, k =>
            {
                try { logsOf[k] = Reader(machines[k]); }
                catch (Exception exc) { errorOf[k] = exc; }
            });
            for (int k = 0; k < machines.Count; k++)
            {
                var m = machines[k];
                if (reasons[k] != null) { parts.Add(reasons[k]); continue; }
                if (errorOf[k] != null)
                {
                    if (errorOf[k] is MachineAway) state.Away[m.Id] = now.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
                    parts.Add(m.Label + ": could not read - " + Program.Short(errorOf[k]));
                    continue;
                }
                var logs = logsOf[k] ?? new List<MachineLog>();
                state.Away.Remove(m.Id);
                reached++;
                int mine = 0;
                foreach (var l in logs)
                {
                    if (l.Time <= since) continue;
                    Attendance.Person who;
                    byNumber.TryGetValue(l.User, out who);
                    var hr = who != null && !Attendance.NoCode(who.Code) ? who.Code : l.User;
                    var p = new Punch { Code = use == "code" ? hr : l.User, Number = l.User, Name = who != null ? who.Name : "",
                                        Time = l.Time.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture), Device = m.Id, Direction = m.Direction };
                    if (!have.Add(p.Key)) continue;
                    punches.Add(p);
                    mine++;
                }
                added += mine;
                var newest = logs.Count > 0 ? logs.Max(l => l.Time).ToString("dd MMM HH:mm", CultureInfo.InvariantCulture) : "none";
                parts.Add(string.Format("{0}: read {1}, newest {2}{3}", m.Label, logs.Count, newest, mine > 0 ? string.Format(", {0} not yet in eTimeTrackLite", mine) : ""));
            }
            said = string.Join(" | ", parts);
            if (said.Length > 880) said = said.Substring(0, 880);
            return added;
        }
    }

    // --- Y ERP and what has been sent -----------------------------------------------------------------------------------

    public static class Erp
    {
        static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };

        static Erp()
        {
            // TLS 1.2 on every Windows that has .NET 4.5 or newer, Windows 7 included; whatever newer the system offers too.
            try { ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072; } catch (NotSupportedException) { }
            ServicePointManager.Expect100Continue = false;
        }

        public static string Encode(object value) { return Json.Serialize(value); }

        public static Dictionary<string, object> Decode(string text)
        {
            var d = Json.DeserializeObject(text) as Dictionary<string, object>;
            return d ?? new Dictionary<string, object>();
        }

        public static Dictionary<string, object> Call(Settings cfg, string path, object body = null)
        {
            var url = cfg.Get("yerp", "url").TrimEnd('/') + path;
            HttpWebRequest req;
            try { req = (HttpWebRequest)WebRequest.Create(url); }
            catch (UriFormatException) { throw new ApplicationException("The Y ERP address in config.ini is not a web address: " + url); }
            req.Method = body == null ? "GET" : "POST";
            req.Timeout = 40000; req.ReadWriteTimeout = 40000;
            req.UserAgent = "yerp-biometric-sync/5 (.NET)";
            req.Headers["X-Biometric-Key"] = cfg.Get("yerp", "api_key").Trim();
            var proxy = cfg.Get("yerp", "proxy").Trim();
            if (proxy.Length > 0)
            {
                try { var wp = new WebProxy(proxy); wp.UseDefaultCredentials = true; req.Proxy = wp; }
                catch (UriFormatException) { throw new ApplicationException("The proxy in config.ini is not a web address: " + proxy); }
            }
            try
            {
                if (body != null)
                {
                    var bytes = Encoding.UTF8.GetBytes(Encode(body));
                    req.ContentType = "application/json";
                    req.ContentLength = bytes.Length;
                    using (var s = req.GetRequestStream()) s.Write(bytes, 0, bytes.Length);
                }
                using (var res = (HttpWebResponse)req.GetResponse())
                using (var reader = new StreamReader(res.GetResponseStream(), Encoding.UTF8))
                    return Decode(reader.ReadToEnd());
            }
            catch (WebException exc)
            {
                var res = exc.Response as HttpWebResponse;
                if (res != null)
                {
                    string detail;
                    using (var reader = new StreamReader(res.GetResponseStream(), Encoding.UTF8)) detail = reader.ReadToEnd();
                    if (detail.Length > 300) detail = detail.Substring(0, 300);
                    throw new ApplicationException(string.Format("Y ERP answered {0}: {1}", (int)res.StatusCode, detail));
                }
                throw new ApplicationException(string.Format("Could not reach Y ERP at {0}: {1}{2}", url, exc.Message, Hint(exc.Status)));
            }
        }

        /// <summary>What to look at when Y ERP cannot be reached at all, in words for whoever is at the office computer.</summary>
        public static string Hint(WebExceptionStatus status)
        {
            if (status == WebExceptionStatus.TrustFailure)
                return " - check this computer's date and time first; if they are right, its certificate list is out of date (run Windows Update)";
            if (status == WebExceptionStatus.SecureChannelFailure)
                return " - this Windows cannot talk TLS 1.2 yet: install .NET Framework 4.8 and the Windows updates for TLS 1.2 (Windows 7 / Server 2008 R2), then restart";
            if (status == WebExceptionStatus.NameResolutionFailure || status == WebExceptionStatus.ConnectFailure || status == WebExceptionStatus.ProxyNameResolutionFailure)
                return " - no internet on this computer, or a firewall or proxy stops it (a proxy goes in config.ini as proxy = http://host:port)";
            if (status == WebExceptionStatus.Timeout)
                return " - the internet is too slow or cut off";
            return "";
        }

        /// <summary>The web proxy Windows uses for the person signed in, for the address given; "" when it goes direct. The
        /// every-minute task runs as SYSTEM, which does not see it, so the set-up writes it into config.ini.</summary>
        public static string SystemProxy(string url)
        {
            try
            {
                var target = new Uri(url);
                var via = WebRequest.GetSystemWebProxy().GetProxy(target);
                if (via == null || via.Host.Equals(target.Host, StringComparison.OrdinalIgnoreCase)) return "";
                return via.GetLeftPart(UriPartial.Authority);
            }
            catch (Exception) { return ""; }
        }
    }

    public class State
    {
        public string Last = "";
        public List<string> Recent = new List<string>();
        /// <summary>A day Y ERP asked to have everything sent again from (yyyy-MM-dd); "" when none.</summary>
        public string From = "";
        /// <summary>When the machines were last read directly, what that found, and machines that did not answer (id -> when).</summary>
        public string MachinesAt = "", MachinesSaid = "";
        public int MachinesReached;
        public Dictionary<string, string> Away = new Dictionary<string, string>();

        public static State Load(string path)
        {
            var s = new State();
            try
            {
                var d = Erp.Decode(File.ReadAllText(path, Encoding.UTF8));
                object last, recent;
                if (d.TryGetValue("last", out last) && last != null) s.Last = last.ToString();
                object from;
                if (d.TryGetValue("from", out from) && from != null) s.From = from.ToString();
                object v;
                if (d.TryGetValue("machines_at", out v) && v != null) s.MachinesAt = v.ToString();
                if (d.TryGetValue("machines_said", out v) && v != null) s.MachinesSaid = v.ToString();
                if (d.TryGetValue("machines_reached", out v) && v != null) s.MachinesReached = Convert.ToInt32(v, CultureInfo.InvariantCulture);
                if (d.TryGetValue("away", out v) && v is Dictionary<string, object>)
                    foreach (var kv in (Dictionary<string, object>)v) s.Away[kv.Key] = Convert.ToString(kv.Value, CultureInfo.InvariantCulture);
                if (d.TryGetValue("recent", out recent) && recent is System.Collections.IEnumerable)
                    foreach (var k in (System.Collections.IEnumerable)recent) s.Recent.Add(Convert.ToString(k));
            }
            catch (Exception) { }
            return s;
        }

        public void Save(string path)
        {
            var d = new Dictionary<string, object>();
            d["last"] = Last; d["recent"] = Recent; d["from"] = From;
            d["machines_at"] = MachinesAt; d["machines_said"] = MachinesSaid; d["machines_reached"] = MachinesReached; d["away"] = Away;
            var tmp = path + ".tmp";
            File.WriteAllText(tmp, Erp.Encode(d), new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
        }
    }

    // --- the log --------------------------------------------------------------------------------------------------------

    public static class Log
    {
        public static string FilePath;
        public static bool Quiet;

        public static void Info(string message) { Write(message); }
        public static void Warn(string message) { Write("warning: " + message); }
        public static void Error(string message) { Write("failed: " + message); }

        static void Write(string message)
        {
            var line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + " " + message;
            if (!Quiet) Console.WriteLine(line);
            if (FilePath == null) return;
            try
            {
                // Kept to about 2 MB, with the one before it beside it: a task that writes every minute fills a disk otherwise.
                var info = new FileInfo(FilePath);
                if (info.Exists && info.Length > 2 * 1024 * 1024)
                {
                    File.Copy(FilePath, FilePath + ".1", true);
                    File.WriteAllText(FilePath, "");
                }
                File.AppendAllText(FilePath, line + "\r\n", new UTF8Encoding(false));
            }
            catch (IOException) { }
        }
    }

    // --- the program ----------------------------------------------------------------------------------------------------

    public static class Program
    {
        public const string Task = "YERP Biometric Sync";
        public const string Reader = "yerp_reader";
        /// <summary>Set by the set-up: its runs read with a sign-in that is not saved, so they must not change config.ini
        /// (move databases, or replace the login) - only the every-minute task does that.</summary>
        public static bool InSetup;
        const int Batch = 500;
        public static readonly string Here = AppDomain.CurrentDomain.BaseDirectory;
        public static string ConfigPath { get { return Path.Combine(Here, "config.ini"); } }
        public static string StatePath { get { return Path.Combine(Here, "state.json"); } }

        /// <summary>Opens the attendance database. With no name in config.ini it is looked for on the server (the one with the
        /// newest punches) and the name is kept, so a missing name never means "Cannot open database etimetracklite".</summary>
        public static SqlDb Connect(Settings cfg)
        {
            string server = cfg.Get("database", "server"), user = cfg.Get("database", "user"), password = cfg.Get("database", "password");
            var name = cfg.Get("database", "name");
            if (name.Length > 0) return new SqlDb(server, name, user, password);
            var db = new SqlDb(server, "master", user, password);
            try
            {
                string newest;
                var found = Setup.Freshest(db, Setup.AttendanceDatabases(db), out newest);
                if (found == null)
                    throw new ApplicationException("no database on " + (server.Length > 0 ? server : "this computer") + " that this Windows account can open holds eTimeTrackLite's tables. Run SETUP.bat as administrator.");
                db.Use(found);
                cfg.Set("database", "name", found);
                try { cfg.Write(ConfigPath); } catch (Exception) { }
                return db;
            }
            catch { db.Dispose(); throw; }
        }

        /// <summary>A database error in words someone at the office can act on.</summary>
        public static string Explain(Exception exc)
        {
            var msg = Short(exc);
            if (msg.Contains("Cannot open database") || msg.Contains("Login failed"))
                return msg + " -> this Windows account (" + Environment.UserDomainName + "\\" + Environment.UserName + ") may not read it, or the name is wrong. " +
                       "Run SETUP.bat as administrator: it finds the database by itself and gives the every-minute task read access.";
            return msg;
        }

        /// <summary>Attendance.Diagnose, at most every 30 minutes (it counts the whole table): in between, the last one.</summary>
        static string Diagnosis(IDb db, DateTime since)
        {
            var path = Path.Combine(Here, "diagnosis-" + string.Concat(Environment.UserName.Where(char.IsLetterOrDigit)) + ".txt");   // one for each account it runs as
            try { if (File.Exists(path) && File.GetLastWriteTime(path) > DateTime.Now.AddMinutes(-30)) return File.ReadAllText(path, Encoding.UTF8); }
            catch (Exception) { }
            var found = Attendance.Diagnose(db, since);
            try { File.WriteAllText(path, found, new UTF8Encoding(false)); } catch (Exception) { }
            return found;
        }

        /// <summary>The machines read directly, when they are needed: eTimeTrackLite is not open here, or the database has
        /// saved no punch for 20 minutes (with "auto"), and at most every `every_minutes`. Their punches not in the database
        /// are added to `punches`; the count of them is returned.</summary>
        static int ReadMachines(Settings cfg, IDb db, DateTime since, List<Punch> punches, string newestInDb, State state)
        {
            var mode = cfg.Get("machines", "read", "auto").ToLowerInvariant();
            if (mode == "off") { state.MachinesSaid = ""; state.MachinesReached = 0; return 0; }
            var now = DateTime.Now;
            DateTime newest;
            if (!Due(cfg, state)) return 0;
            if (mode != "always")
            {
                var latest = punches.Count > 0 ? punches.Max(p => p.Time) : "";
                if (string.CompareOrdinal(newestInDb, latest) > 0) latest = newestInDb;
                var behind = !DateTime.TryParseExact(latest, Attendance.TimeFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out newest) || newest < now.AddMinutes(-20);
                if (!behind && EtimeOpen()) return 0;
            }
            state.MachinesAt = now.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
            string said; int reached;
            int added;
            try { added = Machines.Add(cfg, db, since, punches, state, out said, out reached); }
            catch (Exception exc) { said = "could not list the machines: " + Short(exc); reached = 0; added = 0; }
            state.MachinesSaid = said; state.MachinesReached = reached;
            if (said.Length > 0) Log.Info("machines read directly: " + said);
            return added;
        }

        /// <summary>`every_minutes` have passed since the machines were last read directly (or the clock went back).</summary>
        static bool Due(Settings cfg, State state)
        {
            DateTime at;
            var now = DateTime.Now;
            var every = Math.Max(1, cfg.GetInt("machines", "every_minutes", 5));
            return !(DateTime.TryParseExact(state.MachinesAt, Attendance.TimeFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out at)
                     && at > now.AddMinutes(-every) && at <= now);
        }

        /// <summary>Is eTimeTrackLite's program open on this computer (in anybody's session).</summary>
        public static bool EtimeOpen()
        {
            try
            {
                foreach (var p in Process.GetProcesses())
                {
                    try { if (p.ProcessName.ToLowerInvariant().Contains("etimetrack")) return true; }
                    catch (Exception) { }
                    finally { p.Dispose(); }
                }
            }
            catch (Exception) { }
            return false;
        }

        /// <summary>A sweep that was just done is cleared; a "send again from" Y ERP handed over in this run is kept for the next.</summary>
        static void TakeResend(State state, bool swept)
        {
            if (swept) state.From = "";
            if (Updater.ResendFrom.Length > 0) { state.From = Updater.ResendFrom; Updater.ResendFrom = ""; }
        }

        static string AgentName(string source) { return Environment.MachineName + " (" + source + ")"; }

        /// <summary>Every attendance database the SQL Servers on this computer show - signed in with the configured login and
        /// as this Windows account - with its newest punch, and which of them holds the newest. An office can keep an old
        /// copy (etimetracklite1, last punch 2020) beside the one eTimeTrackLite writes to now, and a set-up that could not
        /// open the live one picks the old copy; this finds the live one.</summary>
        public static string Inventory(Settings cfg, out string bestServer, out string bestName, out bool bestWindows, out string bestNewest)
        {
            bestServer = ""; bestName = ""; bestNewest = ""; bestWindows = false;
            var parts = new List<string>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string user = cfg.Get("database", "user"), password = cfg.Get("database", "password");
            var logins = new List<KeyValuePair<string, string>>();
            if (user.Length > 0) logins.Add(new KeyValuePair<string, string>(user, password));
            logins.Add(new KeyValuePair<string, string>("", ""));                                  // this Windows account
            var started = DateTime.Now;
            foreach (var server in Setup.ServerCandidates(cfg.Get("database", "server")))
            {
                foreach (var login in logins)
                {
                    if ((DateTime.Now - started).TotalSeconds > 50) break;            // never hold up the every-minute run long
                    SqlDb db;
                    try { db = new SqlDb(server, "master", login.Key, login.Value, 3); }
                    catch (Exception) { continue; }
                    using (db)
                    {
                        string real;
                        try { real = Attendance.Str(db.Query("SELECT @@SERVERNAME")[0][0]); } catch (Exception) { real = server; }
                        var who = login.Key.Length > 0 ? login.Key : "Windows";
                        if (!seen.Add(real + "|" + who)) continue;
                        List<string> dbs;
                        try { dbs = Setup.AttendanceDatabases(db); }
                        catch (Exception exc) { parts.Add(real + " as " + who + ": " + Short(exc)); continue; }
                        var dates = Setup.NewestIn(db, dbs);
                        var others = new List<string>();
                        try
                        {
                            foreach (var r in db.Query("SELECT name FROM sys.databases WHERE database_id > 4 ORDER BY name"))
                            {
                                var n = Attendance.Str(r[0]);
                                if (!dbs.Contains(n)) others.Add(n);
                            }
                        }
                        catch (Exception) { }
                        parts.Add(real + " as " + who + ": " +
                                  (dbs.Count == 0 ? "no attendance database it can read" : string.Join(", ", dbs.Select(n => n + " newest " + (dates[n].Length >= 16 ? dates[n].Substring(0, 16) : "none")))) +
                                  (others.Count > 0 ? "; other databases (no attendance tables, or no access): " + string.Join(", ", others.Take(12)) : ""));
                        foreach (var n in dbs)
                            if (string.CompareOrdinal(dates[n], bestNewest) > 0)
                            {
                                bestNewest = dates[n]; bestServer = server; bestName = n; bestWindows = login.Key.Length == 0;
                            }
                    }
                }
            }
            return parts.Count == 0 ? "no SQL Server on this computer answered" : string.Join(" | ", parts);
        }

        /// <summary>The sync signs in with access of its own: as Windows (the SYSTEM account the task runs as - no password
        /// kept anywhere) or as the read-only yerp_reader. When config.ini holds another login - eTimeTrackLite's own, sa,
        /// typed into the set-up - it is used once to give the sync its own access, and its password is taken out of
        /// config.ini. Says which, for Y ERP's Biometric tab.</summary>
        static string OwnLogin(Settings cfg)
        {
            var user = cfg.Get("database", "user");
            if (user.Length == 0) return "Windows (" + Environment.UserName + "), no password kept";
            if (user.Equals(Reader, StringComparison.OrdinalIgnoreCase)) return Reader + " (read-only)";
            string server = cfg.Get("database", "server"), name = cfg.Get("database", "name");
            try
            {
                using (var db = new SqlDb(server, "master", user, cfg.Get("database", "password"), 10))
                {
                    if (Environment.UserName.Equals("SYSTEM", StringComparison.OrdinalIgnoreCase) && Setup.GrantSystem(db, name))
                    {
                        try
                        {
                            using (new SqlDb(server, name, "", "", 10)) { }          // SYSTEM may now read it
                            cfg.Set("database", "user", ""); cfg.Set("database", "password", "");
                            cfg.Write(ConfigPath);
                            Log.Info("the sync now reads " + name + " as SYSTEM; the " + user + " password was taken out of config.ini");
                            return "Windows (SYSTEM), no password kept - the " + user + " password was taken out of config.ini";
                        }
                        catch (Exception) { }
                    }
                    string made;
                    if (Setup.MakeReader(db, name, out made))
                    {
                        using (new SqlDb(server, name, Reader, made, 10)) { }
                        cfg.Set("database", "user", Reader); cfg.Set("database", "password", made);
                        cfg.Write(ConfigPath);
                        Log.Info("the sync now reads " + name + " as " + Reader + "; the " + user + " password was taken out of config.ini");
                        return Reader + " (read-only) - the " + user + " password was taken out of config.ini";
                    }
                }
            }
            catch (Exception exc) { return user + " - its password is still kept in config.ini (could not give the sync its own access: " + Short(exc) + ")"; }
            return user + " - its password is still kept in config.ini (could not give the sync its own access)";
        }

        /// <summary>When a run reads nothing: look over every attendance database here (at most every 30 minutes), and if
        /// another one holds punches from the last two days while this one does not, read that one from now on. Returns
        /// what was found, for Y ERP's Biometric tab.</summary>
        static string LookElsewhere(Settings cfg)
        {
            var path = Path.Combine(Here, "inventory.txt");
            try { if (File.Exists(path) && File.GetLastWriteTime(path) > DateTime.Now.AddMinutes(-30)) return File.ReadAllText(path, Encoding.UTF8); }
            catch (Exception) { }
            string server, name, newest; bool windows;
            var found = Inventory(cfg, out server, out name, out windows, out newest);
            var current = cfg.Get("database", "name");
            var elsewhere = !name.Equals(current, StringComparison.OrdinalIgnoreCase) || !server.Equals(cfg.Get("database", "server"), StringComparison.OrdinalIgnoreCase);
            if (name.Length > 0 && !Setup.Stale(newest) && elsewhere)
            {
                cfg.Set("database", "server", server); cfg.Set("database", "name", name);
                if (windows) { cfg.Set("database", "user", ""); cfg.Set("database", "password", ""); }
                try { cfg.Write(ConfigPath); found = "SWITCHED to " + name + " on " + server + " (newest punch " + newest + ", was " + current + ") - " + found; }
                catch (Exception exc) { found = "should switch to " + name + " on " + server + " but could not save config.ini: " + Short(exc) + " - " + found; }
                Log.Info(found);
                // What the old database looked like no longer applies.
                try { foreach (var f in Directory.GetFiles(Here, "diagnosis-*.txt")) File.Delete(f); } catch (Exception) { }
            }
            if (found.Length > 900) found = found.Substring(0, 900);
            try { File.WriteAllText(path, found, new UTF8Encoding(false)); } catch (Exception) { }
            return found;
        }

        /// <summary>Sends what is new. `db` is given by the tests; otherwise the attendance database is opened here.</summary>
        public static int RunOnce(Settings cfg, int backfillDays, IDb db = null, Func<string, object, Dictionary<string, object>> send = null)
        {
            if (send == null) send = (path, body) => Erp.Call(cfg, path, body);
            var state = State.Load(StatePath);
            // Read well back each time: a machine that was off, or an attendance program that downloads from it late, puts
            // punches in with their own (earlier) time. What was sent already is remembered, and Y ERP ignores a repeat.
            var overlap = TimeSpan.FromMinutes(Math.Max(360, cfg.GetInt("yerp", "overlap_minutes", 2880)));
            DateTime since, last;
            if (backfillDays > 0) since = DateTime.Now.AddDays(-backfillDays);
            else if (DateTime.TryParseExact(state.Last, Attendance.TimeFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out last)) since = last - overlap;
            else since = DateTime.Today;                                                             // first run: today
            if (since > DateTime.Now) since = DateTime.Today;           // a "last sent" in the future (a clock put right since) must not stop it
            // Y ERP asked for everything again from a day: read from it, and send all of it (Y ERP ignores what it has).
            DateTime from;
            var sweep = state.From.Length > 0 && DateTime.TryParseExact(state.From, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out from)
                        && from <= DateTime.Today && from >= DateTime.Today.AddDays(-120);
            if (sweep) { since = DateTime.ParseExact(state.From, "yyyy-MM-dd", CultureInfo.InvariantCulture); Log.Info("sending everything again from " + state.From + ", as Y ERP asked"); }
            KeyValuePair<string, List<Punch>> got;
            string newestInDb, detail = "";
            int direct = 0;
            try
            {
                if (db != null)
                {
                    got = Attendance.Gather(cfg, db, since); newestInDb = got.Key == "DeviceLogs" ? Attendance.NewestPunch(db) : "";
                    if (got.Value.Count == 0 && got.Key == "AttendanceLogs") detail = Diagnosis(db, since);
                    try { Machines.List(db); } catch (Exception) { }
                    direct = ReadMachines(cfg, db, since, got.Value, newestInDb, state);
                }
                else using (var conn = Connect(cfg))
                {
                    got = Attendance.Gather(cfg, conn, since); newestInDb = got.Key == "DeviceLogs" ? Attendance.NewestPunch(conn) : "";
                    if (got.Value.Count == 0 && got.Key == "AttendanceLogs") detail = Diagnosis(conn, since);
                    try { Machines.List(conn); } catch (Exception) { }
                    direct = ReadMachines(cfg, conn, since, got.Value, newestInDb, state);
                }
            }
            catch (Exception exc)
            {
                // Y ERP is told what went wrong, so its Biometric tab shows it without anybody opening sync.log here - and the
                // machines are still read, from the list kept the last time the database opened.
                var errorReport = Report("", "", 0, 0, Explain(exc));
                var fromMachines = new List<Punch>();
                if (cfg.Get("machines", "read", "auto").ToLowerInvariant() != "off" && Due(cfg, state))
                {
                    try
                    {
                        List<Machine> kept; Dictionary<string, Attendance.Person> numbers;
                        if (Machines.Kept(out kept, out numbers))
                        {
                            state.MachinesAt = DateTime.Now.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
                            string keptSaid; int keptReached;
                            Machines.Add(cfg, kept, numbers, since, fromMachines, state, out keptSaid, out keptReached);
                            state.MachinesSaid = keptSaid; state.MachinesReached = keptReached;
                            Log.Info("database not read; machines read directly: " + keptSaid);
                        }
                    }
                    catch (Exception) { }
                }
                var cutoff = DateTime.Now.AddMinutes(10).ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
                var already = new HashSet<string>(state.Recent);
                fromMachines = fromMachines.Where(x => string.CompareOrdinal(x.Time, cutoff) <= 0 && !already.Contains(x.Key)).ToList();
                errorReport["machines"] = state.MachinesSaid; errorReport["machines_reached"] = state.MachinesReached; errorReport["direct"] = fromMachines.Count;
                var listed = Machines.Describe();
                if (listed != null) errorReport["machine_list"] = listed;
                try
                {
                    Updater.Heard(send("/api/biometric/punches", Body(fromMachines.Take(Batch).ToList(), "not read", errorReport)));
                    for (int i = Batch; i < fromMachines.Count; i += Batch)
                        Updater.Heard(send("/api/biometric/punches", Body(fromMachines.Skip(i).Take(Batch).ToList(), "not read", errorReport)));
                    state.Recent.AddRange(fromMachines.Select(x => x.Key));
                    state.Recent = state.Recent.Skip(Math.Max(0, state.Recent.Count - 20000)).ToList();
                }
                catch (Exception) { }
                try { state.Save(StatePath); } catch (Exception) { }
                throw;
            }
            var source = got.Key;
            // A punch dated ahead of this computer's clock (a machine whose clock runs fast) is not sent - Y ERP would refuse
            // it - and does not move "last sent" on, or nothing after it would be read again until that time came.
            var limit = DateTime.Now.AddMinutes(10).ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
            var ahead = got.Value.Count(p => string.CompareOrdinal(p.Time, limit) > 0);
            var punches = got.Value.Where(p => string.CompareOrdinal(p.Time, limit) <= 0).ToList();
            if (ahead > 0) Log.Warn(string.Format("{0} punch{1} dated after this computer's clock - check the clock on the machines", ahead, ahead == 1 ? "" : "es"));
            // Reading AttendanceLogs, the raw DeviceLogs tables say nothing (an office can have left them years ago): the
            // newest punch is the newest one read.
            if (source != "DeviceLogs") newestInDb = punches.Count > 0 ? punches.Max(p => p.Time) : "";
            var report = Report(source, newestInDb, got.Value.Count, ahead, "", detail);
            // How many of the punches read are from today: none by late morning means the attendance software has stopped.
            var todayStamp = DateTime.Today.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            report["today"] = got.Value.Count(p => p.Time.StartsWith(todayStamp, StringComparison.Ordinal));
            // What reading the machines directly found the last time it was done, and how many punches it added now.
            report["machines"] = state.MachinesSaid; report["machines_reached"] = state.MachinesReached; report["direct"] = direct;
            if (db == null && !InSetup)
            {
                try { report["login"] = OwnLogin(cfg); }
                catch (Exception exc) { report["login"] = "could not check: " + Short(exc); }
            }
            // Nothing from the last two days in this database: look over the others here, and move to the live one.
            if (db == null && !InSetup && Setup.Stale(got.Value.Count > 0 ? got.Value.Max(p => p.Time) : ""))
            {
                try { report["found"] = LookElsewhere(cfg); }
                catch (Exception exc) { report["found"] = "could not look: " + Short(exc); }
            }
            var sentAlready = sweep ? new HashSet<string>() : new HashSet<string>(state.Recent);
            var fresh = punches.Where(p => !sentAlready.Contains(p.Key)).ToList();
            if (fresh.Count == 0)
            {
                Log.Info(string.Format("nothing new since {0} ({1}, read {3}{2})", since.ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture), source,
                    newestInDb.Length > 0 ? ", newest punch in the database " + newestInDb : "", got.Value.Count));
                Updater.Heard(send("/api/biometric/punches", Body(new List<Punch>(), source, report)));   // still says "I am alive"
                TakeResend(state, sweep); state.Save(StatePath);
                return 0;
            }
            int added = 0, unmatched = 0, refused = 0;
            for (int i = 0; i < fresh.Count; i += Batch)
            {
                var res = send("/api/biometric/punches", Body(fresh.Skip(i).Take(Batch).ToList(), source, report));
                Updater.Heard(res);
                object n, um, rf;
                if (res.TryGetValue("new", out n) && n != null) added += Convert.ToInt32(n, CultureInfo.InvariantCulture);
                if (res.TryGetValue("refused", out rf) && rf != null) refused += Convert.ToInt32(rf, CultureInfo.InvariantCulture);
                if (res.TryGetValue("unmatched", out um) && um is System.Collections.ICollection) unmatched += ((System.Collections.ICollection)um).Count;
            }
            if (punches.Count > 0)
            {
                var newest = punches.Max(p => p.Time);
                state.Last = string.CompareOrdinal(newest, state.Last) > 0 && string.CompareOrdinal(newest, limit) <= 0 ? newest : state.Last;
            }
            var keys = punches.Select(p => p.Key).ToList();
            state.Recent = keys.Skip(Math.Max(0, keys.Count - 20000)).ToList();
            TakeResend(state, sweep);
            state.Save(StatePath);
            Log.Info(string.Format("sent {0} punches from {1} (read {5}): {2} new{3}{4}", fresh.Count, source, added,
                unmatched > 0 ? string.Format(", {0} employee number{1} Y ERP does not know - see People > Attendance > Biometric", unmatched, unmatched == 1 ? "" : "s") : "",
                refused > 0 ? string.Format(", {0} refused by Y ERP (no number, or dated more than 10 minutes ahead of its clock or 120 days back)", refused) : "", got.Value.Count));
            return added;
        }

        /// <summary>How this run went, for Y ERP's Biometric tab: where it read, the newest punch in the attendance
        /// database, how many it read, how many were dated ahead of this computer's clock, the error if it could not read,
        /// and this computer's own clock (Y ERP compares it with its own).</summary>
        static Dictionary<string, object> Report(string source, string newestInDb, int read, int ahead, string error, string detail = "")
        {
            var d = new Dictionary<string, object>();
            d["source"] = source; d["newest_in_db"] = newestInDb; d["read"] = read; d["ahead"] = ahead; d["error"] = error;
            d["account"] = Environment.UserDomainName + "\\" + Environment.UserName; d["detail"] = detail;
            d["program"] = Updater.OwnVersion();
            d["computer_time"] = DateTime.Now.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture);
            d["software"] = Software();
            d["version"] = 11;
            var listed = Machines.Describe();
            if (listed != null) d["machine_list"] = listed;
            return d;
        }

        /// <summary>Words in the name of the attendance software's programs and services (eTimeTrackLite, eSSL, its iClock /
        /// ADMS service that the machines send to).</summary>
        static readonly string[] SoftwareWords = { "etime", "essl", "iclock", "adms", "biotime", "zkteco", "greytip" };
        static bool IsSoftware(string name)
        {
            var n = (name ?? "").ToLowerInvariant();
            return SoftwareWords.Any(w => n.Contains(w));
        }

        /// <summary>Is the attendance software running on this computer: its programs, and its Windows services with their
        /// state - "none running" when nothing of it is. When no punch comes, Y ERP shows this, so a closed eTimeTrackLite
        /// or a stopped service is seen there without anybody at the office looking.</summary>
        public static string Software()
        {
            var programs = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
            try
            {
                foreach (var p in Process.GetProcesses())
                {
                    try { if (IsSoftware(p.ProcessName)) programs.Add(p.ProcessName); }
                    catch (Exception) { }
                    finally { p.Dispose(); }
                }
            }
            catch (Exception) { }
            var services = new List<string>();
            try
            {
                var p = new ProcessStartInfo("sc.exe", "query type= service state= all") { UseShellExecute = false, RedirectStandardOutput = true, CreateNoWindow = true };
                using (var proc = Process.Start(p))
                {
                    var text = proc.StandardOutput.ReadToEnd();
                    proc.WaitForExit(10000);
                    string name = null, shown = null;
                    foreach (var raw in text.Split('\n'))
                    {
                        var line = raw.Trim();
                        if (line.StartsWith("SERVICE_NAME:")) { name = line.Substring(13).Trim(); shown = null; }
                        else if (line.StartsWith("DISPLAY_NAME:")) shown = line.Substring(13).Trim();
                        else if (line.StartsWith("STATE") && name != null && (IsSoftware(name) || IsSoftware(shown)))
                        {
                            var state = line.Contains("RUNNING") ? "running" : line.Contains("STOPPED") ? "STOPPED" : line.Substring(line.LastIndexOf(' ') + 1).ToLowerInvariant();
                            services.Add((shown ?? name) + " service " + state);
                            name = null;
                        }
                    }
                }
            }
            catch (Exception) { }
            var parts = new List<string>();
            if (programs.Count > 0) parts.Add("open: " + string.Join(", ", programs));
            if (services.Count > 0) parts.Add(string.Join(", ", services));
            var said = parts.Count == 0 ? "none running" : string.Join("; ", parts);
            return said.Length > 280 ? said.Substring(0, 280) : said;
        }

        static Dictionary<string, object> Body(List<Punch> punches, string source, Dictionary<string, object> report = null)
        {
            var d = new Dictionary<string, object>();
            d["punches"] = punches.Select(p => p.ToJson()).ToList();
            d["agent"] = AgentName(source);
            if (report != null) d["report"] = report;
            return d;
        }

        public static bool Check(Settings cfg)
        {
            Console.WriteLine("1. Y ERP ...");
            try { Console.WriteLine("   key accepted for: " + Attendance.Str(Erp.Call(cfg, "/api/biometric/ping").Get("company"))); }
            catch (ApplicationException exc) { Console.WriteLine("   PROBLEM: " + exc.Message); }
            Console.WriteLine("2. Attendance database ...");
            SqlDb opened;
            try { opened = Connect(cfg); }
            catch (Exception exc)   // C# 5: no "when" filters
            {
                Console.WriteLine("   PROBLEM: " + Explain(exc));
                return false;
            }
            using (var db = opened)
            {
                Console.WriteLine("   database: " + cfg.Get("database", "name"));
                // By month and year, not by name: DeviceLogs_9_2019 sorts after DeviceLogs_11_2026 as text.
                var raw = Attendance.TablesLike(db, "DeviceLogs[_]%").OrderBy(t => Attendance.MonthOrder(t)).ToList();
                Console.WriteLine(string.Format("   raw punch tables (DeviceLogs_*): {0}{1}", raw.Count, raw.Count > 0 ? ", newest: " + string.Join(", ", raw.Skip(Math.Max(0, raw.Count - 3)).Reverse()) : " - none found"));
                var look = raw.Skip(Math.Max(0, raw.Count - 1)).Concat(new[] { "AttendanceLogs", "Employees" });
                foreach (var t in look)
                {
                    var cols = Attendance.Columns(db, t).Values.OrderBy(c => c).ToList();
                    Console.WriteLine(string.Format("   {0} columns: {1}", t, cols.Count > 0 ? string.Join(", ", cols) : "TABLE NOT FOUND"));
                }
                // When the machines' punches last reached this database: if that is long ago, nothing is downloading them.
                DateTime? last = null;
                DateTime parsed;
                if (DateTime.TryParseExact(Attendance.NewestAny(db), Attendance.TimeFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed)) last = parsed;
                if (last == null) Console.WriteLine("   last punch in the database: none found");
                else
                {
                    var days = (int)(DateTime.Today - last.Value.Date).TotalDays;
                    Console.WriteLine(string.Format("   last punch in the database: {0:dd MMM yyyy HH:mm} ({1})", last.Value,
                        days <= 0 ? "today" : days == 1 ? "yesterday" : days + " days ago"));
                    if (days > 1)
                        Console.WriteLine("   NOTHING NEW IS ARRIVING: the attendance software that downloads from the machines (eTimeTrackLite)\n" +
                                          "   has not saved a punch here since then. Get it downloading again; Y ERP then gets them within a minute.");
                }
                Dictionary<string, Attendance.Person> byId, byNumber;
                Attendance.People(db, out byId, out byNumber);
                var people = byId.Values.Concat(byNumber.Values).Distinct().ToList();
                Console.WriteLine(string.Format("   employees: {0} ({1} with a code, {2} with a number on the machine; {3} without a code are matched by that number)",
                    people.Count, people.Count(x => !Attendance.NoCode(x.Code)), people.Count(x => x.Number.Length > 0), people.Count(x => Attendance.NoCode(x.Code))));
                var got = Attendance.Gather(cfg, db, DateTime.Today);
                Console.WriteLine(string.Format("3. Today's punches read from {0}: {1}", got.Key, got.Value.Count));
                foreach (var p in got.Value.Take(5)) Console.WriteLine(string.Format("    {0}  {1}  {2}  machine {3}  {4}", p.Code, p.Name, p.Time, p.Device, p.Direction));
                // The machines themselves, read the way the sync reads them when eTimeTrackLite is closed. Only reads.
                Console.WriteLine("4. The machines, read directly (nothing on them is changed) ...");
                string said; int reached;
                try
                {
                    var added = Machines.Add(cfg, db, DateTime.Today, got.Value, new State(), out said, out reached);
                    if (said.Length == 0) Console.WriteLine("   eTimeTrackLite lists no machines (its Devices table is empty or missing).");
                    foreach (var line in said.Split(new[] { " | " }, StringSplitOptions.RemoveEmptyEntries)) Console.WriteLine("   " + line);
                    if (added > 0) Console.WriteLine(string.Format("   {0} of today's punches are on the machines but not yet in eTimeTrackLite's database: the sync sends them.", added));
                    Console.WriteLine("   eTimeTrackLite open on this computer: " + (EtimeOpen() ? "yes" : "no - the sync reads the machines itself"));
                }
                catch (Exception exc) { Console.WriteLine("   PROBLEM: " + Short(exc)); }
            }
            Console.WriteLine("Nothing was sent. run_now.bat sends.");
            return true;
        }

        public static int Main(string[] args)
        {
            Log.FilePath = Path.Combine(Here, "sync.log");
            var list = args.Select(a => a.ToLowerInvariant()).ToList();
            int backfill = 0;
            var at = list.IndexOf("--backfill");
            if (at >= 0 && (at + 1 >= list.Count || !int.TryParse(list[at + 1], out backfill) || backfill < 1))
            {
                Console.WriteLine("--backfill needs a number of days, for example: YerpBiometric.exe --backfill 30");
                return 2;
            }
            try
            {
                if (list.Contains("--setup")) return Setup.Run();
                if (list.Contains("--works")) { Console.WriteLine("ok " + Updater.OwnVersion()); return 0; }   // a new build proving it starts
                if (list.Contains("--probe")) { Setup.Probe(Path.Combine(Here, "probe.txt")); return 0; }      // the set-up, as SYSTEM
                var from = list.IndexOf("--update-from");                    // the same update by hand, from a .cs file here
                if (from >= 0 && from + 1 < args.Length)
                {
                    var problem = Updater.Install(File.ReadAllText(args[from + 1], Encoding.UTF8));
                    Console.WriteLine(problem ?? "updated to version " + Updater.OwnVersion());
                    return problem == null ? 0 : 1;
                }
                if (!File.Exists(ConfigPath)) { Console.WriteLine("config.ini is missing. Run SETUP.bat, which makes it for you."); return 1; }
                var cfg = Settings.Read(ConfigPath);
                if (list.Contains("--check")) return Check(cfg) ? 0 : 1;
                if (list.Contains("--once") || backfill > 0)
                {
                    Log.Quiet = list.Contains("--quiet");
                    // A run that hangs (a database, a machine or the network that never answers) must not stop every run
                    // after it: Windows starts no new run while one is going (8 Dec 2026: one stuck from 17:20). After 15
                    // minutes it ends itself, and the next minute's run starts afresh.
                    if (backfill == 0)
                        new Thread(() =>
                        {
                            Thread.Sleep(TimeSpan.FromMinutes(15));
                            try { Log.Warn("this run took over 15 minutes - ended, so the next one can start"); } catch (Exception) { }
                            Environment.Exit(3);
                        }) { IsBackground = true }.Start();
                    try { RunOnce(cfg, backfill); }
                    finally { Updater.Maybe(cfg); }      // even a run that could not read the database takes a newer program
                    return 0;
                }
                var every = Math.Max(30, cfg.GetInt("yerp", "every_seconds", 60));
                Log.Info(string.Format("running; sending every {0} seconds. Close this window (or Ctrl+C) to stop.", every));
                while (true)
                {
                    try { RunOnce(cfg, 0); }
                    catch (Exception exc) { Log.Error(Short(exc) + " - will try again"); }   // the network or the database being down is not the end
                    if (Updater.Maybe(cfg))
                    {
                        // This window keeps running the old program; the new one takes over and this one ends.
                        Process.Start(new ProcessStartInfo(Path.Combine(Here, "YerpBiometric.exe"), string.Join(" ", args.Select(a => "\"" + a + "\""))) { UseShellExecute = true, WorkingDirectory = Here });
                        return 0;
                    }
                    Thread.Sleep(every * 1000);
                }
            }
            catch (Exception exc)
            {
                Log.Error(Short(exc));
                return 1;
            }
        }

        /// <summary>An error as one plain line: SQL Server's own message without its stack of brackets.</summary>
        public static string Short(Exception exc)
        {
            var msg = exc.Message.Replace("\r", " ").Replace("\n", " ");
            return msg.Length > 240 ? msg.Substring(0, 240) : msg;
        }

        static object Get(this Dictionary<string, object> d, string key)
        {
            object v;
            return d.TryGetValue(key, out v) ? v : null;
        }
    }

    // --- updating itself from Y ERP ---------------------------------------------------------------------------------------

    /// <summary>Y ERP says, in its answer to every send, which version of this program it has. When that is not the one
    /// here, the new source is fetched with the same key, made into a program with the same C# compiler build.bat uses,
    /// tried, and put in place of this one: the next minute's run is the new program. Nobody has to reinstall anything.
    /// A version that will not build or start is not tried again for six hours, and this one keeps running.</summary>
    public static class Updater
    {
        static string offered = "";
        public static string SourcePath { get { return Path.Combine(Program.Here, "YerpBiometric.cs"); } }
        static string FailedPath { get { return Path.Combine(Program.Here, "update-failed.txt"); } }

        /// <summary>The same for the same program whatever its line ends: the first 16 hex of SHA-256 of the source with \n.</summary>
        public static string VersionOf(string source)
        {
            var text = (source ?? "").Replace("\r\n", "\n");
            using (var sha = SHA256.Create())
                return string.Concat(sha.ComputeHash(Encoding.UTF8.GetBytes(text)).Take(8).Select(b => b.ToString("x2")));
        }

        public static string OwnVersion()
        {
            try { return File.Exists(SourcePath) ? VersionOf(File.ReadAllText(SourcePath, Encoding.UTF8)) : ""; }
            catch (Exception) { return ""; }
        }

        /// <summary>Notes the version Y ERP has, from its answer to a send.</summary>
        public static void Heard(Dictionary<string, object> answer)
        {
            object v;
            if (answer != null && answer.TryGetValue("program", out v) && v != null) offered = Convert.ToString(v, CultureInfo.InvariantCulture).Trim();
            // The Master's "send again from" a day: kept in state.json, read on the next run (greytHR calls it a back sweep).
            if (answer != null && answer.TryGetValue("resend_from", out v) && v != null) ResendFrom = Convert.ToString(v, CultureInfo.InvariantCulture).Trim();
        }

        /// <summary>A "send again from" day Y ERP handed over in this run's answers; saved into state.json at its end.</summary>
        public static string ResendFrom = "";

        /// <summary>Takes the version Y ERP has when it is not this one; true when it did. Never throws: a failed update
        /// leaves this program running.</summary>
        public static bool Maybe(Settings cfg)
        {
            try
            {
                if (offered.Length == 0 || offered == OwnVersion()) return false;
                // A program is only taken over an encrypted, checked connection to Y ERP itself.
                if (!cfg.Get("yerp", "url").Trim().StartsWith("https://", StringComparison.OrdinalIgnoreCase)) return false;
                if (File.Exists(FailedPath))
                {
                    var lines = File.ReadAllLines(FailedPath);
                    if (lines.Length > 0 && lines[0] == offered && File.GetLastWriteTime(FailedPath) > DateTime.Now.AddHours(-6)) return false;
                }
                var got = Erp.Call(cfg, "/api/biometric/program");
                object src, ver;
                if (!got.TryGetValue("source", out src) || !got.TryGetValue("version", out ver)) return false;
                var source = Convert.ToString(src);
                if (source.Length < 1000 || VersionOf(source) != Convert.ToString(ver)) { Fail(offered, "the program from Y ERP arrived damaged"); return false; }
                var problem = Install(source);
                if (problem != null) { Fail(offered, problem); return false; }
                try { File.Delete(FailedPath); } catch (Exception) { }
                Log.Info("updated itself to version " + VersionOf(source) + " from Y ERP");
                return true;
            }
            catch (Exception exc)
            {
                Log.Warn("could not update itself: " + Program.Short(exc));
                return false;
            }
        }

        static void Fail(string version, string why)
        {
            Log.Warn("could not update itself to version " + version + ": " + why + " (tries again in 6 hours)");
            try { File.WriteAllLines(FailedPath, new[] { version, why }); } catch (Exception) { }
        }

        /// <summary>Builds `source` beside this program, checks the new one starts, and swaps them. null when it worked.</summary>
        public static string Install(string source)
        {
            var dir = Program.Here;
            string nextCs = Path.Combine(dir, "YerpBiometric.next.cs"), nextExe = Path.Combine(dir, "YerpBiometric.next.exe");
            string exe = Path.Combine(dir, "YerpBiometric.exe"), oldExe = Path.Combine(dir, "YerpBiometric.old.exe");
            try { if (File.Exists(nextExe)) File.Delete(nextExe); } catch (Exception) { }
            File.WriteAllText(nextCs, source.Replace("\r\n", "\n").Replace("\n", "\r\n"), new UTF8Encoding(false));
            var csc = Path.Combine(System.Runtime.InteropServices.RuntimeEnvironment.GetRuntimeDirectory(), "csc.exe");
            if (!File.Exists(csc)) return "no C# compiler at " + csc;
            var built = Run(csc, "/nologo /target:exe /platform:anycpu /optimize+ /out:\"" + nextExe + "\" /r:System.Web.Extensions.dll \"" + nextCs + "\"", 120);
            if (built != null || !File.Exists(nextExe)) return "it would not build: " + (built ?? "no program made");
            var started = Run(nextExe, "--works", 30);
            if (started != null) return "the new program would not start: " + started;
            // A running program can be renamed on Windows (not overwritten): this one becomes .old, the new one takes its name.
            try { if (File.Exists(oldExe)) File.Delete(oldExe); }
            catch (Exception exc) { return "the program before the last update is still running (" + Program.Short(exc) + ")"; }
            try { File.Move(exe, oldExe); }
            catch (Exception exc) { return "could not move this program aside: " + Program.Short(exc); }
            try { File.Move(nextExe, exe); }
            catch (Exception exc)
            {
                try { File.Move(oldExe, exe); } catch (Exception) { }
                return "could not put the new program in place: " + Program.Short(exc);
            }
            // The source goes last: until it is replaced, this program still counts as the old version and tries again.
            File.Copy(nextCs, SourcePath, true);
            try { File.Delete(nextCs); } catch (Exception) { }
            return null;
        }

        /// <summary>Runs a program and waits; null when it ended well, otherwise what it said.</summary>
        static string Run(string file, string args, int seconds)
        {
            var p = new ProcessStartInfo(file, args) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true, WorkingDirectory = Program.Here };
            using (var proc = Process.Start(p))
            {
                var output = proc.StandardOutput.ReadToEndAsync();
                var errors = proc.StandardError.ReadToEndAsync();
                if (!proc.WaitForExit(seconds * 1000)) { try { proc.Kill(); } catch (Exception) { } return "it did not finish in " + seconds + " seconds"; }
                if (proc.ExitCode == 0) return null;
                var said = (output.Result + errors.Result).Trim();
                return said.Length > 300 ? said.Substring(0, 300) : said;
            }
        }
    }

    // --- guided set-up --------------------------------------------------------------------------------------------------

    public static class Setup
    {
        static string Ask(string prompt, string fallback = "")
        {
            Console.Write(prompt + (fallback.Length > 0 ? " [" + fallback + "]" : "") + ": ");
            var answer = (Console.ReadLine() ?? "").Trim();
            return answer.Length > 0 ? answer : fallback;
        }

        static string AskSecret(string prompt)
        {
            Console.Write(prompt + ": ");
            var b = new StringBuilder();
            try
            {
                while (true)
                {
                    var k = Console.ReadKey(true);
                    if (k.Key == ConsoleKey.Enter) break;
                    if (k.Key == ConsoleKey.Backspace) { if (b.Length > 0) b.Length -= 1; continue; }
                    if (!char.IsControl(k.KeyChar)) b.Append(k.KeyChar);
                }
            }
            catch (InvalidOperationException) { return (Console.ReadLine() ?? "").Trim(); }   // not a real console: read it plainly
            Console.WriteLine();
            return b.ToString();
        }

        public static List<string> ServerCandidates(string extra)
        {
            return ServerCandidates(extra, InstalledInstances());
        }

        /// <summary>Every SQL Server to try on this computer: the one given, the usual names, and each instance Windows says is
        /// installed (".\SQLEXPRESS", ".\ETIME" ...), so a second SQL Server beside the first is never missed.</summary>
        public static List<string> ServerCandidates(string extra, IEnumerable<string> instances)
        {
            var host = Environment.MachineName;
            var names = new List<string> { extra, ".", "localhost", "(local)", ".\\SQLEXPRESS" };
            foreach (var i in instances ?? new string[0])
                names.Add(string.IsNullOrEmpty(i) || i.Equals("MSSQLSERVER", StringComparison.OrdinalIgnoreCase) ? "." : ".\\" + i);
            names.AddRange(new[] { host, host + "\\SQLEXPRESS", "127.0.0.1" });
            var output = new List<string>();
            foreach (var s in names)
                if (!string.IsNullOrEmpty(s) && !output.Any(o => o.Equals(s, StringComparison.OrdinalIgnoreCase))) output.Add(s);
            return output;
        }

        /// <summary>The SQL Server instances installed on this computer, from the registry (64- and 32-bit both).</summary>
        static List<string> InstalledInstances()
        {
            var found = new List<string>();
            foreach (var view in new[] { Microsoft.Win32.RegistryView.Registry64, Microsoft.Win32.RegistryView.Registry32 })
            {
                try
                {
                    using (var hive = Microsoft.Win32.RegistryKey.OpenBaseKey(Microsoft.Win32.RegistryHive.LocalMachine, view))
                    using (var key = hive.OpenSubKey("SOFTWARE\\Microsoft\\Microsoft SQL Server\\Instance Names\\SQL"))
                    {
                        if (key == null) continue;
                        foreach (var name in key.GetValueNames())
                            if (!found.Contains(name)) found.Add(name);
                    }
                }
                catch (Exception) { }
            }
            return found;
        }

        /// <summary>The user databases on this server that hold the attendance system's tables (usually just etimetracklite).</summary>
        public static List<string> AttendanceDatabases(SqlDb db)
        {
            var found = new List<string>();
            foreach (var r in db.Query("SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0 ORDER BY name"))
            {
                var name = Attendance.Str(r[0]);
                try
                {
                    var n = db.Query("SELECT COUNT(*) FROM [" + name.Replace("]", "]]") + "].INFORMATION_SCHEMA.TABLES " +
                                     "WHERE TABLE_NAME = 'AttendanceLogs' OR TABLE_NAME LIKE 'DeviceLogs[_]%'");
                    if (Convert.ToInt32(n[0][0]) > 0) found.Add(name);
                }
                catch (SqlException) { }
            }
            return found;
        }

        /// <summary>Databases on this server named like eTimeTrackLite's (etime..., essl...) that are not among `readable`:
        /// there, but this sign-in may not open them.</summary>
        public static List<string> LockedOut(SqlDb db, List<string> readable)
        {
            var output = new List<string>();
            try
            {
                foreach (var r in db.Query("SELECT name FROM sys.databases WHERE database_id > 4 AND state = 0 ORDER BY name"))
                {
                    var name = Attendance.Str(r[0]);
                    var low = name.ToLowerInvariant();
                    if ((low.Contains("etime") || low.Contains("essl")) && !readable.Any(n => n.Equals(name, StringComparison.OrdinalIgnoreCase)))
                        output.Add(name);
                }
            }
            catch (SqlException) { }
            return output;
        }

        /// <summary>The newest punch in each of `databases` ("" when none can be read), the connection left on master.</summary>
        public static Dictionary<string, string> NewestIn(SqlDb db, IEnumerable<string> databases)
        {
            var output = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (var name in databases)
            {
                try { db.Use(name); output[name] = Attendance.NewestAny(db); }
                catch (SqlException) { output[name] = ""; }
            }
            try { db.Use("master"); } catch (SqlException) { }
            return output;
        }

        /// <summary>Of the attendance databases, the one holding the newest punch: an office often keeps an old copy beside the
        /// one eTimeTrackLite writes to now. null when there are none.</summary>
        public static string Freshest(SqlDb db, List<string> databases, out string newest)
        {
            newest = "";
            if (databases.Count == 0) return null;
            var dates = NewestIn(db, databases);
            return Freshest(databases, dates, out newest);
        }

        public static string Freshest(List<string> databases, Dictionary<string, string> dates, out string newest)
        {
            newest = "";
            string best = null;
            foreach (var name in databases)
            {
                string d;
                if (!dates.TryGetValue(name, out d)) d = "";
                if (best == null || string.CompareOrdinal(d, newest) > 0) { best = name; newest = d; }
            }
            return best;
        }

        /// <summary>"27 Dec 2020 (2171 days ago)" for a punch time, "no punches" for "".</summary>
        public static string Age(string newest)
        {
            DateTime t;
            if (!DateTime.TryParseExact(newest, Attendance.TimeFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out t)) return "no punches";
            var days = (int)(DateTime.Today - t.Date).TotalDays;
            return t.ToString("dd MMM yyyy HH:mm", CultureInfo.InvariantCulture) + " (" + (days <= 0 ? "today" : days == 1 ? "yesterday" : days + " days ago") + ")";
        }

        public static bool Stale(string newest)
        {
            DateTime t;
            return !DateTime.TryParseExact(newest, Attendance.TimeFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out t) || (DateTime.Today - t.Date).TotalDays > 2;
        }

        /// <summary>Access files (.mdb/.accdb) in eSSL / eTimeTrack folders on this computer's own drives, newest first:
        /// eTimeTrackLite can keep its attendance in one of those instead of SQL Server.</summary>
        static List<FileInfo> AccessFiles()
        {
            var found = new List<FileInfo>();
            var roots = new List<string>();
            foreach (var d in DriveInfo.GetDrives())
            {
                try { if (d.DriveType == DriveType.Fixed && d.IsReady) roots.Add(d.RootDirectory.FullName); } catch (Exception) { }
            }
            foreach (var v in new[] { "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432" })
            {
                var dir = Environment.GetEnvironmentVariable(v);
                if (!string.IsNullOrEmpty(dir)) roots.Add(dir);
            }
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var root in roots.Distinct(StringComparer.OrdinalIgnoreCase))
            {
                string[] dirs;
                try { dirs = Directory.GetDirectories(root); } catch (Exception) { continue; }
                foreach (var dir in dirs)
                {
                    var n = Path.GetFileName(dir).ToLowerInvariant();
                    if (n.Contains("essl") || n.Contains("etime") || n.Contains("attendance") || n.Contains("biometric") || n.Contains("zkteco") || n.Contains("timetrack"))
                        Collect(dir, 4, found, seen);
                }
            }
            return found.OrderByDescending(f => f.LastWriteTime).ToList();
        }

        static void Collect(string dir, int depth, List<FileInfo> found, HashSet<string> seen)
        {
            if (depth < 0 || found.Count > 50) return;
            try
            {
                foreach (var f in Directory.GetFiles(dir))
                {
                    var ext = Path.GetExtension(f).ToLowerInvariant();
                    if ((ext == ".mdb" || ext == ".accdb") && seen.Add(f)) found.Add(new FileInfo(f));
                }
                foreach (var sub in Directory.GetDirectories(dir)) Collect(sub, depth - 1, found, seen);
            }
            catch (Exception) { }
        }

        /// <summary>Said when the database chosen has no recent punches: where else to look.</summary>
        static void SayWhereElse(string database, string newest)
        {
            Console.WriteLine();
            Console.WriteLine("   !! " + database + "'s newest punch is " + Age(newest) + ". eTimeTrackLite is saving today's punches");
            Console.WriteLine("   !! somewhere else, so Y ERP would get nothing new from here.");
            var files = AccessFiles();
            if (files.Count > 0)
            {
                Console.WriteLine("   Access files in eSSL / eTimeTrack folders on this computer (newest first):");
                foreach (var f in files.Take(8))
                    Console.WriteLine(string.Format("     {0:dd MMM yyyy HH:mm}  {1}", f.LastWriteTime, f.FullName));
                if (!Stale(files[0].LastWriteTime.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture)))
                    Console.WriteLine("   The newest of these changed recently: eTimeTrackLite probably keeps attendance in it (an Access\n" +
                                      "   file), not in SQL Server. Send a photo of this screen to whoever looks after Y ERP.");
            }
            Console.WriteLine("   In eTimeTrackLite, its Database Settings (on the sign-in screen) say which database it uses.");
            Console.WriteLine("   If it runs on another computer, run SETUP.bat on that computer instead.");
            Console.WriteLine();
        }

        static string NewPassword()
        {
            var bytes = new byte[18];
            using (var rng = new RNGCryptoServiceProvider()) rng.GetBytes(bytes);
            return Convert.ToBase64String(bytes).Replace("+", "x").Replace("/", "y").Replace("=", "z");
        }

        /// <summary>A SQL login that can only read the attendance database, with a password made here.</summary>
        public static bool MakeReader(SqlDb db, string database, out string password)
        {
            password = NewPassword();
            var quoted = "[" + database.Replace("]", "]]") + "]";
            try
            {
                db.Execute(string.Format("IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = '{0}') " +
                                         "CREATE LOGIN [{0}] WITH PASSWORD = '{1}', CHECK_POLICY = OFF " +
                                         "ELSE ALTER LOGIN [{0}] WITH PASSWORD = '{1}'", Program.Reader, password));
                db.Execute(string.Format("USE {0}; IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = '{1}') " +
                                         "CREATE USER [{1}] FOR LOGIN [{1}]; EXEC sp_addrolemember 'db_datareader', '{1}'", quoted, Program.Reader));
                return true;
            }
            catch (SqlException exc)
            {
                Console.WriteLine("   (could not make a read-only login: " + Program.Short(exc) + ")");
                return false;
            }
        }

        /// <summary>Read-only access for the computer's own SYSTEM account, which the every-minute task runs as: what a SQL
        /// Server that only allows Windows sign-in needs, and no password is kept anywhere.</summary>
        public static bool GrantSystem(SqlDb db, string database)
        {
            const string who = "NT AUTHORITY\\SYSTEM";
            var quoted = "[" + database.Replace("]", "]]") + "]";
            try
            {
                db.Execute(string.Format("IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'{0}') CREATE LOGIN [{0}] FROM WINDOWS", who));
                db.Execute(string.Format("USE {0}; IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'{1}') " +
                                         "CREATE USER [{1}] FOR LOGIN [{1}]; EXEC sp_addrolemember 'db_datareader', N'{1}'", quoted, who));
                return true;
            }
            catch (SqlException exc)
            {
                Console.WriteLine("   (could not give the SYSTEM account read access: " + Program.Short(exc) + ")");
                return false;
            }
        }

        static bool WindowsSignInOnly(SqlDb db)
        {
            try { return Convert.ToInt32(db.Query("SELECT CONVERT(int, SERVERPROPERTY('IsIntegratedSecurityOnly'))")[0][0]) == 1; }
            catch (SqlException) { return false; }
        }

        static string RunTool(string file, string arguments)
        {
            var p = new ProcessStartInfo(file, arguments) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true };
            using (var proc = Process.Start(p))
            {
                var output = proc.StandardOutput.ReadToEnd() + proc.StandardError.ReadToEnd();
                proc.WaitForExit();
                return proc.ExitCode == 0 ? null : output.Trim();
            }
        }

        /// <summary>The every-minute Windows task, as SYSTEM so it runs with nobody signed in. Needs an administrator.</summary>
        static string TaskCommand(string runAs)
        {
            var exe = Path.Combine(Program.Here, "YerpBiometric.exe");
            return string.Format("/Create /F /TN \"{0}\" /SC MINUTE /MO 1 /RU {2} /RL HIGHEST /TR \"\\\"{1}\\\" --once --quiet\"", Program.Task, exe, runAs);
        }

        /// <summary>Every attendance database the account this runs as can read on this computer's SQL Servers, with its newest
        /// punch, one "server TAB database TAB newest" a line into `file`. The set-up runs this as SYSTEM, the account the
        /// every-minute task uses.</summary>
        public static void Probe(string file)
        {
            var lines = new List<string>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var s in ServerCandidates(""))
            {
                try
                {
                    using (var c = new SqlDb(s, "master", "", "", 6))
                    {
                        string instance = "";
                        try { instance = Attendance.Str(c.Query("SELECT @@SERVERNAME")[0][0]); } catch (SqlException) { }
                        if (instance.Length > 0 && !seen.Add(instance)) continue;
                        var dbs = AttendanceDatabases(c);
                        var dates = NewestIn(c, dbs);
                        foreach (var n in dbs) lines.Add(s + "\t" + n + "\t" + dates[n]);
                    }
                }
                catch (Exception) { }
            }
            var tmp = file + ".tmp";
            File.WriteAllLines(tmp, lines, new UTF8Encoding(false));
            if (File.Exists(file)) File.Delete(file);
            File.Move(tmp, file);
        }

        /// <summary>What the every-minute task's account (SYSTEM) can read, found by running this program once as SYSTEM
        /// through a one-off Windows task: the freshest attendance database it sees. An earlier set-up gave SYSTEM access to a
        /// database this window's account may not open; then no SQL login is needed at all.</summary>
        static bool ProbeAsSystem(out string server, out string database, out string newest)
        {
            server = database = newest = "";
            var file = Path.Combine(Program.Here, "probe.txt");
            const string name = "YERP Biometric probe";
            try { if (File.Exists(file)) File.Delete(file); } catch (Exception) { }
            var exe = Path.Combine(Program.Here, "YerpBiometric.exe");
            var made = RunTool("schtasks", string.Format("/Create /F /TN \"{0}\" /SC ONCE /ST 00:00 /RU SYSTEM /RL HIGHEST /TR \"\\\"{1}\\\" --probe\"", name, exe));
            if (made != null && !made.ToLowerInvariant().Contains("success")) return false;
            try
            {
                if (RunTool("schtasks", string.Format("/Run /TN \"{0}\"", name)) != null) return false;
                for (int i = 0; i < 60 && !File.Exists(file); i++) Thread.Sleep(1000);
                if (!File.Exists(file)) return false;
                foreach (var line in File.ReadAllLines(file, Encoding.UTF8))
                {
                    var parts = line.Split('\t');
                    if (parts.Length < 3) continue;
                    if (database.Length == 0 || string.CompareOrdinal(parts[2], newest) > 0) { server = parts[0]; database = parts[1]; newest = parts[2]; }
                }
                return database.Length > 0;
            }
            catch (Exception) { return false; }
            finally
            {
                RunTool("schtasks", string.Format("/Delete /F /TN \"{0}\"", name));
                try { if (File.Exists(file)) File.Delete(file); } catch (Exception) { }
            }
        }

        static bool InstallTask()
        {
            var problem = RunTool("schtasks", TaskCommand("SYSTEM"));
            if (problem == null) return true;
            Console.WriteLine("   Windows said: " + (problem.Length > 200 ? problem.Substring(0, 200) : problem));
            Console.WriteLine("   Right-click SETUP.bat and choose 'Run as administrator', then run it again.");
            return false;
        }

        /// <summary>Runs the task once now and waits for it to say how it went in sync.log: the proof that the SYSTEM
        /// account can read the database, which this window (signed in as somebody else) cannot test itself.</summary>
        /// <summary>null: it worked; otherwise what went wrong, in words.</summary>
        static string TaskWorks() { string tail; return TaskWorks(out tail); }

        static string TaskWorks(out string tail)
        {
            tail = "";
            var logPath = Path.Combine(Program.Here, "sync.log");
            long before = File.Exists(logPath) ? new FileInfo(logPath).Length : 0;
            // A run still going (one stuck since hours ago) would stop this one starting: Windows starts none while one runs.
            RunTool("schtasks", string.Format("/End /TN \"{0}\"", Program.Task));
            var problem = RunTool("schtasks", string.Format("/Run /TN \"{0}\"", Program.Task));
            if (problem != null) return "Windows would not start the task: " + problem;
            for (int i = 0; i < 90; i++)
            {
                Thread.Sleep(1000);
                if (!File.Exists(logPath) || new FileInfo(logPath).Length <= before) continue;
                using (var f = new FileStream(logPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    f.Seek(before, SeekOrigin.Begin);
                    tail = new StreamReader(f, Encoding.UTF8).ReadToEnd();
                }
                if (tail.Contains("failed:")) return "the task said: " + tail.Trim();
                if (tail.Contains("nothing new") || tail.Contains("sent ")) return null;
            }
            return "the task wrote nothing to sync.log in 90 seconds. Open Task Scheduler, find '" + Program.Task + "' and look at its Last Run Result.";
        }

        public static int Run()
        {
            Console.WriteLine(new string('=', 66));
            Console.WriteLine(" Y ERP biometric attendance - set-up");
            Console.WriteLine(new string('=', 66));
            Program.InSetup = true;
            var cfg = Settings.Read(Program.ConfigPath);
            Console.WriteLine();
            Console.WriteLine(string.Format("1. This computer: {0}, {1}-bit Windows {2}, .NET {3}", Environment.MachineName,
                Environment.Is64BitOperatingSystem ? 64 : 32, Environment.OSVersion.Version, Environment.Version));

            Console.WriteLine();
            Console.WriteLine("2. Connecting to Y ERP ...");
            bool connected = false;
            for (int attempt = 0; attempt < 3 && !connected; attempt++)
            {
                if (cfg.Get("yerp", "url").Length == 0) cfg.Set("yerp", "url", Ask("   Y ERP address", "https://yalavartiinfra.com").TrimEnd('/'));
                var key = cfg.Get("yerp", "api_key");
                if (key.Length == 0 || key.StartsWith("PASTE")) cfg.Set("yerp", "api_key", Ask("   Paste the key from Y ERP (People > Attendance > Biometric)"));
                if (cfg.Get("yerp", "proxy").Length == 0)
                {
                    var proxy = Erp.SystemProxy(cfg.Get("yerp", "url"));
                    if (proxy.Length > 0) { cfg.Set("yerp", "proxy", proxy); Console.WriteLine("   this office reaches the internet through " + proxy + " (kept for the every-minute task)"); }
                }
                try
                {
                    var res = Erp.Call(cfg, "/api/biometric/ping");
                    object company;
                    Console.WriteLine("   key accepted for: " + (res.TryGetValue("company", out company) ? Attendance.Str(company) : ""));
                    connected = true;
                }
                catch (ApplicationException exc)
                {
                    Console.WriteLine("   " + exc.Message);
                    cfg.Set("yerp", "api_key", "");
                }
            }
            if (!connected)
            {
                Console.WriteLine("   Could not connect to Y ERP. Check the internet and the key, then run SETUP.bat again.");
                return 1;
            }

            Console.WriteLine();
            Console.WriteLine("3. Finding the attendance database ...");
            SqlDb db = null;
            string server = "", user = "", password = "";
            bool systemOnly = false;            // the sync's SYSTEM account already reads the live database; this window cannot
            string systemDatabase = "";
            // Every SQL Server here is searched first, even when config.ini already names one: an earlier set-up could only
            // see an old copy (etimetracklite1 on .\SQLEXPRESS, last punch 2020) while eTimeTrackLite writes to another
            // server's database - and reusing the login it made there kept the sync on the old copy (8 Dec 2026).
            {
                // Every SQL Server on this computer is looked at, and the one holding the attendance tables is taken: an
                // office computer often has more than one (another program's, and eTimeTrackLite's own).
                // Every server is looked at, not just the first with attendance tables: an old copy of the database often sits
                // beside the one eTimeTrackLite writes to now, and the one with the newest punch is taken.
                SqlDb first = null;
                string firstServer = "", bestNewest = null;
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                var locked = new List<KeyValuePair<string, string>>();     // (server, database) eTimeTrackLite's, this account may not open
                foreach (var s in ServerCandidates(cfg.Get("database", "server")))
                {
                    SqlDb candidate;
                    try { candidate = new SqlDb(s, "master", "", "", 6); }   // this Windows account
                    catch (SqlException) { continue; }
                    string instance = "";
                    try { instance = Attendance.Str(candidate.Query("SELECT @@SERVERNAME")[0][0]); } catch (SqlException) { }
                    if (instance.Length > 0 && !seen.Add(instance)) { candidate.Dispose(); continue; }   // the same server by another name
                    var dbs = AttendanceDatabases(candidate);
                    foreach (var n in LockedOut(candidate, dbs)) locked.Add(new KeyValuePair<string, string>(s, n));
                    if (dbs.Count == 0)
                    {
                        Console.WriteLine(string.Format("   SQL Server at {0}: no attendance tables", s));
                        if (first == null) { first = candidate; firstServer = s; } else candidate.Dispose();
                        continue;
                    }
                    var dates = NewestIn(candidate, dbs);
                    Console.WriteLine(string.Format("   SQL Server at {0}:", s));
                    foreach (var name in dbs) Console.WriteLine(string.Format("     {0} - newest punch {1}", name, Age(dates[name])));
                    string newest;
                    Freshest(dbs, dates, out newest);
                    if (bestNewest == null || string.CompareOrdinal(newest, bestNewest) > 0)
                    {
                        if (db != null) db.Dispose();
                        db = candidate; server = s; bestNewest = newest;
                    }
                    else candidate.Dispose();
                }
                if (db != null)
                {
                    if (first != null) first.Dispose();
                    first = null;
                    Console.WriteLine("   using " + server + " (signed in with this Windows account)");
                }
                // An eTimeTrackLite database this Windows account may not open, while what it can open is old (or nothing): that
                // one is most likely the live one - ask for the SQL login eTimeTrackLite itself uses there (8 Dec 2026: the
                // live etimetracklite on the main server took only its own login, and the set-up took the 2020 copy).
                if (locked.Count > 0 && (db == null || Stale(bestNewest)))
                {
                    Console.WriteLine("   checking what the every-minute sync (the computer's SYSTEM account) can read ...");
                    string sysServer, sysDatabase, sysNewest;
                    if (ProbeAsSystem(out sysServer, out sysDatabase, out sysNewest) && !Stale(sysNewest)
                        && (bestNewest == null || string.CompareOrdinal(sysNewest, bestNewest) > 0))
                    {
                        systemOnly = true; server = sysServer; systemDatabase = sysDatabase;
                        Console.WriteLine(string.Format("   the sync already reads {0} on {1} (newest punch {2}) - no login is needed", sysDatabase, sysServer, Age(sysNewest)));
                        if (db != null) { db.Dispose(); db = null; }
                        if (first != null) { first.Dispose(); first = null; }
                    }
                }
                if (!systemOnly && locked.Count > 0 && (db == null || Stale(bestNewest)))
                {
                    var target = locked[0];
                    Console.WriteLine();
                    Console.WriteLine("   !! " + target.Value + " on " + target.Key + " looks like eTimeTrackLite's database, but this Windows account");
                    Console.WriteLine("   !! may not open it" + (db != null ? " - and what it can open is old (newest punch " + Age(bestNewest) + ")." : "."));
                    Console.WriteLine("   Type the SQL Server login eTimeTrackLite uses (its Database Settings, on its sign-in screen; often sa).");
                    Console.WriteLine("   It is used once, to make a read-only login for the sync; it is not kept.");
                    for (int tries = 1; tries <= 3; tries++)
                    {
                        var login = Ask("   Login name for " + target.Key, "sa");
                        if (login.Length == 0) break;
                        var secret = AskSecret("   Password (not shown)");
                        SqlDb withLogin;
                        try { withLogin = new SqlDb(target.Key, "master", login, secret); }
                        catch (SqlException exc) { Console.WriteLine("   Could not sign in: " + Program.Short(exc)); continue; }
                        var open = AttendanceDatabases(withLogin);
                        if (!open.Any(n => n.Equals(target.Value, StringComparison.OrdinalIgnoreCase)))
                        {
                            Console.WriteLine("   Signed in, but " + target.Value + " still cannot be opened with that login.");
                            withLogin.Dispose();
                            continue;
                        }
                        if (db != null) db.Dispose();
                        if (first != null) { first.Dispose(); first = null; }
                        db = withLogin; server = target.Key; user = login; password = secret;
                        Console.WriteLine("   signed in to " + server + " as " + login);
                        break;
                    }
                }
                // Nothing this Windows account can read: the SQL login an earlier set-up made, if it still signs in.
                if (db == null && !systemOnly && cfg.Get("database", "server").Length > 0 && cfg.Get("database", "user").Length > 0)
                {
                    try
                    {
                        var c = new SqlDb(cfg.Get("database", "server"), "master", cfg.Get("database", "user"), cfg.Get("database", "password"));
                        if (AttendanceDatabases(c).Count > 0)
                        {
                            db = c; server = cfg.Get("database", "server"); user = cfg.Get("database", "user"); password = cfg.Get("database", "password");
                            Console.WriteLine("   using " + server + " (signed in as " + user + ", from the last set-up)");
                            if (first != null) { first.Dispose(); first = null; }
                        }
                        else c.Dispose();
                    }
                    catch (SqlException) { }
                }
                if (db == null && !systemOnly && first != null)
                {
                    db = first; server = firstServer;
                    Console.WriteLine("   No SQL Server on this computer holds eTimeTrackLite's tables. They may be on another");
                    Console.WriteLine("   computer, or in an Access file (.mdb), which this program cannot read. Type the database");
                    Console.WriteLine("   name if you know it is on " + firstServer + "; otherwise close this window.");
                }
            }
            for (int tries = 1; db == null && !systemOnly && tries <= 3; tries++)
            {
                Console.WriteLine("   Could not sign in automatically. Use the SQL Server login you use in Management Studio.");
                var candidates = ServerCandidates("");
                server = Ask("   SQL Server name", tries == 1 ? candidates[candidates.Count - 2] : server);
                user = Ask("   Login name", "sa");
                password = AskSecret("   Password (not shown)");
                try { db = new SqlDb(server, "master", user, password); }
                catch (SqlException exc) { Console.WriteLine("   Could not connect: " + Program.Short(exc)); }
            }
            if (db == null && !systemOnly)
            {
                Console.WriteLine("   Giving up on the database. Ask for help with the message above.");
                return 1;
            }

            string database, signInUser = "", signInPassword = "";
            bool asSystem = false;
            if (systemOnly)
            {
                database = systemDatabase; asSystem = true; user = ""; password = "";
                Console.WriteLine();
                Console.WriteLine("4. Read-only access for the every-minute sync ...");
                Console.WriteLine("   the computer's SYSTEM account already reads " + database + " (no password is kept)");
            }
            else using (db)
            {
                var dbs = AttendanceDatabases(db);
                var dates = NewestIn(db, dbs);
                string newest;
                var freshest = Freshest(dbs, dates, out newest);
                if (dbs.Count == 1)
                {
                    database = dbs[0];
                    Console.WriteLine("   the attendance database is: " + database + " (newest punch " + Age(newest) + ")");
                }
                else if (dbs.Count > 1)
                {
                    // Newest punches first: that is the one eTimeTrackLite writes to now, and Enter takes it.
                    var order = dbs.OrderByDescending(n => dates[n], StringComparer.Ordinal).ToList();
                    for (int i = 0; i < order.Count; i++) Console.WriteLine(string.Format("     {0}. {1} - newest punch {2}", i + 1, order[i], Age(dates[order[i]])));
                    int choice;
                    var answer = Ask("   Which one is the attendance system's database (number)", "1");
                    database = int.TryParse(answer, out choice) && choice >= 1 && choice <= order.Count ? order[choice - 1] : freshest;
                    newest = dates[database];
                }
                else database = Ask("   No attendance tables found. Database name", cfg.Get("database", "name", "etimetracklite1"));
                if (dbs.Count > 0 && Stale(newest)) SayWhereElse(database, newest);

                Console.WriteLine();
                Console.WriteLine("4. Giving the every-minute sync read-only access ...");
                // How this window signed in (this Windows account, or the login typed above): used for the checks and the
                // first send below, never saved - this Windows account may not open the database at all.
                signInUser = user; signInPassword = password;
                string made;
                // The every-minute task runs as the computer's SYSTEM account: read access for it keeps no password anywhere,
                // so it comes first. A read-only SQL login (its password in config.ini) only where that cannot be given.
                if (GrantSystem(db, database))
                {
                    asSystem = true; user = ""; password = "";
                    Console.WriteLine("   the computer's SYSTEM account may now read " + database + " (no password is kept)");
                }
                else if (!WindowsSignInOnly(db) && MakeReader(db, database, out made))
                {
                    user = Program.Reader; password = made;
                    Console.WriteLine(string.Format("   made the login '{0}' (it can only read {1})", user, database));
                }
                if (!asSystem && user.Length == 0)
                {
                    Console.WriteLine("   This Windows account cannot give the sync access. Use a SQL login that can read " + database + ".");
                    user = Ask("   SQL login name", "sa");
                    password = AskSecret("   Password (not shown)");
                }
            }
            cfg.Set("database", "server", server); cfg.Set("database", "name", database);
            cfg.Set("database", "user", user); cfg.Set("database", "password", password);
            if (!asSystem)
            {
                try
                {
                    Program.Connect(cfg).Dispose();
                    Console.WriteLine(string.Format("   signed in to {0} as {1}: ok", database, user));
                }
                catch (SqlException exc)
                {
                    Console.WriteLine("   Could not sign in with that login: " + Program.Short(exc));
                    return 1;
                }
            }
            cfg.Write(Program.ConfigPath);
            Console.WriteLine("   saved config.ini");

            Console.WriteLine();
            // The SYSTEM account cannot be tried from this window: it reads with however this window signed in (this Windows
            // account, or the login typed at step 3) for the check and the first send. That login is not saved.
            var here = Settings.Read(Program.ConfigPath);
            if (asSystem) { here.Set("database", "user", signInUser); here.Set("database", "password", signInPassword); }
            if (systemOnly)
            {
                // This window may not open the database at all, so the check and the first send are the every-minute task's
                // own run (step 7), asked to send the last 7 days again.
                Console.WriteLine("5. Reading the attendance system: done by the every-minute sync itself, in step 7.");
                var st = State.Load(Program.StatePath);
                st.From = DateTime.Today.AddDays(-7).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                st.Save(Program.StatePath);
                Console.WriteLine();
                Console.WriteLine("6. The last 7 days' punches: sent by that run.");
            }
            else
            {
                Console.WriteLine("5. Reading the attendance system ...");
                try { if (!Program.Check(here)) return 1; }
                catch (Exception exc) { Console.WriteLine("   Could not read it: " + Program.Short(exc)); return 1; }

                Console.WriteLine();
                Console.WriteLine("6. Sending the last 7 days' punches ...");
                try { Program.RunOnce(here, 7); }
                catch (Exception exc) { Console.WriteLine("   Failed: " + Program.Short(exc)); return 1; }
            }

            Console.WriteLine();
            Console.WriteLine("7. Starting the every-minute sync ...");
            if (!InstallTask())
            {
                Console.WriteLine("   The punches were sent, but the every-minute task is not set up yet (see above).");
                return 1;
            }
            Console.WriteLine(string.Format("   done: the task '{0}' runs every minute, with nobody signed in.", Program.Task));
            Console.WriteLine("   trying it once now, as Windows will every minute (up to a minute and a half) ...");
            string tail;
            var wrong = TaskWorks(out tail);
            if (wrong != null)
            {
                Console.WriteLine("   " + wrong);
                Console.WriteLine("   The every-minute task does not work yet. Y ERP's Biometric tab shows what it reports;");
                Console.WriteLine("   run SETUP.bat again, or send sync.log to whoever looks after Y ERP.");
                return 1;
            }
            // The task runs as the computer's SYSTEM account, this window as the person signed in. If SQL Server shows SYSTEM no
            // punches while it shows this account some, the task is made to run as this account instead.
            int here_read = -1;
            try { using (var c = Program.Connect(here)) here_read = Attendance.Gather(here, c, DateTime.Now.AddDays(-2)).Value.Count; } catch (Exception) { }
            var taskRead = System.Text.RegularExpressions.Regex.Match(tail, @"\bread (\d+)\b");
            var readsNone = here_read > 0 && taskRead.Success && taskRead.Groups[1].Value == "0";
            if (readsNone)
            {
                var who = Environment.UserDomainName + "\\" + Environment.UserName;
                Console.WriteLine(string.Format("   The task read 0 punches as the SYSTEM account, while this account ({0}) reads {1}.", who, here_read));
                Console.WriteLine("   It can run as " + who + " instead (it still runs with nobody signed in).");
                var secret = AskSecret("   Windows password of " + who + " (not shown; Enter to skip)");
                if (secret.Length > 0)
                {
                    var problem = RunTool("schtasks", TaskCommand("\"" + who + "\" /RP \"" + secret.Replace("\"", "\\\"") + "\""));
                    if (problem != null) Console.WriteLine("   Windows said: " + (problem.Length > 200 ? problem.Substring(0, 200) : problem));
                    else
                    {
                        Console.WriteLine("   the task now runs as " + who + "; trying it again ...");
                        wrong = TaskWorks(out tail);
                        taskRead = System.Text.RegularExpressions.Regex.Match(tail, @"\bread (\d+)\b");
                        if (wrong != null) Console.WriteLine("   " + wrong);
                        else if (taskRead.Success && taskRead.Groups[1].Value != "0")
                        {
                            readsNone = false;
                            Console.WriteLine("   now it reads " + taskRead.Groups[1].Value + " punches.");
                        }
                    }
                }
            }
            if (readsNone || wrong != null)
            {
                Console.WriteLine("   The every-minute task reaches Y ERP but reads no punches yet. Y ERP's Biometric tab shows what it");
                Console.WriteLine("   sees; send a photo of it. When Y ERP has a fix the program takes it by itself - no reinstalling.");
                return 1;
            }
            Console.WriteLine("   it works: the task read the database and reached Y ERP.");
            Console.WriteLine();
            Console.WriteLine("All set. In Y ERP open People > Attendance > Biometric: it should say 'Working'.");
            Console.WriteLine("People shown there as 'belonging to nobody' are numbers from the machines that match no employee yet.");
            return 0;
        }
    }
}
