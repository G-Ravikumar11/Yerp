// Tests for YerpBiometric.cs, with a fake database standing in for SQL Server (which is not on a build machine) so what
// it sends is what the real one would. Compiled together with the program and run by backend/tests/test_biometric_tool.py
// on Windows:  csc /main:YerpBiometric.SelfTest /out:selftest.exe /r:System.Web.Extensions.dll YerpBiometric.cs test\SelfTest.cs
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Threading;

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
            if (s.Contains("FROM [Devices]")) return tables["Devices"].Value;
            if (s.Contains("FROM [DeviceLogs_")) return tables[s.Split(new[] { "FROM [" }, StringSplitOptions.None)[1].Split(']')[0]].Value;
            if (s.Contains("FROM AttendanceLogs")) return tables["AttendanceLogs"].Value;
            throw new Exception("unexpected query: " + s);
        }
    }

    /// <summary>A ZKTeco machine on this computer's loopback, answering as the real ones do: it asks for the comm key, then
    /// hands its punch log over in chunks of at most 0xFFC0 bytes, each as PREPARE_DATA, DATA, DATA, ACK_OK. It checks
    /// each packet's checksum with its own sum, not the program's.</summary>
    class FakeMachine
    {
        readonly TcpListener listener;
        readonly int key;
        readonly byte[] log, userList;
        readonly int records, users;
        byte[] current;
        /// <summary>A command at which the machine hangs up, as one switched off part way would; 0 for none.</summary>
        public int HangUpAt;
        public readonly int Port;
        public readonly List<int> Commands = new List<int>();
        public bool KeyRight, ChecksumsRight = true;

        /// <summary>`oldForm`: punches kept as 8 bytes with the machine's internal number (uid), and a user list of 72 bytes a
        /// person to turn it into the number they punch with - as the oldest machines do.</summary>
        public FakeMachine(int key, List<KeyValuePair<string, DateTime>> punches, bool oldForm = false)
        {
            this.key = key;
            records = punches.Count;
            var people = punches.Select(x => x.Key).Distinct().ToList();
            users = people.Count;
            var size = oldForm ? 8 : 40;
            log = new byte[4 + size * records];
            ZkClient.Put32(log, 0, size * records);
            for (int i = 0; i < records; i++)
            {
                var at = 4 + size * i;
                if (oldForm)
                {
                    ZkClient.Put16(log, at, 100 + people.IndexOf(punches[i].Key));       // uid, not the number punched with
                    ZkClient.Put32(log, at + 3, (int)ZkClient.Encode(punches[i].Value));
                    continue;
                }
                ZkClient.Put16(log, at, i + 1);
                var user = System.Text.Encoding.ASCII.GetBytes(punches[i].Key);
                Buffer.BlockCopy(user, 0, log, at + 2, user.Length);
                ZkClient.Put32(log, at + 27, (int)ZkClient.Encode(punches[i].Value));
            }
            userList = new byte[4 + 72 * users];
            ZkClient.Put32(userList, 0, 72 * users);
            for (int u = 0; u < users; u++)
            {
                ZkClient.Put16(userList, 4 + 72 * u, 100 + u);
                var id = System.Text.Encoding.ASCII.GetBytes(people[u]);
                Buffer.BlockCopy(id, 0, userList, 4 + 72 * u + 48, id.Length);
            }
            listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            Port = ((IPEndPoint)listener.LocalEndpoint).Port;
            new Thread(Serve) { IsBackground = true }.Start();
        }

        static byte[] Exact(NetworkStream s, int n)
        {
            var b = new byte[n];
            for (int got = 0; got < n; ) { var k = s.Read(b, got, n - got); if (k <= 0) throw new IOException("closed"); got += k; }
            return b;
        }

        static void Answer(NetworkStream s, int code, int session, int reply, byte[] data)
        {
            var b = new byte[16 + data.Length];
            ZkClient.Put16(b, 0, 0x5050); ZkClient.Put16(b, 2, 0x7D82); ZkClient.Put32(b, 4, 8 + data.Length);
            ZkClient.Put16(b, 8, code); ZkClient.Put16(b, 12, session); ZkClient.Put16(b, 14, reply);
            Buffer.BlockCopy(data, 0, b, 16, data.Length);
            s.Write(b, 0, b.Length);
        }

        /// <summary>16-bit words summed with the carry folded back, then inverted - over the packet with the checksum at 0
        /// and the reply number one back.</summary>
        static bool SumRight(byte[] p)
        {
            var copy = (byte[])p.Clone();
            var said = copy[2] | (copy[3] << 8);
            copy[2] = copy[3] = 0;
            var back = ((copy[6] | (copy[7] << 8)) + 65535 - 1) % 65535;
            copy[6] = (byte)(back & 0xFF); copy[7] = (byte)(back >> 8);
            long sum = 0;
            for (int i = 0; i < copy.Length; i += 2)
            {
                sum += i + 1 < copy.Length ? BitConverter.ToUInt16(copy, i) : copy[i];
                if (sum > 65535) sum -= 65535;
            }
            var want = (int)((~sum % 65535 + 65535) % 65535);
            return want == said;
        }

        void Serve()
        {
            try
            {
                using (var c = listener.AcceptTcpClient())
                using (var s = c.GetStream())
                {
                    const int session = 0x1234;
                    while (true)
                    {
                        var head = Exact(s, 8);
                        var p = Exact(s, ZkClient.Get32(head, 4));
                        int cmd = ZkClient.Get16(p, 0), reply = ZkClient.Get16(p, 6);
                        Commands.Add(cmd);
                        if (cmd == HangUpAt) return;
                        if (!SumRight(p)) ChecksumsRight = false;
                        var data = p.Skip(8).ToArray();
                        if (cmd == ZkClient.CONNECT) Answer(s, ZkClient.ACK_UNAUTH, session, reply, new byte[0]);
                        else if (cmd == ZkClient.AUTH)
                        {
                            KeyRight = data.SequenceEqual(ZkClient.CommKey(key, session));
                            Answer(s, KeyRight ? ZkClient.ACK_OK : ZkClient.ACK_UNAUTH, session, reply, new byte[0]);
                        }
                        else if (cmd == ZkClient.GET_FREE_SIZES)
                        {
                            var sizes = new byte[92];
                            ZkClient.Put32(sizes, 16, users);
                            ZkClient.Put32(sizes, 32, records);
                            Answer(s, ZkClient.ACK_OK, session, reply, sizes);
                        }
                        else if (cmd == ZkClient.PREPARE_BUFFER)
                        {
                            current = ZkClient.Get16(data, 1) == ZkClient.USERTEMP_RRQ && ZkClient.Get32(data, 3) == ZkClient.FCT_USER ? userList : log;
                            var ok = new byte[9];
                            ZkClient.Put32(ok, 1, current.Length);
                            Answer(s, ZkClient.ACK_OK, session, reply, ok);
                        }
                        else if (cmd == ZkClient.READ_BUFFER)
                        {
                            int start = ZkClient.Get32(data, 0), size = ZkClient.Get32(data, 4);
                            if (size > 0xFFC0) throw new IOException("chunk too big");
                            var ready = new byte[8];
                            ZkClient.Put32(ready, 0, size);
                            Answer(s, ZkClient.PREPARE_DATA, session, reply, ready);
                            var half = size / 2;
                            Answer(s, ZkClient.DATA, session, reply, current.Skip(start).Take(half).ToArray());
                            Answer(s, ZkClient.DATA, session, reply, current.Skip(start + half).Take(size - half).ToArray());
                            Answer(s, ZkClient.ACK_OK, session, reply, new byte[0]);
                        }
                        else if (cmd == ZkClient.EXIT) { Answer(s, ZkClient.ACK_OK, session, reply, new byte[0]); return; }
                        else Answer(s, ZkClient.ACK_OK, session, reply, new byte[0]);
                    }
                }
            }
            catch (Exception) { }
            finally { listener.Stop(); }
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

        /// <summary>Reading the machines directly, against a fake machine on the loopback.</summary>
        static void Machines_()
        {
            Check("the connect packet is the one ZKTeco machines know (e8 03 17 fc 00 00 00 00)",
                  BitConverter.ToString(ZkClient.Packet(ZkClient.CONNECT, 0, 65534, new byte[0])) == "E8-03-17-FC-00-00-00-00",
                  BitConverter.ToString(ZkClient.Packet(ZkClient.CONNECT, 0, 65534, new byte[0])));
            DateTime back;
            var moment = new DateTime(2026, 12, 8, 17, 0, 42);
            Check("a machine's time is read back as written", ZkClient.Decode(ZkClient.Encode(moment), out back) && back == moment, back.ToString());

            // 2,000 punches: more than one chunk of 0xFFC0 bytes. The last two are today's: 800030 at 17:00, and one by
            // number 5 that eTimeTrackLite already has.
            var now = DateTime.Now;
            var at5 = now.Date.AddHours(9);
            var at17 = now.AddMinutes(-3);
            at17 = new DateTime(at17.Year, at17.Month, at17.Day, at17.Hour, at17.Minute, at17.Second);
            var punches = new List<KeyValuePair<string, DateTime>>();
            for (int i = 0; i < 1998; i++) punches.Add(new KeyValuePair<string, DateTime>("7", now.Date.AddDays(-20).AddMinutes(i)));
            punches.Add(new KeyValuePair<string, DateTime>("5", at5));
            punches.Add(new KeyValuePair<string, DateTime>("800030", at17));
            var machine = new FakeMachine(1234, punches);
            List<MachineLog> logs;
            using (var z = ZkClient.Open("127.0.0.1", machine.Port, 1234, 4000)) logs = z.ReadLogs();
            Check("every punch on the machine is read, over more than one chunk", logs.Count == 2000 && logs[1999].User == "800030" && logs[1999].Time == at17,
                  logs.Count + (logs.Count > 0 ? " " + logs[logs.Count - 1].User + " " + logs[logs.Count - 1].Time : ""));
            Check("the comm key is given as the machine checks it", machine.KeyRight);
            Check("every packet's checksum is right", machine.ChecksumsRight);
            Check("it only asks to read, and says goodbye", machine.Commands.All(c => new[] { ZkClient.CONNECT, ZkClient.AUTH, ZkClient.GET_FREE_SIZES, ZkClient.PREPARE_BUFFER,
                  ZkClient.READ_BUFFER, ZkClient.FREE_DATA, ZkClient.EXIT }.Contains(c)) && machine.Commands.Last() == ZkClient.EXIT,
                  string.Join(",", machine.Commands));
            var wrongKey = new FakeMachine(1234, punches);
            string refused = "";
            try { using (var z = ZkClient.Open("127.0.0.1", wrongKey.Port, 99, 4000)) z.ReadLogs(); }
            catch (Exception exc) { refused = exc.Message; }
            Check("a wrong comm key is said as such", refused.Contains("comm key"), refused);

            // Every form of punch record, read as the machines' own software reads it.
            var t1 = new DateTime(2026, 12, 8, 16, 5, 0);
            var sixteen = new byte[32];
            ZkClient.Put32(sixteen, 0, 800030); ZkClient.Put32(sixteen, 4, (int)ZkClient.Encode(t1));
            ZkClient.Put32(sixteen, 16, 42); ZkClient.Put32(sixteen, 20, (int)ZkClient.Encode(t1.AddMinutes(1)));
            var got16 = ZkClient.Parse(sixteen, 16);
            Check("16-byte records: the number as a number", got16.Count == 2 && got16[0].User == "800030" && got16[0].Time == t1 && got16[1].User == "42");
            // 49 bytes a record, and the 9 filler bytes some firmware puts in front.
            var filler = new byte[] { 0xFF, (byte)'2', (byte)'5', (byte)'5', 0, 0, 0, 0, 0 };
            var long49 = new byte[9 + 49 * 3];
            Buffer.BlockCopy(filler, 0, long49, 0, 9);
            for (int i = 0; i < 3; i++)
            {
                var at = 9 + 49 * i;
                var id = System.Text.Encoding.ASCII.GetBytes("10048" + i);
                Buffer.BlockCopy(id, 0, long49, at + 2, id.Length);
                ZkClient.Put32(long49, at + 27, (int)ZkClient.Encode(t1.AddMinutes(i)));
            }
            var got49 = ZkClient.Parse(long49, 49);
            Check("records longer than 40 bytes, with the filler in front", got49.Count == 3 && got49[2].User == "100482" && got49[2].Time == t1.AddMinutes(2),
                  string.Join(",", got49.Select(x => x.User + "@" + x.Time.ToString("HH:mm"))));
            var junk = "";
            try { ZkClient.Parse(new byte[10], 0); } catch (ApplicationException exc) { junk = exc.Message; }
            Check("a log that makes no sense is said so, not looped over", junk.Contains("could not be made sense of"), junk);
            // The oldest machines: 8 bytes a punch with the machine's internal number, turned into the person's by its user list.
            var old = new FakeMachine(0, new List<KeyValuePair<string, DateTime>> { new KeyValuePair<string, DateTime>("800030", t1), new KeyValuePair<string, DateTime>("5", t1.AddMinutes(2)) }, true);
            List<MachineLog> oldLogs;
            using (var z = ZkClient.Open("127.0.0.1", old.Port, 0, 4000)) oldLogs = z.ReadLogs();
            Check("8-byte records are read with the machine's user list", oldLogs.Count == 2 && oldLogs[0].User == "800030" && oldLogs[1].User == "5" && oldLogs[0].Time == t1,
                  string.Join(",", oldLogs.Select(x => x.User + "@" + x.Time)));

            // A machine that takes the connection and then says nothing: given up on within seconds, as away.
            var silent = new TcpListener(IPAddress.Loopback, 0); silent.Start();
            var silentPort = ((IPEndPoint)silent.LocalEndpoint).Port;
            new Thread(() => { try { var c = silent.AcceptTcpClient(); Thread.Sleep(30000); c.Close(); } catch (Exception) { } }) { IsBackground = true }.Start();
            var clock = System.Diagnostics.Stopwatch.StartNew();
            Exception quiet = null;
            try { Machines.Reader(new Machine { Id = "70", Address = "127.0.0.1", Port = silentPort }); } catch (Exception exc) { quiet = exc; }
            Check("a machine that never answers is given up on within 20 seconds, as away", quiet is Machines.MachineAway && clock.Elapsed.TotalSeconds < 20,
                  (quiet == null ? "no error" : quiet.GetType().Name + ": " + quiet.Message) + " after " + clock.Elapsed.TotalSeconds.ToString("0.0") + " s");
            silent.Stop();
            // Something else on the port (a web page): not taken for a machine.
            var web = new TcpListener(IPAddress.Loopback, 0); web.Start();
            var webPort = ((IPEndPoint)web.LocalEndpoint).Port;
            new Thread(() => { try { using (var c = web.AcceptTcpClient()) { var b = System.Text.Encoding.ASCII.GetBytes("HTTP/1.1 400 Bad Request\r\n\r\n"); c.GetStream().Write(b, 0, b.Length); Thread.Sleep(500); } } catch (Exception) { } }) { IsBackground = true }.Start();
            Exception notZk = null;
            try { Machines.Reader(new Machine { Id = "71", Address = "127.0.0.1", Port = webPort }); } catch (Exception exc) { notZk = exc; }
            Check("something that is not a machine is said so", notZk is Machines.MachineAway && notZk.Message.Contains("not a ZKTeco"), notZk == null ? "no error" : notZk.Message);
            web.Stop();
            // A machine that hangs up part way through its log: an error for this turn, tried again at the next, not left 30 minutes.
            var cut = new FakeMachine(0, punches) { HangUpAt = ZkClient.READ_BUFFER };
            var cutState = new State();
            var cutTables = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "Employees", Employees() },
                { "Devices", T(new[] { "DeviceId", "DeviceFName", "IpAddress", "CommKey", "PortNo", "ConnectionType", "DeviceDirection" },
                               new object[] { 82, "Office", "127.0.0.1", "0", cut.Port.ToString(), "Tcp/IP", "" }) },
            };
            string cutSaid; int cutReached;
            Machines.Add(Cfg(), new FakeDb(cutTables), now.Date, new List<Punch>(), cutState, out cutSaid, out cutReached);
            Check("a machine that hangs up part way is tried again next turn, not left 30 minutes", cutSaid.Contains("Office (82) 127.0.0.1: could not read") && !cutState.Away.ContainsKey("82") && cutReached == 0, cutSaid);

            // A run with eTimeTrackLite closed: the machine is read, and only the punch the database lacks is added.
            var month = string.Format("DeviceLogs_{0}_{1}", now.Month, now.Year);
            machine = new FakeMachine(1234, punches);
            var dead = new TcpListener(IPAddress.Loopback, 0); dead.Start(); var deadPort = ((IPEndPoint)dead.LocalEndpoint).Port; dead.Stop();
            var tables = new Dictionary<string, KeyValuePair<string[], List<object[]>>> {
                { "Employees", Employees() },
                { month, T(new[] { "UserId", "LogDate", "DeviceId", "Direction" }, new object[] { "5", at5, "82", "in" }) },
                // Rows in the order the program selects: id, name, address, comm key, port, connection, direction.
                { "Devices", T(new[] { "DeviceId", "DeviceFName", "IpAddress", "CommKey", "PortNo", "ConnectionType", "DeviceDirection", "SerialNumber", "LastPing" },
                               new object[] { 82, "Office", "127.0.0.1", "1234", machine.Port.ToString(), "Tcp/IP", "In", " CEXJ123456 ", new DateTime(2026, 12, 8, 17, 18, 5) },
                               new object[] { 91, "Site gate", "127.0.0.1", "0", deadPort.ToString(), "Tcp/IP", "", "", null },
                               new object[] { 95, "Store", "", "0", "", "USB", "", null, null }) },
            };
            if (File.Exists(Program.StatePath)) File.Delete(Program.StatePath);
            var bodies = new List<Dictionary<string, object>>();
            Func<string, object, Dictionary<string, object>> send = (route, body) => {
                var d = (Dictionary<string, object>)body; bodies.Add(d);
                var answer = new Dictionary<string, object>(); answer["new"] = ((System.Collections.ICollection)d["punches"]).Count; answer["unmatched"] = new List<object>();
                return answer;
            };
            Program.RunOnce(Cfg(), 0, new FakeDb(tables), send);
            var sent = ((System.Collections.IEnumerable)bodies[0]["punches"]).Cast<Dictionary<string, object>>().ToList();
            var report = (Dictionary<string, object>)bodies[0]["report"];
            Check("a punch on the machine that eTimeTrackLite never saved is sent, as machine 82",
                  sent.Count == 2 && sent.Any(x => (string)x["device_number"] == "800030" && (string)x["device"] == "82" && (string)x["time"] == at17.ToString(Attendance.TimeFormat, CultureInfo.InvariantCulture)),
                  string.Join(",", sent.Select(x => x["device_number"] + "@" + x["time"])));
            Check("one eTimeTrackLite has is not sent twice", sent.Count(x => (string)x["device_number"] == "5") == 1);
            var said = (string)report["machines"];
            Check("the report says what each machine gave", Convert.ToInt32(report["direct"]) == 1 && Convert.ToInt32(report["machines_reached"]) == 1
                  && said.Contains("Office (82) 127.0.0.1: read 2000") && said.Contains("Site gate (91) 127.0.0.1: could not read") && said.Contains("Store (95): not on the network"), said);
            var listed = ((System.Collections.IEnumerable)report["machine_list"]).Cast<Dictionary<string, object>>().ToList();
            Check("the report lists eTimeTrackLite's machines with their serial numbers and last call",
                  listed.Count == 3 && (string)listed[0]["id"] == "82" && (string)listed[0]["serial"] == "CEXJ123456" && (string)listed[0]["last_ping"] == "2026-12-08 17:18:05"
                  && (string)listed[0]["direction"] == "in" && (string)listed[1]["serial"] == "" && (string)listed[2]["last_ping"] == "",
                  string.Join(",", listed.Select(x => x["id"] + "=" + x["serial"] + "@" + x["last_ping"])));
            var state = State.Load(Program.StatePath);
            Check("a machine that did not answer is remembered", state.Away.ContainsKey("91") && !state.Away.ContainsKey("82"));
            bodies.Clear();
            Program.RunOnce(Cfg(), 0, new FakeDb(tables), send);
            Check("the next minute's run does not read the machines again, and says what they gave", machine.Commands.Count(c => c == ZkClient.CONNECT) == 1
                  && ((string)((Dictionary<string, object>)bodies[0]["report"])["machines"]).Contains("read 2000"));
            string again; int reached;
            Machines.Add(Cfg(), new FakeDb(tables), now.Date, new List<Punch>(), state, out again, out reached);
            Check("a machine that did not answer is left for 30 minutes", again.Contains("Site gate (91) 127.0.0.1: did not answer at"), again);
            var off = Cfg(); off.Set("machines", "read", "off");
            if (File.Exists(Program.StatePath)) File.Delete(Program.StatePath);
            bodies.Clear();
            Program.RunOnce(off, 0, new FakeDb(tables), send);
            Check("read = off leaves the machines alone", (string)((Dictionary<string, object>)bodies[0]["report"])["machines"] == "");
            File.Delete(Program.StatePath);
            Check("the machines and everybody's number are kept beside the program", File.Exists(Machines.CachePath));

            // The database will not open: the machines are still read, from the list kept, and their punches sent with the error.
            var spare = new FakeMachine(1234, punches);
            Machines.Keep(new List<Machine> { new Machine { Id = "82", Name = "Office", Address = "127.0.0.1", Port = spare.Port, Key = 1234, Direction = "in" } },
                          new Dictionary<string, Attendance.Person> { { "800030", new Attendance.Person { Number = "800030", Code = "E-30", Name = "Uma" } } });
            if (File.Exists(Program.StatePath)) File.Delete(Program.StatePath);
            bodies.Clear();
            try { Program.RunOnce(Cfg(), 0, new BrokenDb(), send); } catch (Exception) { }
            var rescued = bodies.Count > 0 ? ((System.Collections.IEnumerable)bodies[0]["punches"]).Cast<Dictionary<string, object>>().ToList() : new List<Dictionary<string, object>>();
            var errorSaid = bodies.Count > 0 ? (Dictionary<string, object>)bodies[0]["report"] : new Dictionary<string, object>();
            Check("with the database shut, today's punches still come from the machine, under the HR code",
                  rescued.Any(x => (string)x["employee_code"] == "E-30" && (string)x["device"] == "82") && ((string)errorSaid["error"]).Contains("Login failed")
                  && Convert.ToInt32(errorSaid["direct"]) == rescued.Count && rescued.Count == 2,
                  string.Join(",", rescued.Select(x => x["employee_code"] + "@" + x["time"])));
            bodies.Clear();
            try { Program.RunOnce(Cfg(), 0, new BrokenDb(), send); } catch (Exception) { }
            Check("and are not sent again the next minute", bodies.Count == 1 && ((System.Collections.ICollection)bodies[0]["punches"]).Count == 0);
            File.Delete(Program.StatePath);
            File.Delete(Machines.CachePath);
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
                  Convert.ToInt32(dailyReport["today"]) == 1 && ((string)dailyReport["software"]).Length > 0 && (int)dailyReport["version"] == 11,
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

            Machines_();

            Console.WriteLine(string.Format("{0} passed, {1} failed", passed, failed));
            return failed == 0 ? 0 : 1;
        }
    }
}
