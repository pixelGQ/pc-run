// pc-run-relay.exe: joins connections to 127.0.0.1 on the PC with one port of pc-run's guest (a Hyper-V socket).
// It also watches over the guest while that runs:
// - it tells the agent how much of the processors is in use and whether a neighbour, a VM that goes first, runs, so
//   that the jobs take only what is left; and whether the guest could have another size now;
// - a neighbour is about to start and only our guest's memory is missing: it turns our guest off;
// - our guest has not answered for four minutes: it turns it off.
// With a second port, for a program in the tray, it also hands on the agent's list of jobs: whoever connects there gets the last one and is
// closed. Nothing is read from that port, so nobody without the key gives an order.
// pc-run reaches it through ssh -W; ssh commands cannot carry it, because PowerShell, the PC's login shell,
// reads their input itself. It listens on the loopback address only and ends ten minutes after the last connection,
// but never before the guest.
//   pc-run-relay.exe <loopback port> <guest port> <GB of our guest, least> <most> <GB of memory that stay free>
//     <GB of the commit limit that stay free> <neighbours: name|folder|files|GB;...> <port for the list, or 0>
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

class HvEndPoint : EndPoint {
    readonly Guid vm, service;
    public HvEndPoint(Guid vm, Guid service) { this.vm = vm; this.service = service; }
    public override AddressFamily AddressFamily { get { return (AddressFamily)34; } }
    public override SocketAddress Serialize() {
        // SOCKADDR_HV: family, reserved, VM id, service id (the vsock port in Microsoft's template).
        SocketAddress address = new SocketAddress((AddressFamily)34, 36);
        byte[] v = vm.ToByteArray(), s = service.ToByteArray();
        for (int i = 0; i < 16; i++) { address[4 + i] = v[i]; address[20 + i] = s[i]; }
        return address;
    }
}

class Relay {
    static int open;
    static Guid vm, service;
    static string folder;
    static volatile bool running;
    const long GB = 1L << 30;
    // Memory is what a neighbour wants to find free before it starts; 0 for one that does not announce itself by a file.
    struct Neighbour { public string Name, Folder, Files; public long Memory; }
    static Neighbour[] neighbours;
    // How host.ps1 chooses our guest's size: what is free, less what stays, between smallest and largest. Of the commit
    // limit commitLess may be used that has to stay free of the memory.
    static long smallest, largest, stays, commitLess, forNeighbour;
    enum Answer { Off, Silent, Heard }
    // The list as a frame for the second port, and its age. One that is older than some of the relay's rounds is none.
    static int listPort;
    static byte[] list;
    static Stopwatch listAge = new Stopwatch();
    const int LargestList = 256 * 1024;

    [StructLayout(LayoutKind.Sequential)]
    struct Memory { public uint Size, Load; public ulong Total, Free, CommitLimit, FreeCommit, F5, F6, F7; }
    [DllImport("kernel32.dll")]
    static extern bool GlobalMemoryStatusEx(ref Memory memory);

    // The guest's agent needs some seconds after the VM started; the caller ends the wait by leaving.
    // Without a running VM Windows refuses at once, and so does this.
    static Socket Reach(Socket caller) {
        Stopwatch clock = Stopwatch.StartNew();
        while (clock.Elapsed.TotalSeconds < 60) {
            Socket guest = new Socket((AddressFamily)34, SocketType.Stream, (ProtocolType)1);
            // While the guest still boots, a plain Connect hangs for half a minute.
            guest.Blocking = false;
            try { guest.Connect(new HvEndPoint(vm, service)); } catch (SocketException) { }
            if (guest.Poll(500000, SelectMode.SelectWrite)) { guest.Blocking = true; return guest; }
            bool refused = guest.Poll(0, SelectMode.SelectError);
            guest.Close();
            if (refused) return null;
            if (caller.Poll(100000, SelectMode.SelectRead) && caller.Available == 0) return null;
        }
        return null;
    }

