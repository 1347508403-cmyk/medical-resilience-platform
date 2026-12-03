# Original functions from the user-confirmed 14-软件设计 source.
# Source SHA256: 0425c73d7faad216b6452e1bf60c9331c81269fcbf5611ad027bc10eaacc8b38
# Capacity/fault-tree formulas retained; recovery corrected in medical_recovery (v5).
import re
from statistics import NormalDist
from types import SimpleNamespace
import numpy as np
norm = SimpleNamespace(cdf=NormalDist().cdf)

def Accessibility_2SFCA(Node_pop, HTC, tt, hos_r):
    """
    两步移动搜寻法（Enhanced Two-Step Floating Catchment Area Method）计算医疗可达性。
    考虑供需双方的服务半径和距离衰减效应，评估区域内医疗资源的空间可达性。

    Parameters:
        Node_pop : ndarray, shape (num_Node, 1) - 各需求点（居民区）人口数量
        HTC      : ndarray, shape (num_hos, 1)   - 各供给点（医院）救治能力
        tt       : ndarray, shape (num_Node, num_hos) - 各需求点到各医院的通行时间矩阵
        hos_r    : ndarray, shape (num_hos, 1)   - 各医院服务半径（分钟）

    Returns:
        Acc : float - 区域整体医疗可达性指标
        A   : ndarray, shape (num_Node, 1) - 各需求点的可达性
    """
    # 获取需求点（居民区）和供给点（医院）的数量
    num_Node = Node_pop.shape[0]  # 区域内居民区数量
    num_hos = HTC.shape[0]        # 区域内医院数量

    # --- 第一步：计算各医院的供需比 R ---
    hos_Demand = np.zeros((num_hos, 1))  # 各医院服务范围内的人口总需求
    with np.errstate(divide='ignore', invalid='ignore'):
        for i in range(num_hos):         # 遍历每家医院
            for j in range(num_Node):    # 遍历每个居民区
                # 如果居民区j在医院i的服务半径内，将其人口计入该医院的需求
                if tt[j, i] <= hos_r[i, 0]:
                    hos_Demand[i, 0] = hos_Demand[i, 0] + Node_pop[j, 0]

        # 供需比 = 医院救治能力 / 服务范围内总人口
        # 除零和无穷大情况替换为0（医院服务范围内无人口时）
        R = HTC / hos_Demand
        R = np.nan_to_num(R, nan=0.0, posinf=0.0, neginf=0.0)

    # --- 第二步：计算距离衰减函数 f ---
    # 采用高斯衰减函数：f = exp(-0.5*(t/r)^2) / (1 - exp(-0.5))
    # 其中 t 为通行时间，r 为服务半径
    f = np.zeros((num_Node, num_hos))  # 距离衰减矩阵
    with np.errstate(divide='ignore', invalid='ignore'):
        for i in range(num_Node):      # 遍历每个居民区
            for j in range(num_hos):   # 遍历每家医院
                if tt[i, j] <= hos_r[j, 0]:  # 在服务半径内
                    if hos_r[j, 0] > 0:
                        # 高斯衰减函数
                        f[i, j] = np.exp(-0.5 * (tt[i, j] / hos_r[j, 0]) ** 2) / (1 - np.exp(-0.5))
                    else:
                        f[i, j] = 0  # 服务半径为0，不可达
                else:
                    f[i, j] = 0  # 超出服务半径，不可达

    # --- 第三步：计算各居民区的加权可达性 ---
    A = np.zeros((num_Node, 1))  # 各居民区的可达性指标
    for i in range(num_Node):
        # 加权求和：衰减函数 × 各医院供需比
        A[i, 0] = np.dot(f[i, :], R.flatten())

    # 区域整体可达性 = 各居民区可达性之和
    Acc = np.sum(A)

    return Acc, A

