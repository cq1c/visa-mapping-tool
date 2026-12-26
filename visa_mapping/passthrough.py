"""Same-protocol TCP passthrough sources.

When the source and target speak the same protocol, the relay does not need
to decode anything: each accepted client connection is paired one-to-one
with a TCP connection to the upstream target, and two pump threads shuttle
bytes both ways. When one end closes, the close is forwarded to the other end;
a peer that does not follow within ``LINGER_TIMEOUT`` is disconnected.

Vendor-extension bytes are preserved verbatim.

Everything except VXI-11 is a plain single-port mapping (:class:`_TcpPassthrough`).
For VXI-11 the target's per-program ports live in the remote portmap;
:class:`Vxi11PassthroughSource` queries it on every new connection and registers
its own listener ports with the local :class:`PortMapServer` so client GETPORT
calls resolve here.
"""

from __future__ import annotations

import errno
import os
import socket
import socketserver
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Callable, Optional

from . import rpc as vxi11_rpc
from . import vxi11_const as vxi11
from .base import LogSink, _silent_log
from .portmap import PortMapServer


PUMP_BUF = 65536
CONNECT_TIMEOUT = 10.0
# 一个方向结束后，另一个方向最多还有这么久传完剩余数据
LINGER_TIMEOUT = 5.0


def _tune(sock: socket.socket) -> None:
    """转发用的连接：小包立刻发（SCPI 指令、远程桌面的鼠标键盘都是小包，攒着发会一卡一卡）；
    开保活，对方断电、断网没来得及关的连接约两分钟后断开，不会一直占着仪器。"""
    options = [(socket.IPPROTO_TCP, 'TCP_NODELAY', 1), (socket.SOL_SOCKET, 'SO_KEEPALIVE', 1)]
    options += [(socket.IPPROTO_TCP, name, value)
                for name, value in (('TCP_KEEPIDLE', 60), ('TCP_KEEPINTVL', 10), ('TCP_KEEPCNT', 6))]
    for level, name, value in options:
        try:
            sock.setsockopt(level, getattr(socket, name), value)
        except (AttributeError, OSError):  # 有的系统没有这个选项
            pass


def _shutdown_quiet(sock: socket.socket, how: int = socket.SHUT_RDWR) -> None:
    try:
        sock.shutdown(how)
    except OSError:
        pass


def _close_quiet(sock: socket.socket) -> None:
    # 两步都要：Linux 靠 shutdown 唤醒阻塞中的 recv，Windows 靠 close
    _shutdown_quiet(sock)
    try:
        sock.close()
    except OSError:
        pass


def _pump(src: socket.socket, dst: socket.socket, finished: threading.Event) -> None:
    try:
        while True:
            chunk = src.recv(PUMP_BUF)
            if not chunk:
                # src 正常关闭：把 FIN 传给 dst，反方向的数据还能继续传
                _shutdown_quiet(dst, socket.SHUT_WR)
                break
            dst.sendall(chunk)
    except OSError:
        # 连接异常：两端都断开
        _shutdown_quiet(src)
        _shutdown_quiet(dst)
    finally:
        finished.set()


def _bridge(client_sock: socket.socket, target_sock: socket.socket) -> None:
    finished = threading.Event()
    pumps = [
        threading.Thread(target=_pump, args=(src, dst, finished), daemon=True)
        for src, dst in ((client_sock, target_sock), (target_sock, client_sock))
    ]
    for pump in pumps:
        pump.start()
    finished.wait()
    deadline = time.monotonic() + LINGER_TIMEOUT
    for pump in pumps:
        pump.join(max(0.0, deadline - time.monotonic()))
    _close_quiet(client_sock)
    _close_quiet(target_sock)
    for pump in pumps:
        pump.join(timeout=2)


