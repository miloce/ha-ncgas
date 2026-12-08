# 南昌燃气 Home Assistant 集成

<img src="custom_components/ncgas/brand/logo.png" width="160" alt="南昌燃气">

使用[南昌燃气微网厅](https://ncgas.qjcode.com/)的**手机号和密码**登录，自动发现该账号已绑定的 NB 智能燃气表，每个户号对应一个 Home Assistant 设备。集成每小时读取一次最新的智能表数据。

## 安装

[![在 Home Assistant 中添加南昌燃气](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=miloce&repository=ha-ncgas&category=integration)

- **Home Assistant 2026.11 及以上**：在「设置 → 市场 → 从链接添加」输入 `https://github.com/miloce/ha-ncgas`，打开「南昌燃气」并安装。首次添加自定义仓库时，市场会要求连接 GitHub。
- **Home Assistant 2024.12 至 2026.10**：在 HACS 的「自定义仓库」中添加同一地址，类别选择「集成」，然后下载「南昌燃气」。
- **手动安装**：将仓库中的 `custom_components/ncgas` 目录放到 Home Assistant 配置目录下的 `custom_components` 中，然后重启 Home Assistant。

按界面提示重启后，进入「设置 → 设备与服务 → 添加集成」，搜索 **南昌燃气**，填写手机号和密码。请先在南昌燃气微网厅绑定 NB 智能燃气表。

## 传感器

| 数据 | 传感器 |
| --- | --- |
| 费用估算（NB 智能表） | 本月预估燃气费、本年预估燃气费 |
| NB 智能表 | 智能表余额、本月用气量、昨日用气量、燃气表累计读数、燃气表抄表时间 |

智能表余额取自微网厅用能分析页面。用量随智能表上报更新，平台未返回数据时，相关传感器会显示未知。能源仪表盘的燃气来源可选择「燃气表累计读数」，Home Assistant 按读数差值统计用气量。

集成只对接 NB 智能燃气表，读数一律以微网厅智能表页面为准，不读取账单历史。没有远程用能上报的普通燃气表不会生成设备；从旧版本升级时，账单类传感器会被自动移除。

### 费用估算口径

| 普通居民年用气量 | 公示单价 |
| --- | --- |
| 420 m³ 及以下 | 3.21 元/m³ |
| 超过 420 m³ 至 660 m³ | 3.53 元/m³ |
| 超过 660 m³ | 4.17 元/m³ |

估算使用[南昌燃气普通居民阶梯价](https://www.ncgas.com.cn/fwyew/4.html)和微网厅上报的用量，按自然年累计。本月预估燃气费等于加上本月用量后的年累计费用，减去上月底的年累计费用。跨档时，各档用量分别按其单价计算。缺少用量数据时估算显示未知。估算采用普通居民标准档位，适合用作日常费用参考。

Home Assistant 在配置条目中保存登录信息，供周期刷新和会话续期使用。请妥善保管 Home Assistant 的配置及备份。

集成结构参考了 [国家电网](https://github.com/tiejiang29/state_grid) 和 [华润燃气](https://github.com/C3H3-AI/ha-crcgas)。

## 许可证

本仓库自行编写的代码和文档以 [MIT](LICENSE) 许可证发布。南昌燃气的品牌标识归其权利人所有。