def CT(E1, E2, E3, E4, E5, E6, E7, E8, E9):
    """
    计算CT室失效概率。
    CT室由建筑空间、供电系统、控制系统、CT设备四部分串联组成。

    Parameters:
        E1, E2, E3 - 建筑空间组件可用概率（结构/非结构/基础）
        E4          - 市电供电可用概率
        E5          - 配电盘可用概率
        E6          - 备用电源可用概率
        E7, E8, E9  - CT设备组件可用概率（控制台/发生器/机架）

    Returns:
        fp : float - CT室失效概率
    """
    # 建筑空间不可用概率 = 1 - 三个建筑组件同时可用的概率
    P_UnavailableBuildingSpace = 1 - E1 * E2 * E3

    # 电源中断概率 = 市电断电 AND 备用电源故障（串联）
    P4 = 1 - E4  # 市电不可用概率
    P6 = 1 - E6  # 备用电源不可用概率
    P_PowerOutage = P4 * P6

    # 控制系统失效概率 = 配电盘故障 OR 电源中断
    P_ControlSystemFailure = 1 - E5 * (1 - P_PowerOutage)

    # CT设备损坏概率 = 三个CT组件中至少一个故障（串联）
    P_CTdamage = 1 - E7 * E8 * E9

    # CT室失效概率 = 1 - (建筑可用 AND 供电可用 AND 控制可用 AND CT设备可用)
    fp = 1 - (1 - P_UnavailableBuildingSpace) * E4 * (1 - P_ControlSystemFailure) * (1 - P_CTdamage)

    return fp

def DR(E1, E2, E3, E4, E5, E6, E7, E8, E9, E10):
    """
    计算DR室（数字化X射线摄影室）失效概率。
    DR室由建筑空间、供电系统、控制系统、DR设备四部分串联组成。

    Parameters:
        E1, E2, E3   - 建筑空间组件可用概率
        E4            - 市电供电可用概率
        E5            - 配电盘可用概率
        E6            - 备用电源可用概率
        E7, E8, E9, E10 - DR设备组件可用概率（控制台/发生器/检查床/吊架）

    Returns:
        fp : float - DR室失效概率
    """
    # 建筑空间不可用概率
    P_UnavailableBuildingSpace = 1 - E1 * E2 * E3

    # 电源中断概率
    P4 = 1 - E4
    P6 = 1 - E6
    P_PowerOutage = P4 * P6

    # 控制系统失效概率
    P_ControlSystemFailure = 1 - E5 * (1 - P_PowerOutage)

    # DR设备损坏概率 = 四个DR组件中至少一个故障
    P_DRdamage = 1 - E7 * E8 * E9 * E10

    # DR室失效概率
    fp = 1 - (1 - P_UnavailableBuildingSpace) * E4 * (1 - P_ControlSystemFailure) * (1 - P_DRdamage)

    return fp

def OR(E1, E2, E3, E4, E5, E6, E7, E8, E9, E10, E11, E12, E13):
    """
    计算OR室（手术室）失效概率。
    OR室由建筑空间、医疗设备、供电系统、医疗气体四部分串联组成。

    Parameters:
        E1~E3        - 建筑空间组件可用概率
        E4~E10       - 手术设备组件可用概率（除颤仪/监护仪/麻醉机/手术灯/电刀/吸引器/手术床）
        E11, E12     - 供电组件可用概率（市电/备用电源）
        E13          - 医疗气体可用概率

    Returns:
        fp : float - OR室失效概率
    """
    # 建筑空间不可用概率
    P_UnavailableBuildingSpace = 1 - E1 * E2 * E3

    # 手术设备损坏概率 = 七个设备组件中至少一个故障
    P_EquipmentDamage = 1 - E4 * E5 * E6 * E7 * E8 * E9 * E10

    # 供电中断概率 = 市电 AND 备用电源同时故障
    P11 = 1 - E11
    P12 = 1 - E12
    P_PowerInterruption = P11 * P12

    # OR室失效概率
    fp = 1 - (1 - P_UnavailableBuildingSpace) * (1 - P_EquipmentDamage) * (1 - P_PowerInterruption) * E13

    return fp

