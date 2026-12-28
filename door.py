"""The only way out of a build container: a small proxy for http and https to public addresses, over a Unix socket.

The container has no network at all. This file runs twice: beside docker, where opened() answers on a socket in a folder that the
container sees read-only, and in the container, where the tools find a proxy on 127.0.0.1 that hands everything to that socket.
So what runs in a build reaches the internet, but not this machine, its other containers or the networks that its cards are in. A name is
resolved here, once, and the connection goes to the address that was looked at. A build may also have a list of the only hosts
that are open to it: then no fault in reading a lock file lets it fetch from elsewhere.

Two settings of config.json change that: "build_local" names single places of the local network, and with "build_proxy" all goes
through a company's proxy, which then resolves the names; so there each build needs its list."""
import asyncio
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time

INSIDE = "/door"  # the folder in the container
PORT = 3128  # of the proxy in the container
PORTS = 80, 443  # any other one is no download
CONNECTIONS = 200  # at once, two open files each; pnpm alone may want 192
UNREACHED = 97  # how the container ends when it cannot use the socket
HEAD_SECONDS, CONNECT_SECONDS, IDLE_SECONDS, CLOSE_SECONDS = 30, 15, 300, 10
NEXT_SECONDS = 0.3  # until the next address of a name is called too
PROXY = "http://127.0.0.1:%d" % PORT
VARIABLES = {  # All of them, or Docker would put in those of ~/.docker/config.json, with the password if one is in them.
             **{name: PROXY for way in ("http_proxy", "https_proxy", "ftp_proxy", "all_proxy") for name in (way, way.upper())},
             **{name: "localhost,127.0.0.1,::1" for name in ("no_proxy", "NO_PROXY")},
             "NODE_USE_ENV_PROXY": "1", "ELECTRON_GET_USE_PROXY": "1"}


CLOUD = ipaddress.ip_address("168.63.129.16")  # Azure's own service for the machines in it, at an address that looks public


class Closed(Exception):
    """An address that a build may not reach."""


def own_networks():
    """Each address of this machine, and the networks that its cards are in: with IPv6, and on a rented server, the neighbours there have
    public addresses. Without the list nothing is open. A network that only a route leads to is not in it."""
    listed = json.loads(subprocess.run(["ip", "-j", "addr"], check=True, stdout=subprocess.PIPE, timeout=10).stdout)
    own = set()
    for item in (item for card in listed for item in card.get("addr_info", []) if "local" in item):
        own.add(ipaddress.ip_network(item["local"]))
        length = item.get("prefixlen", 0)
        if ":" in item["local"]:  # an address from DHCPv6 comes with 128, and its neighbours are in the same 64
            length = min(length or 64, 64)
        if length:  # 0 would be everybody. "address" is the other end of a tunnel, and then the length is of its network
            own.add(ipaddress.ip_network("%s/%d" % (item.get("address", item["local"]), length), strict=False))
    if not own:
        raise OSError("ip names no address of this machine")
    return own


def is_open(address, own):
    """Whether it is a public address of somebody else, outside of our own networks. IPv6 only from the range given out to networks, and without the forms that
    carry an IPv4 address in them, which another machine would unpack (is_global knows those in it); none that names a card of this machine."""
    address = ipaddress.ip_address(address)
    if any(address in network for network in own) or address == CLOUD or not address.is_global or address.is_multicast or address.is_reserved:
        return False
    if address.version == 4:
        return True
    return address in ipaddress.ip_network("2000::/3") and not address.scope_id


def plain_host(name):
    return name.lower().removesuffix(".")


async def resolve(host, port):
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(item[4][0] for item in found))


async def connect(host, port, rules):
    """rules: the Door, with its hosts, places of the local network and proxy."""
    name = plain_host(host)
    local = "%s:%d" % (name, port) in rules.local
    if port not in PORTS and not local:
        raise Closed("port %d" % port)
    if rules.hosts is not None and name not in rules.hosts:  # before anybody is asked for its address
        raise Closed("not among the agreed places")
    if rules.proxy and not local:
        return await through(rules.proxy, name, port)
    own = await asyncio.to_thread(own_networks)
    addresses = [address for address in await resolve(host, port) if local or is_open(address, own)]
    if not addresses:
        raise Closed("no public address")
    return await first_to_answer(addresses, port)


