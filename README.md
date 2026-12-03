# 医疗系统韧性评估和提升平台

Windows 医疗独立便携版 `medical-portable-20261124` 支持从四份医疗工作簿建立案例、设置地震场景、计算医疗服务功能与恢复过程、评价韧性，并对灾前加固、灾中应急和灾后恢复方案分别求解。

## 下载安装

1. 在 [v2026.11.24 发布页](https://github.com/1347508403-cmyk/medical-resilience-platform/releases/tag/v2026.11.24) 下载完整独立版 [MedicalPlatform-medical-portable-20261124.zip](https://github.com/1347508403-cmyk/medical-resilience-platform/releases/download/v2026.11.24/MedicalPlatform-medical-portable-20261124.zip)。
2. 在 Windows 10/11 x64 上将压缩包完整解压到可写目录。保留 `runtime/`、`backend/` 和 `outputs/` 的相对位置。
3. 双击 `启动医疗平台.cmd`，保留启动窗口。默认案例中心为 <http://127.0.0.1:4191/index.html?view=cases&system=medical>。若端口占用，以窗口打印的实际地址为准。
4. 首次使用或迁移后可双击 `运行检查.cmd`，在 `results/self-check.json` 查看验收结果。计算任务结束后可在启动窗口按 Ctrl+C 关闭服务。

## 源码与运行包

本仓库提交的是上述便携版的源码快照，包含启动脚本、计算服务、前端资源、工作簿模板与说明。GitHub 自动生成的 Source code 压缩包只含这些版本控制文件。完整独立版另附内置 Python 运行时、配套案例、运行快照与应急交通数据。直接运行启动器和执行便携自检均需要完整独立版。

| 维护内容 | 入口 |
| --- | --- |
| 启动流程、端口、配置加载 | [launch.py](launch.py) |
| HTTP 路由、案例与任务 | [server.py](backend/server.py)、[case_service.py](backend/case_service.py) |
| 功能分析与评价 | [medical_faulttree_service.py](backend/medical_faulttree_service.py) |
| 三阶段提升优化 | [medical_enhancement_service.py](backend/medical_enhancement_service.py)、[提升模块使用说明](说明/医疗韧性提升模块使用说明.md) |
| 前端页面与脚本 | [工程系统韧性评估平台界面设计](outputs/工程系统韧性评估平台界面设计/) |
| 本地验收 | [self_check.py](self_check.py) |

日常使用见[便携版使用说明](先读我-使用说明.txt)。运行 Gurobi 优化需要另行配置程序和许可，可参考 [Gurobi 求解器使用说明](Gurobi求解器使用说明.md)。