def MGP(E1, E2, E3, E4, E5):
    """
    计算医疗气体系统失效概率。
    气体系统由气源和输配管道两部分串联组成。

    Parameters:
        E1, E2 - 气源组件可用概率（两个气源互为备份）
        E3, E4, E5 - 输配管道组件可用概率

    Returns:
        fp : float - 医疗气体系统失效概率
    """
    # 气源损坏概率 = 两个气源同时故障（并联取"与"）
    P1 = 1 - E1
    P2 = 1 - E2
    P_GasStoreDamage = P1 * P2

    # 气体系统失效概率 = 气源损坏 OR 管道故障
    fp = 1 - (1 - P_GasStoreDamage) * E3 * E4 * E5

    return fp

def HVAC(E1, E2, E3, E4, E5, E6, E7, E8, E9):
    """
    计算暖通空调系统（HVAC）失效概率。
    暖通系统各组件串联，任一组件故障则系统失效。

    Parameters:
        E1~E9 - 暖通系统各组件可用概率（新风机组/空调机组/风机/风管/水管/阀门/温控器/过滤器/消声器）

    Returns:
        fp : float - 暖通系统失效概率
    """
    # 所有组件串联，任一故障即系统失效
    fp = 1 - E1 * E2 * E3 * E4 * E5 * E6 * E7 * E8 * E9

    return fp

def PS(E1, E2, E3, E4, E5, E6):
    """
    计算供电系统失效概率。
    供电系统由外部电源和内部配电两部分串联组成。

    Parameters:
        E1, E2, E3 - 外部电源可用概率（市电/备用电源1/备用电源2）
        E4, E5, E6 - 内部配电组件可用概率

    Returns:
        fp : float - 供电系统失效概率
    """
    # 外部电源中断概率 = 三个电源同时故障
    P1 = 1 - E1
    P2 = 1 - E2
    P3 = 1 - E3
    P_PowerOutage = P1 * P2 * P3

    # 内部配电损坏概率 = 三个配电组件中至少一个故障
    P_ElectricityDistributionDamage = 1 - E4 * E5 * E6

    # 供电系统失效概率 = 外部电源中断 OR 内部配电损坏
    fp = 1 - (1 - P_PowerOutage) * (1 - P_ElectricityDistributionDamage)

    return fp

def Hospitaltreatmentcapability(A, T, numHos):
    """
    计算单体医院在时段T内各伤情等级的救治能力（人）。
    基于各类医务人员和医疗资源的数量、工作系数和单次救治时间确定。

    Parameters:
        A      : ndarray, shape (numHos, 7) - 各医院的医疗资源数量
                 列顺序：医生, 护士, 麻醉医生, 放射医生, 放射科室, 手术室, 病床
        T      : float - 救治时段长度（小时）
        numHos : int - 医院数量

    Returns:
        c : ndarray, shape (numHos, 3) - 各医院在时段T内各伤情的救治能力
           列顺序：轻度, 中度, 重度伤员
    """
    # B矩阵：各类资源在不同伤情等级上的参与系数
    #   原始为7行（资源类型）×3列（伤情等级），转置后为3行×7列
    #   资源类型：医生, 护士, 麻醉医生, 放射医生, 放射科室, 手术室, 病床
    #   伤情等级：轻度(行0), 中度(行1), 重度(行2)
    B = np.array([
        [1, 1, 2],     # 医生
        [1, 2, 3],     # 护士
        [0, 0, 1],     # 麻醉医生
        [0, 1, 1],     # 放射医生
        [0, 1, 1],     # 放射科室
        [0, 0, 1],     # 手术室
        [0, 1, 1]      # 病床
    ]).T  # 转置后 shape: (3, 7)

    # t矩阵：各类资源对不同伤情的单次救治耗时（小时）
    t = np.array([
        [0.25, 0.5, 3],     # 医生
        [0.25, 0.5, 3],     # 护士
        [0, 0, 3],          # 麻醉医生
        [0, 0.25, 0.25],    # 放射医生
        [0, 0.25, 0.25],    # 放射科室
        [0, 0, 2.5],        # 手术室
        [0, 24, 72]         # 病床
    ]).T  # 转置后 shape: (3, 7)

    c = np.zeros((numHos, 3))  # 各医院各伤情等级的救治能力

    for i in range(numHos):
        with np.errstate(divide='ignore', invalid='ignore'):  # 忽略除以0警告
            # 救治能力 = (资源数量 / 参与系数 / 单次耗时) × 时段长度
            # 取所有资源中的最小值（短板效应）
            capability3 = (A[i, :] / B[2, :] / t[2, :]) * T  # 重度伤员
            capability2 = (A[i, :] / B[1, :] / t[1, :]) * T  # 中度伤员
            capability1 = (A[i, :] / B[0, :] / t[0, :]) * T  # 轻度伤员

        # 取各资源中能力最小的（瓶颈资源决定上限）
        # 用np.nanmin忽略0/0产生的NaN值，用np.where将inf替换为nan
        c[i, 2] = np.nanmin(np.where(np.isinf(capability3), np.nan, capability3))
        c[i, 1] = np.nanmin(np.where(np.isinf(capability2), np.nan, capability2))
        c[i, 0] = np.nanmin(np.where(np.isinf(capability1), np.nan, capability1))  # 轻伤能力直接取资源瓶颈，不做额外折减

    return c