class _Server(socketserver.ThreadingTCPServer):
    # Windows 上 SO_REUSEADDR 能和正在监听的程序绑到同一个端口（比如这台电脑自己的远程桌面 3389），
    # 连接会随机落到其中一个；要用独占，端口被占用就报错
    allow_reuse_address = os.name != 'nt'
    daemon_threads = True

    def server_bind(self) -> None:
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _TcpPassthrough:
    """One listening socket → per-connection TCP pump to a resolved target port."""

    def __init__(
        self,
        label: str,
        listen_host: str,
        listen_port: int,
        target_host: str,
        target_port_provider: Callable[[], int],
        log: LogSink,
    ) -> None:
        self.label = label
        self._listen_host = listen_host
        self._listen_port = listen_port
        self._target_host = target_host
        self._target_port_provider = target_port_provider
        self._log = log
        self._server: Optional[socketserver.ThreadingTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._bound_port: Optional[int] = None
        # 进行中会话的套接字，stop() 时要一并断开
        self._lock = threading.Lock()
        self._live: set[socket.socket] = set()
        self._stopping = False
        # 正在转发的会话：客户端地址（"IP:端口"）；最近一次连不上目标的原因，连上了就清空
        self._clients: set[str] = set()
        self.last_error = ''

    def _track(self, sock: socket.socket) -> bool:
        """登记会话套接字；如果正在停止，直接关掉并返回 False。"""
        with self._lock:
            if not self._stopping:
                self._live.add(sock)
                return True
        _close_quiet(sock)
        return False

    def _untrack(self, *socks: socket.socket) -> None:
        with self._lock:
            self._live.difference_update(socks)

    @property
    def clients(self) -> list[str]:
        with self._lock:
            return sorted(self._clients)

    def _fail(self, message: str) -> None:
        self.last_error = message
        self._log('ERROR', f'{self.label} 直转: {message}')

    @property
    def bound_port(self) -> int:
        if self._bound_port is None:
            raise RuntimeError(f'{self.label} passthrough not started')
        return self._bound_port

    def start(self) -> None:
        if self._server is not None:
            return

        self._stopping = False
        self.last_error = ''
        outer = self

        class _Handler(socketserver.BaseRequestHandler):
            def handle(self):  # noqa: D401 — framework hook
                client_sock = self.request
                client_sock.settimeout(None)
                _tune(client_sock)
                if not outer._track(client_sock):
                    return
                try:
                    self._relay(client_sock)
                finally:
                    outer._untrack(client_sock)

            def _relay(self, client_sock):
                try:
                    target_port = outer._target_port_provider()
                except Exception as exc:
                    outer._fail(f'目标 {outer._target_host} 端口解析失败: {exc}')
                    return
                try:
                    target_sock = socket.create_connection(
                        (outer._target_host, target_port),
                        timeout=CONNECT_TIMEOUT,
                    )
                    target_sock.settimeout(None)
                    _tune(target_sock)
                except OSError as exc:
                    outer._fail(f'目标 {outer._target_host}:{target_port} 连接失败: {exc}')
                    return
                if not outer._track(target_sock):
                    return

                client = '{}:{}'.format(*self.client_address)
                outer.last_error = ''
                with outer._lock:
                    outer._clients.add(client)
                outer._log('INFO', f'{outer.label} 直转: {client} ⇄ {outer._target_host}:{target_port}')
                try:
                    _bridge(client_sock, target_sock)
                finally:
                    outer._untrack(target_sock)
                    with outer._lock:
                        outer._clients.discard(client)
                    outer._log('INFO', f'{outer.label} 直转: 会话结束 {client}')

        self._server = _Server((self._listen_host, self._listen_port), _Handler)
        self._bound_port = self._server.server_address[1]
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name=f'passthrough-{self.label}-{self._bound_port}',
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            live = list(self._live)
            self._live.clear()
        for sock in live:
            _close_quiet(sock)

        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=2)


LOCAL_PORTMAP = '127.0.0.1'  # 系统的 portmap 只接受从回环地址来的注册


@contextmanager
def _portmapper(host: str) -> Iterator[vxi11_rpc.TCPPortMapperClient]:
    """连一台机器的 portmap。应答也限时：端口开着但不回话的不能一直等。"""
    pmap = vxi11_rpc.TCPPortMapperClient(host)
    try:
        pmap.sock.settimeout(CONNECT_TIMEOUT)
        yield pmap
    finally:
        pmap.close()


def _listening(port: int) -> bool:
    try:
        socket.create_connection(('127.0.0.1', port), timeout=1).close()
        return True
    except OSError:
        return False


