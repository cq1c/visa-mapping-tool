"""一条映射：本机的一个端口 → 目标设备的一个协议。

    from visa_mapping import Mapping

    m = Mapping('rdp', '192.168.1.180', log=print)   # 本机 13389 → 192.168.1.180:3389
    m.start()
    m.address('10.0.0.5')                            # 客户端用的地址：10.0.0.5:13389
    m.clients, m.error                               # 正在用的客户端；最近一次连不上目标的原因
    m.stop()

协议表 PROTOCOLS：仪器（VXI-11、HiSLIP、SOCKET）、远程桌面（RDP、VNC）、别的（SSH、自己填端口的 TCP）。
都是同协议转发，不解析内容；除了 VXI-11，都只要转发一个 TCP 端口。
"""

from __future__ import annotations

import errno
import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from typing import Optional

from .base import (
    AddressInfo,
    HISLIP_DEFAULT_PORT,
    LogSink,
    SOCKET_DEFAULT_PORT,
    _silent_log,
    listen_host_for_source,
)
from .passthrough import Vxi11PassthroughSource, _TcpPassthrough
from .rpc import PMAP_PORT


class MappingError(Exception):
    """参数不对，或者映射启动不了；消息直接给人看。"""


@dataclass(frozen=True)
class Protocol:
    key: str
    label: str
    group: str  # instrument 仪器 / desktop 远程桌面 / other 别的
    target_port: int  # 目标设备上的默认端口；0 = 要自己填
    listen_port: int  # 本机监听的默认端口；0 = 和目标端口一样
    client: str  # 客户端用的地址，{host}、{port} 是本机的

    @property
    def fixed(self) -> bool:
        """端口不能改：VXI-11 的客户端总是先问 111 端口。"""
        return self.key == 'vxi11'


# 远程桌面、SSH 在本机默认不用原来的端口：这台电脑自己往往也开着远程桌面、SSH
PROTOCOLS = {
    p.key: p
    for p in (
        Protocol('vxi11', 'VXI-11', 'instrument', PMAP_PORT, PMAP_PORT, 'TCPIP::{host}::inst0::INSTR'),
        Protocol('hislip', 'HiSLIP', 'instrument', HISLIP_DEFAULT_PORT, HISLIP_DEFAULT_PORT,
                 'TCPIP::{host}::hislip0,{port}::INSTR'),
        Protocol('socket', 'SOCKET', 'instrument', SOCKET_DEFAULT_PORT, SOCKET_DEFAULT_PORT,
                 'TCPIP::{host}::{port}::SOCKET'),
        Protocol('rdp', 'RDP', 'desktop', 3389, 13389, '{host}:{port}'),
        # 两个冒号：后面是端口号；一个冒号有的 VNC 客户端当成屏幕号
        Protocol('vnc', 'VNC', 'desktop', 5900, 15900, '{host}::{port}'),
        Protocol('ssh', 'SSH', 'other', 22, 10022, '{host}:{port}'),
        Protocol('tcp', '自定义 TCP', 'other', 0, 0, '{host}:{port}'),
    )
}


def _host(text: str) -> str:
    text = text.strip()
    if not text:
        raise MappingError('要填目标设备的地址')
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        pass
    if not re.fullmatch(r'[A-Za-z0-9_.\-]+', text):
        raise MappingError(f'目标设备只填 IP 或主机名，现在是 {text}')
    return text


def _port(label: str, value: Optional[int], default: int) -> int:
    port = default if value is None else value
    if not 1 <= port <= 65535:
        raise MappingError(f'{label}要在 1–65535 之间' if port else f'要填{label}')
    return port


def _local_addresses(host: str) -> set[str]:
    """host 的 IPv4 地址里，哪些就是这台电脑的（能绑上去的）。解析不了是空的。"""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)}
    except OSError:
        return set()
    local = set()
    for address in found:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.bind((address, 0))
                local.add(address)
            except OSError:
                pass
    return local