def RECOVERY(RS_H, teamH_num, RT_H, Node_pop, HTC, HTC_pre, tt, hos_r, tk, numHos, *, return_details=False, restore_zero_duration=False):
    """Return exact area, day-0-inclusive curve and functional recovery time.

    Functional recovery is the first event reaching the pre-earthquake level;
    all repair completion time is returned separately in optional details.
    """
    from .medical_recovery import recovery
    return recovery(RS_H, teamH_num, RT_H, Node_pop, HTC, HTC_pre, tt, hos_r, tk,
                    numHos, return_details=return_details, restore_zero_duration=restore_zero_duration)


def parse_value_from_raw(cell_value, unit_to_remove=None):
    """
    解析原始DataFrame中的单元格值。
    处理字符串（去除单位）、数字和特殊值（'-'、空值）。

    Parameters:
        cell_value    : 单元格值（字符串或数字）
        unit_to_remove : 要去除的单位字符串（当前未使用）

    Returns:
        float - 解析后的数值，无效值返回NaN
    """
    if isinstance(cell_value, str):
        if cell_value == '-':
            return np.nan
        # 用正则表达式去除所有非数字字符（保留小数点和负号）
        cleaned_str = re.sub(r'[^\d.\-]', '', cell_value)
        return float(cleaned_str) if cleaned_str else np.nan
    elif isinstance(cell_value, (int, float)):
        return float(cell_value)
    return np.nan