    // Copies until one end leaves or the other direction is over: done belongs to both directions of a connection.
    static void Copy(Socket from, Socket to, bool[] done) {
        byte[] buffer = new byte[65536];
        try {
            while (!Volatile.Read(ref done[0])) {
                if (!from.Poll(250000, SelectMode.SelectRead)) continue;
                int n = from.Receive(buffer);
                if (n == 0) break;
                for (int sent = 0; sent < n; ) sent += to.Send(buffer, sent, n - sent, SocketFlags.None);
            }
        } catch (SocketException) { }
        Volatile.Write(ref done[0], true);
    }

    static void Serve(object state) {
        Socket caller = (Socket)state, guest = null;
        try {
            guest = Reach(caller);
            if (guest == null) return;
            bool[] done = new bool[1];
            Thread back = new Thread(delegate() { Copy(guest, caller, done); });
            back.IsBackground = true;
            back.Start();
            Copy(caller, guest, done);
            back.Join();
        } catch (Exception) {
        } finally {
            // Either end leaving ends the job. A socket is closed only when no thread reads from it any more: closed in the
            // middle of a read, Windows drops what sshd has not taken yet, the last part of large results.
            if (guest != null) guest.Close();
            caller.Close();
            Interlocked.Decrement(ref open);
        }
    }

    // Every running guest has one vmwp process. Two: ours and somebody else's.
    static bool OtherGuest() {
        Process[] guests = Process.GetProcessesByName("vmwp");
        foreach (Process guest in guests) guest.Dispose();
        return guests.Length > 1;
    }

    // A neighbour gets the strict share of the processors, any other guest does not. Get-VM costs a PowerShell, so it is
    // asked only when a guest came or went, and once more ten seconds later, when a machine that was just starting has
    // its state. No answer counts as a neighbour.
    static string guestsSeen = "";
    static bool beside;
    static Stopwatch askAgain;
    static bool BesideNeighbour() {
        List<string> ids = new List<string>();
        foreach (Process guest in Process.GetProcessesByName("vmwp")) {
            ids.Add(guest.Id.ToString());
            guest.Dispose();
        }
        ids.Sort();
        string now = string.Join(" ", ids.ToArray());
        bool changed = now != guestsSeen;
        if (changed || (askAgain != null && askAgain.Elapsed.TotalSeconds > 10)) {
            beside = ids.Count > 1 && NeighbourIsOn();
            guestsSeen = now;
            askAgain = changed ? Stopwatch.StartNew() : null;
        }
        return beside;
    }

    static bool NeighbourIsOn() {
        if (neighbours.Length == 0) return false;
        return PowerShell(
            "@(Get-VM | Where-Object { $_.State -ne 'Off' -and $_.Name -in '" +
            string.Join("', '", Array.ConvertAll(neighbours, delegate(Neighbour one) { return one.Name; })) + "' }).Count") != "0";
    }

    // Windows gives out no more than its commit limit (memory and page file): what is shorter counts, as in host.ps1.
    // less: how much more of that limit may be used than of the memory; for a neighbour nothing.
    static long FreeMemory(long less) {
        Memory memory = new Memory();
        memory.Size = (uint)Marshal.SizeOf(typeof(Memory));
        return GlobalMemoryStatusEx(ref memory) ? Math.Min((long)memory.Free, (long)memory.FreeCommit + less) : long.MaxValue / 2;
    }

    // Windows' counters by their English names, whatever its language is. "Total Run Time" counts every guest and Windows.
    [DllImport("pdh.dll")] static extern int PdhOpenQuery(IntPtr source, IntPtr data, out IntPtr query);
    [DllImport("pdh.dll", CharSet = CharSet.Unicode)]
    static extern int PdhAddEnglishCounterW(IntPtr query, string path, IntPtr data, out IntPtr counter);
    [DllImport("pdh.dll")] static extern int PdhCollectQueryData(IntPtr query);
    [DllImport("pdh.dll")] static extern int PdhGetFormattedCounterValue(IntPtr counter, uint format, IntPtr type, out Value value);
    [StructLayout(LayoutKind.Explicit)]
    struct Value { [FieldOffset(0)] public uint Status; [FieldOffset(8)] public double Number; }
    static IntPtr query, load;

