# VISA 设备映射工具

把一台网络仪器“映射”到另一台机器上：客户端连中转机，中转机把数据原样转给仪器。适用于客户端和仪器不在同一网段的场景。

中转只做 TCP 字节转发，不解析协议内容，两端使用同一种协议（不做协议转换）。

| 协议 | 中转机监听端口 | 说明 |
| --- | --- | --- |
| VXI-11 | 111 和两个随机端口 | 中转机提供 portmap，客户端用 `TCPIP::<中转机>::inst0::INSTR` 连接 |
| HiSLIP | 4880（可改） | `TCPIP::<中转机>::hislip0::INSTR` |
| SOCKET | 5025（可改） | `TCPIP::<中转机>::5025::SOCKET` |

## 安装与运行

需要 Python 3.10 或更高版本，以及构建界面用的 Node.js（20.19+ 或 22.12+）和 pnpm。

```bash
pip install -r requirements.txt

cd view
pnpm install
pnpm build
cd ..

python app.py
```

Linux 上 pywebview 还需要 GTK 或 Qt 后端，例如 `pip install "pywebview[qt]"`。

在界面里填“映射设备”（中转机地址）和“目标设备”（仪器地址），勾选协议后启动。上次的输入保存在当前用户的配置目录（Linux 为 `~/.config/visa-mapping-tool/settings.json`）。

开发界面时，可以在 `view/` 里运行 `pnpm dev`，再用 `VIEW_URL=http://localhost:5173 python app.py` 启动。开发者工具默认打开，设置 `VIEW_DEBUG=0` 可关闭。

打包成可执行文件：`pip install pyinstaller cairosvg pillow` 后运行 `python scripts/build_pyinstaller.py`。

## 当库用

中转部分是可安装的包 `visa_mapping`（不带界面，也不装 pywebview），别的项目按路径或 git 依赖就能用，例如 `pip install -e ../visa-mapping-tool`：

```python
from visa_mapping import Mapping

m = Mapping('rdp', '192.168.1.180', log=print)   # 本机 13389 → 192.168.1.180:3389
m.start()                                        # 启动不了抛 MappingError，消息可以直接给人看
print(m.address('10.0.0.5'))                     # 客户端用的地址：10.0.0.5:13389
print(m.clients, m.error)                        # 正在用的客户端；最近一次连不上目标的原因
m.stop()
```

能映射的协议（`visa_mapping.PROTOCOLS`），端口都可以用 `target_port`、`listen_port` 改（VXI-11 除外）：

| 键 | 协议 | 目标端口 | 本机默认端口 | 客户端用的地址 |
| --- | --- | --- | --- | --- |
| `vxi11` | VXI-11 | 111 和目标报的端口 | 111 和两个随机端口 | `TCPIP::<中转机>::inst0::INSTR` |
| `hislip` | HiSLIP | 4880 | 4880 | `TCPIP::<中转机>::hislip0::INSTR` |
| `socket` | SOCKET | 5025 | 5025 | `TCPIP::<中转机>::5025::SOCKET` |
| `rdp` | RDP（Windows 远程桌面） | 3389 | 13389 | `<中转机>:13389` |
| `vnc` | VNC | 5900 | 15900 | `<中转机>::15900` |
| `ssh` | SSH | 22 | 10022 | `<中转机>:10022` |
| `tcp` | 别的只用一个 TCP 端口的协议 | 自己填 | 和目标端口一样 | `<中转机>:<端口>` |

- 远程桌面、SSH 在中转机上默认换了端口，避开中转机自己开着的远程桌面、SSH。
- `listen_host` 不给是监听所有网卡；给中转机的某个 IP 就只监听那张网卡。
- RDP 只转发 TCP，不转发它可选的 UDP 通道；客户端连不上 UDP 会自己只用 TCP。
- 同一台中转机上同时只能有一条 VXI-11 映射（客户端总是问 111 端口）。

## 端口权限

VXI-11 要用 111 端口。Linux 上非 root 用户绑不了它：请用有权限的方式运行，或者让系统的 `rpcbind` 处于运行状态（程序会改为向它注册）。两者都没有时，请取消勾选 VXI-11，否则启动会失败。

## 安全

- 映射地址只要不是 `127.x.x.x` 或 `localhost`，就会监听**所有网卡**。
- **没有任何认证和加密**，能连到中转机的人就能控制仪器。请只在可信网络中使用，或用防火墙限制来源。
- 内置 portmap 只接受本机的注册和注销请求，查询对所有来源开放。

## 已知限制

- VXI-11 的 abort 经中转不可用：仪器返回的是它自己的 abort 端口号，客户端会去连中转机的同号端口。
- VXI-11 的 SRQ 由仪器直接连回客户端，两者网络不通时收不到。
- 一端关闭连接后，另一端最多有 5 秒传完剩余数据，之后强制断开。

## 测试

```bash
python -m unittest discover -s tests -t .
```

## 来源与引用

本项目提取自 [cq1c/python-vxi11-server](https://github.com/cq1c/python-vxi11-server)，后者 fork 自 [coburnw/python-vxi11-server](https://github.com/coburnw/python-vxi11-server)。

引用的第三方内容：

- RPC 实现（`visa_mapping/rpc.py`），来自 python-vxi11-server，源自 Python 的 RPC 示例
- 4 个 VXI-11 协议常量（`visa_mapping/vxi11_const.py`），来自 [python-vxi11](https://github.com/python-ivi/python-vxi11)
- 应用图标，来自 Google Material Symbols

版权声明、改动说明和依赖许可见 [NOTICE.md](NOTICE.md)。

## 许可

本项目以 MIT 许可发布，见 [LICENSE](LICENSE)；引用的第三方内容按各自的许可。
