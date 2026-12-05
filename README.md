# 🌏 Flight Matrix Radar — 多出发地 × 多目的地 × 90天特价机票矩阵雷达

<div align="center">

**不用服务器！用 GitHub Actions 免费监控「任意 $M$ 个出发地 × $N$ 个目的地 × 未来 90 天」最低机票，破预算自动汇总推微信。**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776AB.svg)](https://python.org)

</div>

---

## ✨ 为什么做这个项目？（学生党 / 背包客找低价神器）

传统机票监控往往只能盯**单一城市、固定某一天**。但出去穷游时，大家真正关心的是：
> *“未来 3 个月内，去东南亚 / 斯里兰卡 / 埃及 / 海岛，**到底哪一天、从国内哪个城市出发最便宜**？”*

本项目基于 [zhanglong-ustc/flight-price-monitor](https://github.com/zhanglong-ustc/flight-price-monitor) 深度升级，专为**跨城市全交叉比价**打造：

| 核心能力 | 说明 |
| :--- | :--- |
| 🗺️ **$M \times N$ 全矩阵自动配对** | 在 `config.yaml` 分别填出发地池与目的地池，自动交叉扫描全部组合（支持如曼谷 `DMK+BKK` 同城双机场合并取最低价） |
| 📅 **动态滚动 90 天分片轮询** | 配合每天 4 次 GitHub Actions 交错分片，**每 24 小时无死角扫完未来 90 天每一天**，单轮仅需 1~2 分钟，不触发限流封 IP |
| ⚡ **国际 + 国内全航线通吃** | 内置 `gflights`（Google Flights Protobuf 高速并发引擎，免滑块查全球廉航/传统航司含税价）及携程/飞猪/去哪儿/同程/途牛爬虫 |
| 💬 **微信防刷屏聚合推送** | 支持 **PushPlus（免费 200 条/天）** 与 **Server酱**；多日期好价自动合成 **1 张精华快报卡片**，带携程 & Google 直达订票链接 |
| 📊 **二维热力矩阵大盘** | 自动发布到 GitHub Pages：顶部目的地地板价排行榜 ＋ 中部二维交叉热力表 ＋ 底部各目的地 90 天低价日历 |

---

## 🚀 3 分钟白嫖部署指南（Fork 即用，零服务器成本）

### 第 1 步：Fork 本仓库并开启 GitHub Pages
1. 点击右上角 **Fork** 到你自己的账号下。
2. 进入你仓库的 **Settings → Pages**：
   - **Source** 选择 `Deploy from a branch`
   - **Branch** 选择 `main`，目录选 `/docs`，点击 **Save**。

### 第 2 步：绑定微信推送（二选一）
- **方式 A：PushPlus（推荐，免费额度 200 条/天）**
  1. 打开 [pushplus.plus](https://www.pushplus.plus/) 微信扫码登录，复制你的 **Token**。
  2. 进入仓库 **Settings → Secrets and variables → Actions → New repository secret**：
     - `Name`: `PUSHPLUS_TOKEN`
     - `Secret`: 粘贴你的 Token → **Add secret**。
- **方式 B：Server酱（免费 5 条/天）**
  - 在 [sct.ftqq.com](https://sct.ftqq.com/) 获取 `SendKey`，添加名为 `SERVERCHAN_SEND_KEY` 的 Repository secret。

### 第 3 步：按需修改你的出发地与目的地（`config.yaml`）
直接在线编辑仓库根目录的 `config.yaml`：

```yaml
matrix:
  rolling_days: 90          # 动态监控「明天 ~ 未来第90天」（也可改用 start_date + end_date 固定区间）
  shards: 4                 # 每天4次定时运行自动拼齐全部90天
  manual_step_days: 4       # 手动触发测试时的抽样步长
  max_workers: 10           # 并发线程数

  origins:
    - { code: CGO, name: 郑州 }
    - { code: WUH, name: 武汉 }
    - { code: TFU, name: 成都 }
    - { code: XIY, name: 西安 }
    - { code: PVG, name: 上海 }
    - { code: CAN, name: 广州 }
    - { code: KMG, name: 昆明 }

  destinations:
    - { code: KTI, name: 金边,   alert_threshold: 650 }   # 注意金边新德崇国际机场代码为 KTI
    - { code: BKK, airports: [DMK, BKK], name: 曼谷, alert_threshold: 550 }
    - { code: KUL, name: 吉隆坡, alert_threshold: 550 }
    - { code: DPS, name: 巴厘岛, alert_threshold: 900 }
    - { code: CMB, name: 科伦坡, alert_threshold: 1100 }
    - { code: CAI, name: 开罗,   alert_threshold: 1800 }
```

### 第 4 步：启动首轮扫描并查看大盘
1. 打开仓库 **Actions → Flight Price Monitor → Run workflow**，保持默认点击绿色的 **Run workflow**。
2. 等待约 1~2 分钟跑绿后，访问你的专属在线比价大盘：
   `https://<你的GitHub用户名>.github.io/<你的仓库名>/data/report.html`

---

## ⚠️ 使用须知
- 本项目仅供个人学习与旅行比价参考，请合理控制查询频率。
- 页面展示为经济舱单程含税参考底价（廉航通常仅含 7kg 随身行李），最终价格与余票请以跳转后的实际购票页为准。

## 📄 License
MIT License（致谢原项目 [zhanglong-ustc/flight-price-monitor](https://github.com/zhanglong-ustc/flight-price-monitor) 与 [AWeirdDev/flights](https://github.com/AWeirdDev/flights)）。
