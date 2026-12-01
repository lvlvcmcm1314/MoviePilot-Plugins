# MoviePilot-Plugins

个人维护的 [MoviePilot](https://github.com/jxxghp/MoviePilot) v2 / v3 第三方插件仓库，聚焦于 **MADREEL（癫影）OpenAPI v2** 与 **115 网盘** 自动化联动。

## 插件列表

| 插件名称 | 插件 ID | 版本 | 说明 |
|---|---|---|---|
| **MADREEL 115 助手** | `MadreelAssistant` | `1.0.0` | 基于 MADREEL OpenAPI v2 的 MoviePilot 原生资源搜索、每日定时签到与 115 分享解锁助手 |

## 核心特性（MadreelAssistant）

- **原生资源搜索接入**：通过 MoviePilot 插件模块机制注册 `search_torrents` / `async_search_torrents` 与 `download`，在 MoviePilot 原生搜索框中直接按 TMDB ID 检索 MADREEL 115 分享资源。
- **每日自动签到**：支持定时 `cron` 触发每日签到（支持 `normal` 稳健模式与 `lucky` 运气模式），并可选发送系统通知。
- **按需解锁与安全预算**：查询阶段仅读取元数据、不消耗积分；仅在用户主动点击下载/转存时调用 `unlock` 接口获取 115 分享链接，并支持每日积分上限保护。
- **多级缓存与防重复查询**：按 TMDB ID 对查询结果做 TTL 缓存（命中缓存毫秒级返回，空结果短时缓存），避免同一影片多别名搜索反复消耗 API 额度。
- **标准 OpenAPI v2 SDK 适配层**：所有请求均严格遵循 MADREEL OpenAPI v2 规范，通过已审批开发者应用的官方 Python SDK（`dian115_openapi`）完成加密封包与签名校验，不绕过任何站点安全机制。

## 安装方式

在 MoviePilot 后台「插件市场」→「自定义插件仓库」中添加本仓库地址：

```text
https://github.com/lvlvcmcm1314/MoviePilot-Plugins/
```

安装完成后，将 MADREEL 官方审批下发的 Python SDK 放入容器 Python 环境（或插件依赖目录），在插件配置中填入自己的 `OpenAPI Key` 即可启用。

## 配置说明

| 配置项 | 说明 | 默认值 |
|---|---|---|
| `enabled` | 启用插件 | `false` |
| `base_url` | MADREEL 站点地址 | `https://m.dian115.com` |
| `api_key` | 用户在 MADREEL 门户创建的 OpenAPI Key（`dys_...`） | 空 |
| `native_search_enabled` | 接入 MoviePilot 原生资源搜索框 | `true` |
| `checkin_enabled` | 开启每日定时签到 | `true` |
| `checkin_mode` | 签到模式（`normal` / `lucky`） | `lucky` |
| `cron` | 签到定时表达式 | `30 7 * * *` |
| `max_unlock_points` | 单次自动解锁允许消耗的最大积分（0 表示仅免费） | `10` |
| `notify` | 签到/解锁结果推送通知 | `true` |

## 目录结构

```text
.
├── package.v2.json
├── README.md
├── LICENSE
└── plugins.v2/
    └── madreelassistant/
        ├── __init__.py          # MoviePilot 插件主入口（表单、页面、定时任务、原生搜索与下载模块）
        ├── openapi_adapter.py   # MADREEL OpenAPI v2 官方 SDK 封装与限流/异常处理层
        └── requirements.txt     # 依赖声明
```

## 开源许可

本项目采用 [MIT License](./LICENSE) 开源，仅用于个人学习与家庭媒体库自动化整理交流。
