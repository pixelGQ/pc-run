"""Tests of door.py, the way out of a build container, offline: names and the internet are played, the sockets are real."""
import asyncio
import contextlib
import http.client
import http.server
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import ipaddress
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request

loader = SourceFileLoader("door", str(Path(__file__).resolve().parent / "door.py"))
door = module_from_spec(spec_from_loader("door", loader))
loader.exec_module(door)

OWN = {ipaddress.ip_network(network) for network in ("8.8.4.4/32", "8.8.4.0/26", "2a01:4f8:1::7/128", "2a01:4f8:1::/64", "127.0.0.1/32")}


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/away":
            self.send_response(302)
            self.send_header("Location", "http://other.example:%d/" % self.server.server_address[1])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.server.seen.append((self.path, dict(self.headers)))
        body = b"x" * 300000
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.connection.settimeout(1)
        with contextlib.suppress(OSError):
            self.server.more += self.rfile.read1(65536)

    def log_message(self, *_):
        pass


class DoorTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "door"
        self.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.site.seen, self.site.more, self.port = [], b"", self.site.server_address[1]
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.names, self.asked = {}, []

    @contextlib.contextmanager
    def way(self, hosts=None, local=(), proxy="", **changed):
        """A door as the container sees it: its own copy of the program, started there, in front of the socket."""
        async def resolve(host, port):
            self.asked.append(host)
            found = self.names[host]
            return [found.pop(0)] if isinstance(found, list) else [found]
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        with unittest.mock.patch.multiple(door, **{"resolve": resolve, "own_networks": lambda: OWN, "PORTS": (80, 443, self.port), **changed}), \
                door.opened(self.folder, hosts, local, proxy) as way:
            started = subprocess.run([sys.executable, "-I", str(self.folder / "door.py"), str(self.folder / "socket"), str(port)],
                                     stdout=subprocess.PIPE, timeout=20)  # ends at once, and nothing holds its output open
            self.assertEqual(started.returncode, 0)
            self.addCleanup(subprocess.run, ["pkill", "-f", str(self.folder / "socket")])
            yield way, port

    def get(self, port, host, tunnel, path="/a?b=c", to=None):
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        self.addCleanup(client.close)
        if tunnel:
            client.set_tunnel(host, to or self.port)
            client.request("GET", path)
        else:
            client.request("GET", "http://%s:%d%s" % (host, to or self.port, path), headers={"Proxy-Connection": "keep-alive", "Host": host})
        answer = client.getresponse()
        return answer.status, len(answer.read())

    def test_only_public_addresses_of_others_are_open(self):
        for address in ("1.1.1.1", "104.16.1.34", "2606:4700::6810:122", "2a01:4f8:1:1::8", "8.8.4.64"):
            self.assertTrue(door.is_open(address, OWN), address)
        for address in ("127.0.0.1", "127.8.8.8", "0.0.0.0", "10.1.2.3", "172.17.0.1", "192.168.1.4", "169.254.169.254", "100.64.0.0",
                        "224.0.0.1", "239.1.1.1", "255.255.255.255", "240.0.0.1", "192.0.2.1", "198.18.0.1", "8.8.4.4", "8.8.4.5", "168.63.129.16", "2a01:4f8:1::8",
                        "::", "::1", "fe80::1", "fe80::1%eth0", "fc00::1", "fd7a:115c:a1e0::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:1.1.1.1", "::1.1.1.1",
                        "64:ff9b::7f00:1", "64:ff9b:1::1", "2002:7f00:1::1", "2001:0:1::1", "2001:db8::1", "fec0::1", "2a01:4f8:1::7", "2a01:4f8:1::7%eth0"):
            self.assertFalse(door.is_open(address, OWN), address)

    def test_the_addresses_of_this_machine_are_known(self):
        text = """[{"addr_info": [{"local": "5.6.7.8", "prefixlen": 26}, {"local": "2a01::9", "prefixlen": 64}, {"local": "5.6.7.9"}]}, {"ifname": "x"}, {"addr_info": [{}]},
                   {"addr_info": [{"local": "8.8.8.8", "prefixlen": 0}, {"local": "2a02::1", "prefixlen": 128}, {"local": "8.8.4.4", "address": "9.9.9.1", "prefixlen": 30}]}]"""
        with unittest.mock.patch.object(door.subprocess, "run", lambda *_, **__: unittest.mock.Mock(stdout=text)):
            self.assertEqual(set(map(str, door.own_networks())), {
                "5.6.7.8/32", "5.6.7.0/26", "2a01::9/128", "2a01::/64", "5.6.7.9/32", "8.8.8.8/32", "2a02::1/128", "2a02::/64", "8.8.4.4/32", "9.9.9.0/30"})

    def test_without_the_addresses_of_this_machine_nothing_is_open(self):
        self.names["site.example"] = "1.1.1.1"
        for text in ("[]", "{}", '[{"ifname": "x"}]', '[{"addr_info": []}, {"addr_info": [{}]}]'):
            with self.subTest(text), unittest.mock.patch.object(door.subprocess, "run", lambda *_, **__: unittest.mock.Mock(stdout=text)):
                self.assertRaisesRegex(OSError, "names no address", door.own_networks)

        def fails():
            raise OSError("ip names no address of this machine")
        with self.way(own_networks=fails) as (_, port):
            self.assertEqual(self.get(port, "site.example", False), (502, 0))

    def test_a_download_goes_through_with_and_without_a_tunnel(self):
        self.names["site.example"] = "127.0.0.1"
        with self.way(is_open=lambda address, own: address == "127.0.0.1") as (way, port):
            for tunnel in (True, False):
                self.assertEqual(self.get(port, "site.example", tunnel), (200, 300000))
        (_, _), (path, fields) = self.site.seen
        self.assertEqual(path, "/a?b=c")
        self.assertEqual((fields["Host"], fields["Connection"], "Proxy-Connection" in fields), ("site.example", "close", False))
        self.assertEqual(way.refused, [])

    def test_requests_sent_ahead_do_not_cut_the_answer(self):
        """apt sends several at once over one connection."""
        self.names["site.example"] = "127.0.0.1"
        with self.way(is_open=lambda *_: True) as (_, port), socket.create_connection(("127.0.0.1", port), 20) as raw:
            raw.sendall(b"".join(b"GET http://site.example:%d/%d HTTP/1.1\r\nHost: site.example\r\n\r\n" % (self.port, number) for number in range(10)))
            got = b""
            while part := raw.recv(65536):
                got += part
        self.assertEqual((len(got.split(b"\r\n\r\n", 1)[1]), [path for path, _ in self.site.seen]), (300000, ["/0"]))
        self.assertEqual(self.site.more, b"")

    def test_a_name_that_leads_here_or_into_a_private_network_is_refused(self):
        self.names |= {"own.example": "127.0.0.1", "public-own.example": "8.8.4.4", "tailnet.example": "100.64.0.0", "home.example": "192.168.1.4", "six.example": "::1",
                       "127.0.0.1": "127.0.0.1"}
        with self.way() as (way, port):
            for host in self.names:
                self.assertEqual(self.get(port, host, False), (403, 0), host)
                with self.assertRaisesRegex(OSError, "403"):
                    self.get(port, host, True)
        self.assertEqual(self.site.seen, [])
        self.assertIn("own.example (no public address)", way.refused)

    def test_a_build_with_a_list_of_hosts_reaches_no_other_and_asks_for_none(self):
        self.names |= dict.fromkeys(("site.example", "SITE.example.", "other.example", "sub.site.example", "127.0.0.1"), "127.0.0.1")
        with self.way({"Site.example."}, is_open=lambda *_: True) as (way, port):
            for tunnel in (True, False):
                self.assertEqual(self.get(port, "site.example", tunnel), (200, 300000))
                self.assertEqual(self.get(port, "SITE.example.", tunnel), (200, 300000))
            asked = list(self.asked)
            for host in ("other.example", "sub.site.example", "site.example.other.example", "127.0.0.1"):
                self.assertEqual(self.get(port, host, False), (403, 0), host)
                with self.assertRaisesRegex(OSError, "403"):
                    self.get(port, host, True)
            self.assertEqual((self.asked, len(self.site.seen)), (asked, 4))  # not even its address was asked for
            self.assertIn("other.example (not among the agreed places)", way.refused)
            # A server that sends a download on to elsewhere makes a new request of it.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": "http://127.0.0.1:%d" % port}))
            with self.assertRaises(urllib.error.HTTPError) as refused:
                opener.open("http://site.example:%d/away" % self.port, timeout=20)
            self.assertEqual((refused.exception.code, self.asked[len(asked):]), (403, ["site.example"]))
            refused.exception.close()
        with self.way((), is_open=lambda *_: True) as (_, port):  # an empty list opens nothing
            self.assertEqual(self.get(port, "site.example", False), (403, 0))

    def test_the_address_that_was_looked_at_is_the_one_that_is_called(self):
        """A name that says something else the second time does not get past the look."""
        self.names["twice.example"] = ["93.184.216.34", "127.0.0.1"]
        called = []

        async def call(address, port):
            called.append(address)
            raise OSError
        with self.way() as (way, port), unittest.mock.patch.object(door.asyncio, "open_connection", call):
            self.assertEqual(self.get(port, "twice.example", False)[0], 502)
        self.assertEqual((called, self.asked), (["93.184.216.34"], ["twice.example"]))

    def test_a_dead_address_of_a_name_costs_no_time(self):
        self.names["site.example"] = "127.0.0.1"
        real = asyncio.open_connection

        async def call(address, port):
            if address != "127.0.0.1":
                await asyncio.sleep(60)
            return await real("127.0.0.1", port)

        async def several(host, port):
            return ["2001:db8::1", "192.0.2.1", "127.0.0.1"]
        with self.way(is_open=lambda *_: True, resolve=several) as (_, port), unittest.mock.patch.object(door.asyncio, "open_connection", call):
            clock = time.monotonic()
            self.assertEqual(self.get(port, "site.example", True)[0], 200)
            self.assertLess(time.monotonic() - clock, 5)

    def test_only_the_ports_of_downloads_are_open(self):
        self.names["site.example"] = "127.0.0.1"
        with self.way(PORTS=(80, 443), is_open=lambda *_: True) as (way, port):
            for to in (22, 445, self.port):
                self.assertEqual(self.get(port, "site.example", False, to=to)[0], 403)
        self.assertEqual((self.asked, self.site.seen), ([], []))
        self.assertIn("site.example (port 22)", way.refused)

    def test_nonsense_and_silence_stop_nothing(self):
        self.names["site.example"] = "127.0.0.1"
        with self.way(is_open=lambda *_: True, HEAD_SECONDS=1) as (way, port):
            silent = socket.create_connection(("127.0.0.1", port), 20)
            self.addCleanup(silent.close)
            for text in (b"\r\n\r\n", b"POST http://site.example/ HTTP/1.1\r\n\r\n", b"CONNECT nothing HTTP/1.1\r\n\r\n", b"GET ftp://site.example/ HTTP/1.1\r\n\r\n",
                         b"GET /door HTTP/1.1\r\n\r\n", b"\xff" * 200000):
                with socket.create_connection(("127.0.0.1", port), 20) as raw, contextlib.suppress(OSError):
                    raw.sendall(text)
                    self.assertIn(raw.recv(100)[:12], (b"HTTP/1.1 502", b""), text[:20])
            self.assertIn(silent.recv(100)[:12], (b"HTTP/1.1 502", b""))
            self.assertEqual(self.get(port, "site.example", True)[0], 200)

    def test_a_long_download_is_not_cut_and_silence_is(self):
        """For longer than the limit the client says nothing. The other side ends, as some do, when it sees the client's end."""
        self.names["slow.example"] = "127.0.0.1"
        with socket.create_server(("127.0.0.1", 0)) as listener:
            def slow():
                for quiet in (False, True):
                    side, _ = listener.accept()
                    with side:
                        side.recv(100)
                        side.setblocking(False)
                        for _ in range(0 if quiet else 10):
                            time.sleep(0.3)
                            with contextlib.suppress(BlockingIOError):
                                if side.recv(1) == b"":
                                    return
                            side.sendall(b"x" * 1000)
                        if quiet:
                            side.settimeout(20)
                            side.recv(1)
            threading.Thread(target=slow, daemon=True).start()
            to = listener.getsockname()[1]
            with self.way(is_open=lambda *_: True, PORTS=(to,), IDLE_SECONDS=1) as (_, port):
                for length in (10000, 0):
                    with socket.create_connection(("127.0.0.1", port), 20) as raw:
                        raw.sendall(b"CONNECT slow.example:%d HTTP/1.1\r\n\r\n" % to)
                        self.assertEqual(raw.recv(39), b"HTTP/1.1 200 Connected\r\n\r\n")
                        raw.sendall(b"go")
                        got, clock = b"", time.monotonic()
                        while part := raw.recv(65536):
                            got += part
                        self.assertEqual(len(got), length)
                        self.assertLess(time.monotonic() - clock, 10)

    def test_too_many_connections_are_refused_and_silent_ones_hold_up_no_end(self):
        with self.way(CONNECTIONS=2) as (_, port):
            silent = [socket.create_connection(("127.0.0.1", port), 20) for _ in range(2)]
            time.sleep(1)
            with socket.create_connection(("127.0.0.1", port), 5) as third:
                self.assertEqual(third.recv(100)[:12], b"HTTP/1.1 503")
            clock = time.monotonic()
        self.assertLess(time.monotonic() - clock, 5)
        for one in silent:
            one.close()

    def test_only_a_named_place_of_the_local_network_is_open(self):
        self.names |= {"registry.home": "127.0.0.1", "other.home": "127.0.0.1"}
        with self.way(local=["Registry.home:%d" % self.port], PORTS=(80, 443)) as (way, port):
            for tunnel in (True, False):
                self.assertEqual(self.get(port, "registry.home", tunnel), (200, 300000))
            self.assertEqual(self.get(port, "registry.home", False, to=443)[0], 403)
            self.assertEqual(self.get(port, "other.home", False)[0], 403)
        with self.way({"site.example"}, local=["registry.home:%d" % self.port]) as (_, port):  # it opens no host that nobody agreed to
            self.assertEqual(self.get(port, "registry.home", False)[0], 403)
        self.assertEqual(door.Door("/x", None, ["a.home", "b.home:80"]).local, {"a.home:443", "b.home:80"})

    def test_behind_the_proxy_of_a_company_only_agreed_hosts_are_asked_of_it(self):
        self.names["registry.home"] = "127.0.0.1"
        asked = []
        with socket.create_server(("127.0.0.1", 0)) as listener:
            def proxy():
                while True:
                    try:
                        side, _ = listener.accept()
                    except OSError:
                        return
                    head = side.recv(1000)
                    asked.append(head.split(b"\r\n")[0])
                    if b"denied" in head:
                        side.sendall(b"HTTP/1.1 407 Who are you\r\n\r\n")
                    else:
                        side.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                        with socket.create_connection(("127.0.0.1", self.port)) as other:
                            other.sendall(side.recv(1000))
                            while part := other.recv(65536):
                                side.sendall(part)
                    side.close()
            threading.Thread(target=proxy, daemon=True).start()
            with self.way({"site.example", "denied.example", "registry.home"}, ["registry.home:%d" % self.port], "http://127.0.0.1:%d" % listener.getsockname()[1]) as (way, port):
                self.assertEqual(self.get(port, "site.example", False), (200, 300000))
                self.assertEqual(self.get(port, "denied.example", False)[0], 403)
                self.assertEqual(self.get(port, "other.example", False)[0], 403)
                self.assertEqual(self.asked, [])  # the proxy knows the names, not this machine
                self.assertEqual(self.get(port, "registry.home", False), (200, 300000))
            self.assertEqual(asked, [b"CONNECT site.example:%d HTTP/1.1" % self.port, b"CONNECT denied.example:%d HTTP/1.1" % self.port])
            self.assertIn("denied.example (the proxy says HTTP/1.1 407 Who are you)", way.refused)
        self.assertRaises(ValueError, door.Door, "/x", None, (), "http://127.0.0.1:1")

    def test_a_container_that_may_not_use_the_socket_says_so_before_the_recipe(self):
        with door.opened(self.folder) as way:
            words = [word.replace(door.INSIDE + "/", str(self.folder) + "/") for word in way.command("echo", "ran")]
        done = subprocess.run(words, capture_output=True, text=True, timeout=20)  # nobody answers there any more
        self.assertEqual((done.returncode, done.stdout), (door.UNREACHED, ""))

    def test_the_way_is_closed_when_the_build_ends(self):
        self.names["site.example"] = "127.0.0.1"
        with self.way(is_open=lambda *_: True) as (_, port):
            pass
        clock = time.monotonic()
        with socket.socket(socket.AF_UNIX) as late, self.assertRaises(OSError):
            late.connect(str(self.folder / "socket"))
        self.assertLess(time.monotonic() - clock, 5)

    def test_the_container_gets_no_network_and_nothing_writable(self):
        words = door.Door("/x/door").flags()
        self.assertEqual(words[:4], ["--network", "none", "--mount", "type=bind,src=/x/door,dst=/door,readonly"])
        self.assertEqual({word.split("=")[0] for word in words[4:] if "=" in word}, set(door.VARIABLES))


if __name__ == "__main__":
    unittest.main()