def DepartmentAvailability(raw_df, FragilitiesParameters, PFA, PFV, PFD, IDR, E_waibu, trace=None):
    """
    基于地震易损性曲线计算各类医疗科室的失效概率。
    通过46类建筑和设备构件的易损性参数，结合地震工程需求参数（EDP），
    逐层计算供电、暖通、医疗气体等子系统，最终得到CT室/DR室/OR室/病床的失效概率。

    Parameters:
        raw_df               : DataFrame - 构件易损性数据表（46行，含θ和β参数）
        FragilitiesParameters : ndarray - 各构件的易损性参数组数
        PFA, PFV, PFD, IDR   : float - 各类地震工程需求参数
        E_waibu              : float - 外部供电可用概率

    Returns:
        fp_DR  : float - DR室失效概率
        fp_CT  : float - CT室失效概率
        fp_OR  : float - OR室失效概率
        fp_BED : float - 病床失效概率
    """
    component = []

    # --- 遍历46类构件，计算各自的失效概率 ---
    for i in range(46):
        excel_row_index = i + 2  # Excel行号（跳过标题行）
        row_data = []

        # 获取构件名称和类型
        comp_name = raw_df.iloc[excel_row_index, 1]
        comp_type = raw_df.iloc[excel_row_index, 2]
        row_data.append(comp_name)
        row_data.append(comp_type)

        probabilities = []

        # 根据构件类型（PFA/PFV/PFD/IDR）和易损性参数，计算超越概率
        # 采用对数正态分布：P(DS|EDP) = Φ((1/β) × ln(EDP/θ))
        num_params = int(FragilitiesParameters[i])  # 该构件的参数组数

        if comp_type == 'PFA':
            for j in range(1, num_params + 1):
                beta = parse_value_from_raw(raw_df.iloc[excel_row_index, 10 - j])
                theta_y = parse_value_from_raw(raw_df.iloc[excel_row_index, 7 - j])
                probabilities.append(norm.cdf(1 / beta * np.log(PFA / theta_y)))

        elif comp_type == 'PFV':
            for j in range(1, num_params + 1):
                beta = parse_value_from_raw(raw_df.iloc[excel_row_index, 10 - j])
                theta_y = parse_value_from_raw(raw_df.iloc[excel_row_index, 7 - j])
                probabilities.append(norm.cdf(1 / beta * np.log(PFV / theta_y)))

        elif comp_type == 'PFD':
            for j in range(1, num_params + 1):
                beta = parse_value_from_raw(raw_df.iloc[excel_row_index, 10 - j])
                theta_y = parse_value_from_raw(raw_df.iloc[excel_row_index, 7 - j])
                probabilities.append(norm.cdf(1 / beta * np.log(PFD / theta_y)))

        elif comp_type == 'IDR':
            for j in range(1, num_params + 1):
                beta = parse_value_from_raw(raw_df.iloc[excel_row_index, 10 - j])
                theta_y = parse_value_from_raw(raw_df.iloc[excel_row_index, 7 - j])
                probabilities.append(norm.cdf(1 / beta * np.log(IDR / theta_y)))

        row_data.append(probabilities)  # 各损伤状态的超越概率列表

        # 取最小值作为构件失效概率（保守估计）
        failure_prob = np.nanmin(probabilities)
        row_data.append(failure_prob)       # 构件失效概率

        # 组件可用概率 = 1 - 失效概率
        availability_prob = 1 - failure_prob
        row_data.append(availability_prob)  # 组件可用概率

        component.append(row_data)

    # ==================== 计算各子系统失效概率 ====================

    # --- 供电系统（PS）失效概率 ---
    # MATLAB索引: 27(外部供电), 24(配电盘1), 25(配电盘2), 26(备用电源)
    # Python索引: 26, 23, 24, 25
    fp_PS = PS(E_waibu, E_waibu, component[26][4], component[23][4], component[24][4], component[25][4])

    # --- 各子系统共用的电源中断概率 ---
    # 外部供电故障 AND 市电配电故障
    P_PowerInterruption = (1 - E_waibu) * component[26][3]
    E_PowerInterruption = 1 - P_PowerInterruption  # 供电可用概率

    # --- 暖通系统（HVAC）失效概率 ---
    # MATLAB索引: 16-23 → Python索引: 15-22，加上1-fp_PS作为供电输入
    fp_HVAC = HVAC(component[15][4], component[16][4], component[17][4], component[18][4], component[19][4],
                   component[20][4], component[21][4], component[22][4], 1 - fp_PS)

    # --- 医疗气体系统（MGP）失效概率 ---
    # 气源(45)、空气压缩机(16)、输气管道(10)、供电(1-fp_PS)
    fp_MGP = MGP(component[45][4], component[45][4], component[16][4], component[10][4], 1 - fp_PS)

    # --- DR室失效概率 ---
    # 建筑空间(2,0,1-fp_HVAC)、供电(E_PowerInterruption)、设备(28,39,29,42,44)、配电(25)
    fp_DR = DR(component[2][4], component[0][4], 1 - fp_HVAC, E_PowerInterruption, component[28][4], component[39][4],
               component[29][4], component[42][4], component[44][4], component[25][4])

    # --- CT室失效概率 ---
    # 建筑空间(2,0,1-fp_HVAC)、供电(E_PowerInterruption)、设备(28,39,43,42)、配电(23)
    fp_CT = CT(component[2][4], component[0][4], 1 - fp_HVAC, E_PowerInterruption, component[28][4], component[39][4],
               component[43][4], component[42][4], component[23][4])

    # --- OR室（手术室）失效概率 ---
    # 建筑空间(2,0,1-fp_HVAC)、设备(41,38,36,44,37,33,35,39)、供电(1-fp_PS,39)、气体(1-fp_MGP)
    fp_OR = OR(component[2][4], component[0][4], 1 - fp_HVAC, component[41][4], component[38][4], component[36][4],
               component[44][4], component[37][4], component[33][4], component[35][4], 1 - fp_PS, component[39][4],
               1 - fp_MGP)

    # --- 病床失效概率 ---
    # 直接取病床构件(42)的失效概率
    fp_BED = component[42][3]

    if trace is not None:
        trace.update(components=component, subsystem_failure={"PS": fp_PS, "HVAC": fp_HVAC, "MGP": fp_MGP})
    return fp_DR, fp_CT, fp_OR, fp_BED