async def through(proxy, host, port):
    """A connection that the company's proxy makes. It knows more names than the internet does, so only agreed ones get here."""
    reader, writer = await asyncio.wait_for(asyncio.open_connection(*proxy), CONNECT_SECONDS)
    try:
        writer.write(("CONNECT %s:%d HTTP/1.1\r\nHost: %s:%d\r\n\r\n" % (host, port, host, port)).encode("ascii"))
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_SECONDS)
        if not head.startswith((b"HTTP/1.1 200", b"HTTP/1.0 200")):
            raise Closed("the proxy says %s" % ascii(head.split(b"\r\n")[0].decode("latin1"))[1:-1][:60])
    except BaseException:
        writer.close()
        raise
    return reader, writer


async def first_to_answer(addresses, port):
    """One of several addresses may be dead, as with Ubuntu's archive. So the next one is called after a moment, beside those before it."""
    async def call(address, delay):
        await asyncio.sleep(delay)
        return await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_SECONDS)
    calls = {asyncio.ensure_future(call(address, number * NEXT_SECONDS)) for number, address in enumerate(addresses[:8])}
    try:
        while calls:
            done, calls = await asyncio.wait(calls, return_when=asyncio.FIRST_COMPLETED)
            answered = [one.result() for one in done if not one.exception()]
            for _, spare in answered[1:]:
                spare.close()
            if answered:
                return answered[0]
        raise OSError("no answer")
    finally:
        for one in calls:
            one.cancel()


class Clock:
    """When something last came through a connection, in either direction: a long download is silent in the other one."""
    def __init__(self):
        self.start()

    def start(self):
        self.last = time.monotonic()

    def left(self):
        return IDLE_SECONDS - (time.monotonic() - self.last)


async def pump(reader, writer, clock):
    with contextlib.suppress(OSError, asyncio.TimeoutError):
        while True:
            try:
                part = await asyncio.wait_for(reader.read(65536), max(clock.left(), 0.01))
            except asyncio.TimeoutError:
                if clock.left() > 0:
                    continue
                break
            if not part:
                break
            clock.start()
            writer.write(part)
            await asyncio.wait_for(writer.drain(), IDLE_SECONDS)
    with contextlib.suppress(OSError, RuntimeError):
        writer.write_eof()


async def join(first, second):
    clock = Clock()
    await asyncio.gather(pump(first[0], second[1], clock), pump(second[0], first[1], clock))


async def one_answer(client, other):
    """The other side answers one request and closes. What the client sent after it, as apt does, is read and dropped: handed on, it would
    reach the other side after its end, and unread it would cut off the answer. The client asks again over a new connection."""
    async def drop():
        with contextlib.suppress(OSError):
            while await client[0].read(65536):
                pass
    dropping = asyncio.ensure_future(drop())
    await pump(other[0], client[1], Clock())
    await asyncio.wait([dropping], timeout=CLOSE_SECONDS)
    dropping.cancel()


def target_of(head):
    """(host, port, what the other side gets first) of a request to a proxy: CONNECT, or GET and HEAD with a whole http address."""
    line, *fields = head.decode("latin1").split("\r\n")
    method, address, version = line.split(" ")
    if method == "CONNECT":
        host, _, port = address.rpartition(":")
        return host.strip("[]"), int(port), b""
    scheme, _, rest = address.partition("://")
    if method not in ("GET", "HEAD") or scheme.lower() != "http":
        raise ValueError("neither CONNECT nor GET of an http address")
    place, slash, path = rest.partition("/")
    host, colon, port = place.rpartition(":") if not place.endswith("]") else (place, "", "")
    if not colon:
        host, port = place, "80"
    kept = [field for field in fields if field and not field.lower().startswith(("proxy-", "connection:", "keep-alive:"))]
    return host.strip("[]"), int(port), "\r\n".join(["%s /%s %s" % (method, path, version), *kept, "Connection: close", "", ""]).encode("latin1")


