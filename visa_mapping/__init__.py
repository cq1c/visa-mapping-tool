"""VISA 设备、远程桌面的中转：同协议 TCP 直接转发，不解析协议内容。

* :class:`Mapping` — 一条映射（本机端口 → 目标设备的一个协议），能映射的协议见 :data:`PROTOCOLS`。
* :func:`parse_address` — 把 VISA 资源字符串解析成 :class:`AddressInfo`。
* :func:`make_passthrough_source` — 按一对 VISA 地址建 :class:`Mapping`。
"""

from .base import AddressInfo, Transport, parse_address
from .mapping import PROTOCOLS, Mapping, MappingError, Protocol, make_passthrough_source

__all__ = [
    'AddressInfo',
    'Mapping',
    'MappingError',
    'PROTOCOLS',
    'Protocol',
    'Transport',
    'parse_address',
    'make_passthrough_source',
]