def EDP_MatrixExtension(EDPs):
    """
    将少量地震动的EDP样本扩充至大量随机样本。
    假设ln(EDP)服从多元正态分布，通过特征值分解生成新的随机样本。

    Parameters:
        EDPs : ndarray, shape (n_gm, n_var) - 原始EDP矩阵
               n_gm=20（原始地震动数），n_var=4×楼层数

    Returns:
        W : ndarray, shape (1000, n_var) - 扩充后的EDP矩阵
    """
    num_realization = 1000  # 目标样本数

    # Step 1: 取自然对数（确保正值）
    if np.any(EDPs <= 0):
        raise ValueError("EDP values must be positive for log-transformation.")
    lnEDPs = np.log(EDPs)

    n_gm, n_var = lnEDPs.shape

    # Step 2: 计算对数EDP的均值向量
    lnEDPs_mean = np.mean(lnEDPs, axis=0)

    # Step 3: 计算协方差矩阵（按列计算变量）
    lnEDPs_cov = np.cov(lnEDPs, rowvar=False)

    # Step 4: 计算协方差矩阵的秩（处理秩亏情况）
    lnEDPs_cov_rank = np.linalg.matrix_rank(lnEDPs_cov, tol=1e-10)

    # Step 5: 不做协方差膨胀（与原始MATLAB代码一致）
    lnEDPs_cov_inflated = lnEDPs_cov

    # Step 6: 特征值分解
    D2_total, L_total = np.linalg.eigh(lnEDPs_cov_inflated)

    # Step 7: 提取非零特征值对应的子空间
    if lnEDPs_cov_rank >= n_var:
        L_use = L_total  # 满秩，使用全部
        D2_use = D2_total
    else:
        idx = slice(-lnEDPs_cov_rank, None)  # 取最后rank个（最大）
        L_use = L_total[:, idx]
        D2_use = D2_total[idx]

    # Step 8: 构造 Λ^(1/2) = L_use @ diag(sqrt(D2_use))
    D_use = np.diag(np.sqrt(np.maximum(D2_use, 0)))  # 防止负特征值

    # Step 9: 生成标准正态随机数
    if lnEDPs_cov_rank >= n_var:
        U = np.random.randn(n_var, num_realization)
    else:
        U = np.random.randn(lnEDPs_cov_rank, num_realization)

    # Step 10: 生成新样本 Z = L_use @ D_use @ U + mean
    Lambda = L_use @ D_use
    Z = Lambda @ U + lnEDPs_mean[:, np.newaxis]

    # Step 11: 指数还原到原始尺度
    W = np.exp(Z).T

    return W