class Door:
    def __init__(self, folder, hosts=None, local=(), proxy=""):
        self.folder, self.refused, self.tasks = Path(folder), [], set()
        self.hosts = None if hosts is None else set(map(plain_host, hosts))
        self.local = {place if ":" in place else place + ":443" for place in map(plain_host, local)}
        name, _, port = proxy.removeprefix("http://").rstrip("/").rpartition(":")
        self.proxy = (name, int(port)) if proxy else None
        if self.proxy and self.hosts is None:
            raise ValueError("a proxy resolves names that this machine cannot look at, so a build behind one needs its list of hosts")

    def flags(self):
        """For docker create, before the image."""
        return ["--network", "none", "--mount", "type=bind,src=%s,dst=%s,readonly" % (self.folder, INSIDE),
                *(word for name, value in VARIABLES.items() for word in ("--env", "%s=%s" % (name, value)))]

    def command(self, *words):
        return ["bash", "-c", 'python3 -I %s/door.py %s/socket %d || exit %d; exec "$@"' % (INSIDE, INSIDE, PORT, UNREACHED), "door", *words]

    async def answer(self, reader, writer):
        if len(self.tasks) >= CONNECTIONS:  # refused and not kept waiting: each that waits holds an open file
            writer.write(b"HTTP/1.1 503 Too many connections\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            writer.close()
            return
        self.tasks.add(asyncio.current_task())
        try:
            await self.handle(reader, writer)
        finally:
            self.tasks.discard(asyncio.current_task())

    async def handle(self, reader, writer):
        host = other = None
        try:
            host, port, first = target_of(await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_SECONDS))
            other = await connect(host, port, self)
            if first:
                other[1].write(first)
                await one_answer((reader, writer), other)
            else:
                writer.write(b"HTTP/1.1 200 Connected\r\n\r\n")
                await join((reader, writer), other)
        except (Closed, OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as reason:
            closed = isinstance(reason, Closed)
            refused = "%s (%s)" % (ascii(host)[1:-1][:100], reason)
            if closed and len(self.refused) < 20 and refused not in self.refused:
                self.refused.append(refused)
            with contextlib.suppress(OSError):
                writer.write(b"HTTP/1.1 %s\r\nConnection: close\r\nContent-Length: 0\r\n\r\n" % (b"403 Closed for builds" if closed else b"502 Not reached"))
                await writer.drain()
        except asyncio.CancelledError:  # the build is over: nothing waits for what a side did not read
            for side in filter(None, (writer, other and other[1])):
                side.transport.abort()
            raise
        finally:
            for side in filter(None, (writer, other and other[1])):
                side.close()

    async def serve(self, ready):
        self.over, self.loop = asyncio.Event(), asyncio.get_running_loop()
        path = str(self.folder / "socket")
        async with await asyncio.start_unix_server(self.answer, path):
            os.chmod(path, 0o666)  # the container's account; here the folder above is closed to others
            ready.set()
            await self.over.wait()
            for task in self.tasks:
                task.cancel()


@contextlib.contextmanager
def opened(folder, hosts=None, local=(), proxy=""):
    """Answers until the body ends. hosts: the only ones that are open, or None for all public ones. local: "HOST" or "HOST:PORT" of the
    local network that are open too. proxy: "http://HOST:PORT", through which all others are reached. The folder stays: docker looks for it as
    long as the container is there. Whoever may enter the folder above it may use the way out."""
    shutil.rmtree(folder, ignore_errors=True)
    Path(folder).mkdir()
    Path(folder).chmod(0o755)
    shutil.copyfile(__file__, Path(folder) / "door.py")
    (Path(folder) / "door.py").chmod(0o644)
    door, ready, faults = Door(Path(folder).resolve(), hosts, local, proxy), threading.Event(), []

    def work():
        try:
            asyncio.run(door.serve(ready))
        except Exception as error:
            faults.append(error)
        finally:
            ready.set()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    ready.wait()
    if faults:
        raise faults[0]
    try:
        yield door
    finally:
        with contextlib.suppress(RuntimeError):
            door.loop.call_soon_threadsafe(door.over.set)
        thread.join(10)


def inside(path, port):
    """In the container: listens, and goes on in the background so that the recipe starts with the way open."""
    with socket.socket(socket.AF_UNIX) as first:  # some protection of this machine may forbid it, and that is told at once
        first.connect(path)
    listener = socket.create_server(("127.0.0.1", port), backlog=128)
    if os.fork():
        return
    os.setsid()
    nothing = os.open(os.devnull, os.O_RDWR)
    for number in range(3):
        os.dup2(nothing, number)

    async def answer(reader, writer):
        with contextlib.suppress(OSError):
            other = await asyncio.open_unix_connection(path)
            await join((reader, writer), other)
            other[1].close()
        writer.close()

    async def serve():
        async with await asyncio.start_server(answer, sock=listener) as server:
            await server.serve_forever()

    asyncio.run(serve())


if __name__ == "__main__":
    inside(sys.argv[1], int(sys.argv[2]))