class Vxi11PassthroughSource:
    """VXI-11 passthrough: proxy portmap + pump core/async TCP channels.

    On each new client connection we re-query the remote host's portmap so
    target server restarts (which reshuffle port numbers) recover without
    needing a relay restart.
    """

    _VXI11_PROGRAMS = (
        ('core', vxi11.DEVICE_CORE_PROG, vxi11.DEVICE_CORE_VERS),
        ('async', vxi11.DEVICE_ASYNC_PROG, vxi11.DEVICE_ASYNC_VERS),
    )

    def __init__(
        self,
        listen_host: str,
        target_host: str,
        log: Optional[LogSink] = None,
    ) -> None:
        self._target_host = target_host
        self._log = log or _silent_log
        self._listen_host = listen_host
        self._portmap: Optional[PortMapServer] = None  # None：用的是系统的 portmap
        self._portmap_error: Optional[Exception] = None
        self._registered: set[str] = set()
        self._channels: dict[str, _TcpPassthrough] = {}

    @property
    def clients(self) -> list[str]:
        # 一个客户端连 core，用到中止时再连 async：按 core 数
        core = self._channels.get('core')
        return core.clients if core else []

    @property
    def last_error(self) -> str:
        return next((c.last_error for c in self._channels.values() if c.last_error), '')

    def _resolve_remote_port(self, prog: int, vers: int) -> int:
        with _portmapper(self._target_host) as pmap:
            port = pmap.get_port((prog, vers, vxi11_rpc.IPPROTO_TCP, 0))
        if not port:
            raise IOError(
                f'远端 portmap 未注册 VXI-11 程序 {prog:#x} v{vers}'
            )
        return port

    def start(self) -> None:
        try:
            self._start()
        except Exception:
            self.stop()
            raise

    def _start(self) -> None:
        portmap_host = self._listen_host or '0.0.0.0'
        portmap = PortMapServer(host=portmap_host)
        try:
            portmap.start()
        except (OSError, RuntimeError) as exc:
            # 端口被占用，或者没有权限（Linux 普通用户）：试试向系统的 rpcbind 注册
            self._portmap_error = exc
            self._log('WARN', f'本机 111 端口绑不上，改为向系统的 portmap 注册: {exc}')
        else:
            self._portmap = portmap
            self._log('INFO', f'portmap listening on {portmap_host}:{portmap.port}')

        for label, prog, vers in self._VXI11_PROGRAMS:
            channel = _TcpPassthrough(
                label=f'VXI-11 {label}',
                listen_host=self._listen_host,
                listen_port=0,
                target_host=self._target_host,
                target_port_provider=lambda p=prog, v=vers: self._resolve_remote_port(p, v),
                log=self._log,
            )
            channel.start()
            self._channels[label] = channel
            self._register(prog, vers, channel.bound_port)
            self._registered.add(label)

        self._log(
            'INFO',
            f"VXI-11 直转: core :{self._channels['core'].bound_port} / async :{self._channels['async'].bound_port}"
            f' → {self._target_host} (远端 portmap 自动查找)',
        )

    def _register(self, prog: int, vers: int, port: int) -> None:
        key = (prog, vers, vxi11_rpc.IPPROTO_TCP)
        if self._portmap is not None:
            # Talk straight to our own PortMapServer's dict — no need for the
            # round-trip through TCP.
            self._portmap.mappings[key] = port
            return
        try:
            with _portmapper(LOCAL_PORTMAP) as pmap:
                old = pmap.get_port((*key, 0))
                if old and _listening(old):
                    # 抢过来的话，连着它的客户端会悄悄换到另一台仪器上
                    raise OSError(f'本机已经有一个 VXI-11 服务（端口 {old}），可能是另一条 VXI-11 映射，同时只能有一个')
                if old:  # 上次没正常退出留下的
                    pmap.unset((*key, old))
                if not pmap.set((*key, port)):
                    raise OSError('系统的 portmap 不接受注册')
        except (EOFError, ConnectionError, TimeoutError, vxi11_rpc.RPCError) as exc:
            why = {errno.EACCES: '没有权限', errno.EADDRINUSE: '已经被占用'}.get(
                getattr(self._portmap_error, 'errno', None), str(self._portmap_error))
            raise OSError(
                f'VXI-11 要用本机的 111 端口，但是{why}，也没有能注册的系统 portmap（{exc or type(exc).__name__}）；'
                'Linux 上要用管理员权限运行，或者装上并启动 rpcbind'
            ) from exc

    def _unregister(self, prog: int, vers: int, port: int) -> None:
        key = (prog, vers, vxi11_rpc.IPPROTO_TCP)
        if self._portmap is not None:
            self._portmap.mappings.pop(key, None)
            return
        try:
            with _portmapper(LOCAL_PORTMAP) as pmap:
                pmap.unset((*key, port))
        except Exception as exc:
            self._log('WARN', f'portmap unset {prog:#x} 异常 (已忽略): {exc}')

    def stop(self) -> None:
        for label, prog, vers in self._VXI11_PROGRAMS:
            channel = self._channels.pop(label, None)
            if channel is None:
                continue
            if label in self._registered:  # 没注册上的不能注销：那是别人的
                self._registered.discard(label)
                self._unregister(prog, vers, channel.bound_port)
            channel.stop()
        if self._portmap is not None:
            self._portmap.stop()
            self._portmap = None