    // Processors in use since the last call, in tenths of one. Unknown counts as all of them: the jobs get the floor.
    static byte InUse() {
        Value value;
        if (query == IntPtr.Zero) {
            if (PdhOpenQuery(IntPtr.Zero, IntPtr.Zero, out query) != 0) return 255;
            PdhAddEnglishCounterW(query, "\\Hyper-V Hypervisor Logical Processor(_Total)\\% Total Run Time", IntPtr.Zero, out load);
            PdhCollectQueryData(query);
            return 255;
        }
        if (PdhCollectQueryData(query) != 0 || PdhGetFormattedCounterValue(load, 0x200, IntPtr.Zero, out value) != 0 ||
            value.Status > 1) return 255;
        return (byte)Math.Min(255, Math.Max(0, value.Number / 10 * Environment.ProcessorCount));
    }

    static string PowerShell(string command) {
        ProcessStartInfo start = new ProcessStartInfo("powershell.exe", "-NoProfile -NonInteractive -Command \"" + command + "\"");
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        using (Process child = Process.Start(start)) {
            if (!child.WaitForExit(60000)) { child.Kill(); return ""; }
            return child.StandardOutput.ReadToEnd().Trim();
        }
    }

    static Neighbour[] ReadNeighbours(string list) {
        return Array.ConvertAll(list.Split(new char[] { ';' }, StringSplitOptions.RemoveEmptyEntries), delegate(string item) {
            string[] part = item.Split('|');
            return new Neighbour { Name = part[0], Folder = part[1], Files = part[2], Memory = long.Parse(part[3]) * GB };
        });
    }

    // Such a neighbour writes a file just before it asks for memory. Only file names are read here.
    static bool Announced(Neighbour neighbour) {
        if (!Directory.Exists(neighbour.Folder)) return false;
        foreach (string file in Directory.GetFiles(neighbour.Folder, neighbour.Files)) {
            if ((DateTime.UtcNow - File.GetLastWriteTimeUtc(file)).TotalMinutes < 15) return true;
        }
        return false;
    }

