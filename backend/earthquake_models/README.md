# 地震场景模型适配说明

源目录为用户指定的 `F:/学术相关/5-任务/29-数据底座/7-地震动模块`；原目录未修改。原文件路径与 SHA-256 见 `provenance.json`。

## 设防参数与统一 PGA

平台复用既有 `backend/fortification` 全国所在地库及附录 E 场地系数表。按用户提供的《GB18306全国PGA情景表_五类场地_三水准.xlsx》顺序计算：先从Ⅱ类基本 PGA 乘地震水准系数，再在该水准Ⅱ类 PGA 处对 Fa 分段线性插值，最后乘 Fa。默认多遇 1/3、基本 1、罕遇 2 是原表的研究取值；罕遇系数可改并记录。不是在行政区之间空间插值，也不把乡镇政府所在地参数外推到整个辖区。

## 用户 Python 衰减模型

`provided_attenuation.py` 适配原脚本从 `function_faulttype` 至 `calculate` 的数值函数，沿用常量与距离算法，并按下述说明修正倾角单位。移除了命令行和 GeoTIFF 加载副作用；以平台当前案例场点坐标和用户明确输入的统一 Vs30 运行。尚未接入缺失的 `vs30_mosaic.tif`。

原 `calculate` 名为 `*_median` 的返回量实际是自然对数均值；平台对其取指数得到中位 PGA(g) 与 PGV(cm/s)。随机场沿用原相关函数 `exp(-3d/30)`。平台用局部 NumPy Generator 取代原全局随机状态，确保同一种子重复、各任务互不污染。保留原程序事件间残差逐场点独立、PGA/PGV 分别抽样的实现，并在每个成果的 provenance 中披露；没有擅自改成统一事件项或联合强度模型。

GeographicLib 2.1 是从本机 QGIS 安装目录复制的纯 Python 依赖；原 MIT/X11 许可证保留在 `../_vendor/geographiclib-2.1.dist-info/licenses/LICENSE`。缺省环境无 SciPy，因此原独立 sampler 的 SciPy 导入放在该函数内部；平台自己的 sampler 只使用 NumPy，并未调用它。

输入范围属于应用数值校验，不代表模型适用性已经验证。断层类型仅开放原脚本 main 所验证的 1/2/3，虽然底层另有类型 4 分支。一次最多 500 个场点，避免稠密相关矩阵造成长时阻塞。

版本 `earthquake-fields-v2` 修正了平台副本的倾角单位：原脚本 delta 为角度，GMPE 的 term5、term12 现在均先用 `np.radians(delta)` 转弧度再取余弦。修正对照 [OpenQuake CY2014 实现](https://docs.openquake.org/oq-engine/manual/latest/_modules/openquake/hazardlib/gsim/chiou_youngs_2014.html) 的倾角单位处理，外部原文件未改，原文件哈希仍保留。此处只校正明确的单位错误，不代表整个用户模型与 OpenQuake 完全等价。数值测试在 Vs30=1130、Hw=0、M=6 及其他参数固定时核验 `lnPGA(90°)−lnPGA(0°)=0.4536/cosh(3)`，并核验垂直断层的上盘余弦项为零；两项测试均先在旧式下失败，再在修正后通过。

医疗场强只保存场景记录，既有楼层 EDP 不变。道路把每组件 PGA 写成新数据集中的场景表，保留原基础文件及历史输入；PGV 不替代 RGD。上传场景缺少 RGD 时，既有道路模型会使用 PGA 数值代理，导出列 `road_rgd_source` 及 provenance 明确标记该代理来源，不把它视为实测位移。生成数据集只有在前端保存案例后才绑定。

## 条件谱选波准备包

`conditional_selection` 内是用户 RAR 中的 Jayaram / Lin / Baker 2010 原程序及 NGA 响应谱元数据，保留作者注释。程序确实通过选波和缩放匹配条件反应谱均值与方差。平台 `medical_motion_selection.py` 为可执行 Python 移植，读取原 CB2008 系数与 MAT 数据；结果记录随机流、无效数据过滤等适配差异。原 MATLAB 批处理尚未完成运行验证。压缩包没有原始加速度时程；获取选中记录后，`medical_motion_waveforms.py` 可进行真实调幅与反应谱复核。此阶段不修改波形形状，也不计算楼层 EDP。

平台可导出写入用户参数的 MATLAB 准备包；这一步未执行选波，也未生成加速度时程。已发现本机 MATLAB 可执行文件，但其授权及可用统计函数未在该接口中验证。准备包仅适用于当前医疗案例；非医疗案例拒绝调用。任意目标谱和非 5% 阻尼元数据需后续适配。目标 PGA 保存在准备包中，不伪装成已经参与原 Sa(T1) 调幅。

原目录未提供额外许可证文本，未为原模型擅自添加授权声明。
