# 来源与引用声明

## 项目来源

本项目提取自 [cq1c/python-vxi11-server](https://github.com/cq1c/python-vxi11-server) 的 `simplified-direct-relay` 分支（提交 `fc8234360e93c6e6265bd4a8ec7e371f394124e0`，2026-06-11）。该仓库 fork 自 Coburn Wightman 的 [coburnw/python-vxi11-server](https://github.com/coburnw/python-vxi11-server)，一个用 Python 编写的 VXI-11 仪器服务端。

本仓库是单独建立的，不是 GitHub 上的 fork，也没有保留原提交历史。

## 引用的代码

| 本仓库文件 | 来源 | 版权与许可 | 改动 |
| --- | --- | --- | --- |
| `visa_mapping/rpc.py` | python-vxi11-server 的 `vxi11_server/rpc.py`，源自 Python 的 RPC 示例 `Demo/rpc/rpc.py` | 原文件头称原始文件未见作者和许可声明；文件头原样保留 | 相对 coburnw 版本增加了 TCP 连接超时 |
| `visa_mapping/vxi11_const.py` | [python-vxi11](https://github.com/python-ivi/python-vxi11) 的 `vxi11.py`（经 python-vxi11-server 引入） | Copyright (c) 2012-2017 Alex Forencich and Michael Walle，MIT（全文见文件头） | 只取 4 个常量 |

`app.py`、`visa_mapping/` 中的其余文件、`view/`、`scripts/` 和 `tests/` 不来自 coburnw 的上游仓库，是在上述 fork 和本仓库中编写的。`view/` 的工程配置由 [create-vue](https://github.com/vuejs/create-vue) 脚手架生成。

## 引用的资源

| 文件 | 来源 | 许可 |
| --- | --- | --- |
| `automation_24dp_E3E3E3_FILL0_wght400_GRAD0_opsz24.svg` | [Google Material Symbols](https://github.com/google/material-design-icons) 的 automation 图标 | Apache-2.0（全文见 [LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt)） |

## 直接依赖

安装时获取，本仓库不包含它们的源码。

| 依赖 | 用途 | 许可 |
| --- | --- | --- |
| [pywebview](https://github.com/r0x0r/pywebview) | 桌面窗口 | BSD-3-Clause |
| [standard-xdrlib](https://github.com/youknowone/python-deadlib) | Python 3.13 起提供 `xdrlib` | PSF-2.0 |
| [Vue](https://github.com/vuejs/core) | 界面框架 | MIT |
| [Element Plus](https://github.com/element-plus/element-plus)、[@element-plus/icons-vue](https://github.com/element-plus/element-plus-icons) | 界面组件和图标 | MIT |

构建时另外用到 Vite、TypeScript 等前端工具链（见 `view/package.json`），打包时用到 PyInstaller、CairoSVG 和 Pillow。

打包出的可执行文件和前端产物里会带有依赖的代码，对外分发时需按各依赖的许可附上声明。上表只列直接依赖，不含它们的间接依赖。