    // What host.ps1 gave our guest at its start. Without a note it was one from before, with the smallest size.
    static long WeHold() {
        int megabytes;
        try {
            string text = File.ReadAllText(Path.Combine(folder, "guest-memory"));
            return int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out megabytes) ? megabytes * (GB / 1024) : smallest;
        } catch (Exception) { return smallest; }
    }

    // Whether a start now would give our guest clearly more or less than it has. The agent restarts for it when it is idle.
    static bool AnotherSize() {
        long held = WeHold();
        long could = FreeMemory(commitLess) + held - stays;
        if (forNeighbour > 0) could = Math.Min(could, FreeMemory(0) + held - forNeighbour);
        could = Math.Min(largest, Math.Max(smallest, could));
        return Math.Abs(could - held) >= 3 * GB / 2;
    }

    static Stopwatch neighbourSeen, otherSeen, shortSince;

    // Get-VM costs a PowerShell of a second or two. A neighbour can wait minutes for its turn, so "one runs" holds ten seconds.
    static bool NeighbourRuns() {
        if (neighbourSeen != null && neighbourSeen.Elapsed.TotalSeconds < 10) return true;
        bool runs = NeighbourIsOn();
        neighbourSeen = runs ? Stopwatch.StartNew() : null;
        return runs;
    }

    // Only our memory is missing for a neighbour. One that runs now gives its own back before the next one starts, and
    // Windows needs some seconds for that: after another guest the memory must stay short for four.
    static bool MustLeave() {
        if (OtherGuest()) otherSeen = Stopwatch.StartNew();
        long free = FreeMemory(0), weHold = WeHold();
        bool missing = Array.Exists(neighbours, delegate(Neighbour one) {
            return free < one.Memory && free + weHold >= one.Memory && Announced(one);
        });
        if (!missing || (OtherGuest() && NeighbourRuns())) {
            shortSince = null;
            return false;
        }
        if (shortSince == null) shortSince = Stopwatch.StartNew();
        return otherSeen == null || otherSeen.Elapsed.TotalSeconds > 15 || shortSince.Elapsed.TotalSeconds >= 4;
    }

    // A frame of the agent's protocol: a letter, the length, the bytes.
    static void Send(Socket guest, char kind, byte[] data) {
        byte[] frame = new byte[5 + data.Length];
        frame[0] = (byte)kind;
        frame[4] = (byte)data.Length;
        data.CopyTo(frame, 5);
        for (int sent = 0; sent < frame.Length; ) sent += guest.Send(frame, sent, frame.Length - sent, SocketFlags.None);
    }

    static byte[] Exactly(Socket guest, int count) {
        byte[] data = new byte[count];
        for (int have = 0, n; have < count; have += n) {
            n = guest.Receive(data, have, count - have, SocketFlags.None);
            if (n == 0) return null;
        }
        return data;
    }

    static void Keep(byte[] frame) {
        lock (listAge) { list = frame; listAge.Restart(); }
    }

    static byte[] FreshList() {
        lock (listAge) return listAge.Elapsed.TotalSeconds < 15 ? list : null;
    }

    // The agent's answer to a word that asked for the list. An agent from before closes instead.
    static void TakeList(Socket guest) {
        byte[] head = Exactly(guest, 5);
        if (head == null || head[0] != 'L' || head[1] != 0) return;
        int length = head[2] * 65536 + head[3] * 256 + head[4];
        byte[] body = length > LargestList ? null : Exactly(guest, length);
        if (body == null) return;
        byte[] frame = new byte[5 + length];
        head[0] = (byte)'H';
        head.CopyTo(frame, 0);
        body.CopyTo(frame, 5);
        Keep(frame);
    }

    // One after the other: the list fits into the buffer of the connection, so nobody holds up the next one by reading slowly.
    static void HandOutList() {
        TcpListener listener = new TcpListener(IPAddress.Loopback, listPort);
        listener.ExclusiveAddressUse = true;
        try { listener.Start(16); } catch (SocketException) { return; }  // somebody else has the port: the jobs matter more
        while (true) {
            try {
                using (Socket caller = listener.AcceptSocket()) {
                    byte[] frame = FreshList();
                    if (frame == null) continue;
                    caller.SendBufferSize = LargestList + 5;
                    caller.SendTimeout = 2000;
                    for (int sent = 0; sent < frame.Length; ) sent += caller.Send(frame, sent, frame.Length - sent, SocketFlags.None);
                    caller.Shutdown(SocketShutdown.Send);
                }
            } catch (SocketException) { Thread.Sleep(100); }
        }
    }

    static string Hex(byte[] data) { return BitConverter.ToString(data).Replace("-", "").ToLowerInvariant(); }

    // What agent.py calls proof(): the agent takes the relay's word only from who has the key. host.ps1 puts the key
    // beside this program, together with the boot CD that holds the same one.
    static string Proof(string key, string ours, string theirs, string version) {
        using (HMACSHA256 hash = new HMACSHA256(Encoding.ASCII.GetBytes(key))) {
            return Hex(hash.ComputeHash(Encoding.ASCII.GetBytes("pc-run relay\0" + ours + "\0" + theirs + "\0" + version)));
        }
    }

    // On a connection of its own: C and a random value, the agent's greeting, A and the proof, then B: the word, the
    // processors in use and whether our guest could have another size now. An agent that answers is alive, whatever it
    // thinks of the key. So is one that closes the connection, as it does when too many are waiting that have not shown
    // the key. Only no answer in time is silence.
    static Answer Tell(byte word) {
        bool reached = false;
        try {
            using (Socket guest = new Socket((AddressFamily)34, SocketType.Stream, (ProtocolType)1)) {
                guest.Blocking = false;
                try { guest.Connect(new HvEndPoint(vm, service)); } catch (SocketException) { }
                if (!guest.Poll(500000, SelectMode.SelectWrite)) {
                    return guest.Poll(0, SelectMode.SelectError) ? Answer.Off : Answer.Silent;
                }
                guest.Blocking = true;
                guest.ReceiveTimeout = 5000;
                reached = true;
                byte[] random = new byte[32];
                using (RandomNumberGenerator source = RandomNumberGenerator.Create()) source.GetBytes(random);
                string ours = Hex(random);
                Send(guest, 'C', Encoding.ASCII.GetBytes(ours));
                byte[] head = Exactly(guest, 5);
                if (head == null || head[0] != 'H' || head[1] != 0 || head[2] != 0) return Answer.Heard;
                byte[] body = Exactly(guest, head[3] * 256 + head[4]);
                if (body == null) return Answer.Heard;
                try {
                    string greeting = Encoding.ASCII.GetString(body);
                    string theirs = Regex.Match(greeting, "\"nonce\": \"([0-9a-f]{64})\"").Groups[1].Value;
                    string version = Regex.Match(greeting, "\"version\": \"([0-9a-f]{16})\"").Groups[1].Value;
                    string key = File.ReadAllText(Path.Combine(folder, "key")).Trim();
                    Send(guest, 'A', Encoding.ASCII.GetBytes(Proof(key, ours, theirs, version)));
                    Send(guest, 'B', new byte[] { word, InUse(), (byte)(AnotherSize() ? 1 : 0), (byte)(listPort > 0 ? 1 : 0) });
                    if (listPort > 0) TakeList(guest);
                    guest.Receive(random);  // the agent reads the word and closes
                } catch (Exception) { }
                return Answer.Heard;
            }
        } catch (SocketException error) {
            return reached && error.SocketErrorCode != SocketError.TimedOut ? Answer.Heard : Answer.Silent;
        }
    }

    static void Watch() {
        Stopwatch silent = new Stopwatch(), leaving = new Stopwatch(), told = Stopwatch.StartNew();
        while (true) {
            Thread.Sleep(1000);
            try {
                bool leave = running && MustLeave();
                if (leave) {
                    leaving.Start();
                } else {
                    leaving.Reset();
                    // A new guest starts without a limit, so the word is repeated and not only sent on a change.
                    if (told.ElapsedMilliseconds < 3000) continue;
                }
                Answer answer = Tell((byte)(leave ? 2 : BesideNeighbour() ? 1 : 0));
                told.Restart();
                running = answer != Answer.Off;
                if (!running) Keep(null);
                // The mark a neighbour may also leave itself: pc-run waits before it starts the guest again.
                if (leave && running) File.WriteAllText(Path.Combine(folder, "hold"), "");
                if (answer == Answer.Silent) silent.Start(); else silent.Reset();
                if (running && (silent.Elapsed.TotalMinutes >= 4 || leaving.Elapsed.TotalSeconds >= 8)) {
                    PowerShell("Get-VM -Id '" + vm + "' | Stop-VM -TurnOff -Force");
                    silent.Reset();
                    leaving.Reset();
                }
            } catch (Exception) { }
        }
    }

    static int Main(string[] args) {
        folder = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        vm = new Guid(File.ReadAllText(Path.Combine(folder, "vmid")).Trim());
        smallest = long.Parse(args[2]) * GB;
        largest = long.Parse(args[3]) * GB;
        stays = long.Parse(args[4]) * GB;
        commitLess = stays - long.Parse(args[5]) * GB;
        neighbours = ReadNeighbours(args[6]);
        listPort = args.Length > 7 ? int.Parse(args[7]) : 0;  // a command from before an update names none
        foreach (Neighbour one in neighbours) forNeighbour = Math.Max(forNeighbour, one.Memory);
        service = new Guid(uint.Parse(args[1]).ToString("x8") + "-facb-11e6-bd58-64006a7986d3");
        TcpListener listener = new TcpListener(IPAddress.Loopback, int.Parse(args[0]));
        listener.ExclusiveAddressUse = true;
        try { listener.Start(64); } catch (SocketException) { return 1; }
        Thread watch = new Thread(Watch);
        watch.IsBackground = true;
        watch.Start();
        if (listPort > 0) {
            Thread lists = new Thread(HandOutList);
            lists.IsBackground = true;
            lists.Start();
        }
        Stopwatch idle = Stopwatch.StartNew();
        while (open > 0 || running || idle.Elapsed.TotalMinutes < 10) {
            if (!listener.Server.Poll(1000000, SelectMode.SelectRead)) {
                if (open > 0) idle.Restart();
                continue;
            }
            Socket caller = listener.AcceptSocket();
            // Far more than jobs can wait. Who comes without the key is cut by the agent after some seconds.
            if (open >= 100) { caller.Close(); continue; }
            caller.NoDelay = true;
            Interlocked.Increment(ref open);
            idle.Restart();
            Thread thread = new Thread(Serve);
            thread.IsBackground = true;
            thread.Start(caller);
        }
        return 0;
    }
}