class Mapping:
    """protocol 是 PROTOCOLS 的键。listen_host：空的是所有网卡，也可以是这台电脑的某个 IP、127.0.0.1（只有本机能连）。
    端口不给就用协议表里的默认值。start / stop 可以反复调；不是线程安全的，几个线程用时调用方自己加锁。"""

    def __init__(
        self,
        protocol: str,
        target: str,
        *,
        target_port: Optional[int] = None,
        listen_port: Optional[int] = None,
        listen_host: str = '',
        log: Optional[LogSink] = None,
    ) -> None:
        if protocol not in PROTOCOLS:
            raise MappingError(f'没有协议 {protocol!r}，可以是 {"、".join(PROTOCOLS)}')
        self.protocol = PROTOCOLS[protocol]
        self.target = _host(target)
        if self.protocol.fixed:
            target_port = listen_port = None
        self.target_port = _port('目标端口', target_port, self.protocol.target_port)
        self.listen_port = _port('本机端口', listen_port, self.protocol.listen_port or self.target_port)
        self.listen_host = '' if listen_host.strip() == '0.0.0.0' else listen_host.strip()
        self._log = log or _silent_log
        self._source: _TcpPassthrough | Vxi11PassthroughSource | None = None

    def start(self) -> None:
        """开始监听。目标这时不在线也能启动，有客户端来了才去连它。启动不了抛 MappingError。"""
        if self._source is not None:
            return
        self._refuse_loop()
        source: _TcpPassthrough | Vxi11PassthroughSource
        if self.protocol.key == 'vxi11':
            source = Vxi11PassthroughSource(self.listen_host, self.target, self._log)
        else:
            source = _TcpPassthrough(
                label=self.protocol.label,
                listen_host=self.listen_host,
                listen_port=self.listen_port,
                target_host=self.target,
                target_port_provider=lambda: self.target_port,
                log=self._log,
            )
        try:
            source.start()
        except OSError as exc:
            raise MappingError(self._explain(exc)) from exc
        self._source = source

    def stop(self) -> None:
        """停止监听，断开正在用的连接。"""
        source, self._source = self._source, None
        if source is not None:
            source.stop()

    @property
    def running(self) -> bool:
        return self._source is not None

    @property
    def clients(self) -> list[str]:
        """正在用的客户端（"IP:端口"），一条连接一个；HiSLIP 一个客户端有两条连接。"""
        return self._source.clients if self._source is not None else []

    @property
    def error(self) -> str:
        """最近一次有客户端来、但是连不上目标的原因；没出过错、后来又连上了是空的。"""
        return self._source.last_error if self._source is not None else ''

    def address(self, host: str) -> str:
        """客户端用的地址；host 是客户端访问这台电脑用的 IP。"""
        if self.protocol.key == 'hislip' and self.listen_port == HISLIP_DEFAULT_PORT:
            return f'TCPIP::{host}::hislip0::INSTR'
        return self.protocol.client.format(host=host, port=self.listen_port)

    def _refuse_loop(self) -> None:
        """目标就是正在监听的这个端口：每个连接都会再连一次自己，几秒就把端口、线程用光。"""
        if self.target_port != self.listen_port:
            return
        local = _local_addresses(self.target)
        if local and (not self.listen_host or self.listen_host in local):
            raise MappingError(f'目标 {self.target} 就是这台电脑，端口也一样，会自己连自己；换一个目标或者端口')

    def _explain(self, exc: OSError) -> str:
        if exc.errno == errno.EADDRINUSE or (os.name == 'nt' and exc.errno == errno.EACCES):
            return f'本机端口 {self.listen_port} 已经被占用了，换一个'
        if exc.errno == errno.EACCES:
            return f'没有权限监听本机端口 {self.listen_port}（1024 以下要管理员权限），换一个'
        if exc.errno == errno.EADDRNOTAVAIL:
            return f'这台电脑没有 {self.listen_host} 这个地址'
        return str(exc)


def make_passthrough_source(
    src_addr: AddressInfo,
    target_addr: AddressInfo,
    log: Optional[LogSink] = None,
) -> Mapping:
    """按一对 VISA 地址建映射：src_addr 是客户端连中转机用的，target_addr 是仪器的。

    The caller is responsible for verifying that ``src_addr.transport ==
    target_addr.transport`` before invoking this.
    """
    return Mapping(
        src_addr.transport.value,
        target_addr.host,
        target_port=target_addr.port or None,
        listen_port=src_addr.port or None,
        listen_host=listen_host_for_source(src_addr.host),
        log=log,
    )
