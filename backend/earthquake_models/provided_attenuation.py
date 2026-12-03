# User-provided numerical core; see provenance.json. No CLI or raster side effects.
import numpy as np
import pandas as pd
try:
    from geographiclib.geodesic import Geodesic
except ModuleNotFoundError:
    # Local pure-Python dependency copied from the user's installed QGIS package.
    # Keep the supplied WGS84 geodesic algorithm; do not replace it with a spherical approximation.
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '_vendor'))
    from geographiclib.geodesic import Geodesic
from math import radians, sin, cos, sqrt, atan2
import os
import argparse
import datetime
from openpyxl import load_workbook  # 读取已有Excel用load_workbook
from openpyxl import Workbook  # 新建Excel用Workbook


def function_faulttype(faulttype):
    if faulttype == 1:
        delta = 90.
    elif faulttype == 2:
        delta = 50.
    elif faulttype == 3:
        delta = 40.
    elif faulttype == 4:
        delta = 45.
    return delta


def function_faultsize(M, faulttype, delta):
    if faulttype == 1:
        L = 10 ** (0.62 * M - 2.57)
        W = 10 ** (0.27 * M - 0.76)
        Zhyp = 0.68 * M + 5.63
    elif faulttype == 2:
        L = 10 ** (0.5 * M - 1.88)
        W = 10 ** (0.35 * M - 1.14)
        Zhyp = -0.2 * M + 11.24
    elif faulttype == 3:
        L = 10 ** (0.58 * M - 2.42)
        W = 10 ** (0.41 * M - 1.61)
        Zhyp = -0.2 * M + 11.24

    elif faulttype == 4:
        L = 10 ** (0.59 * M - 2.44)
        W = 10 ** (0.32 * M - 1.01)
        Zhyp = 0.61 * M + 7.08

    Ztor = max(0, Zhyp - 0.6 * W * np.sin(np.pi / 180 * delta))
    return L, W, Zhyp, Ztor


def funtion_source_reciever(Hlon, Hlat, Rlon, Rlat, strike):
    geodict = Geodesic.WGS84.Inverse(Hlat, Hlon, Rlat, Rlon)
    distance = geodict['s12'] / 1000
    az = geodict['azi1']
    sita = az - strike
    if sita < -180:
        sita_final = sita + 360
    elif sita > 180:
        sita_final = sita - 360
    else:
        sita_final = sita
    return distance, sita_final


def function_Rx(L, W, Ztor, hypx, hypy, delta, Repi, sita):
    # calculate Rx and alpha
    if sita >= 0 and sita <= 90:
        RY0_star = Repi * np.cos(np.pi / 180 * sita) - L * (1 - hypy)
        # situation 1
        if RY0_star > 0:
            Rx = Repi * np.sin(np.pi / 180 * sita) + W * np.cos(np.pi / 180 * delta) * hypx
            RY0 = RY0_star
            alpha = np.arctan(Rx / RY0) * (180 / np.pi)
        # sitaution 2
        elif RY0_star <= 0:
            Rx = Repi * np.sin(np.pi / 180 * sita) + W * np.cos(np.pi / 180 * delta) * hypx
            RY0 = 0
            alpha = 90

    elif sita > 90 and sita <= 180:
        RY0_star = Repi * np.cos(np.pi / 180 * (180 - sita)) - L * (1 - hypy)
        # situation 3
        if RY0_star <= 0:
            Rx = Repi * np.sin(np.pi / 180 * (180 - sita)) + W * np.cos(np.pi / 180 * delta) * hypx
            RY0 = 0
            alpha = 90
        # sitaution 4
        elif RY0_star > 0:
            Rx = Repi * np.sin(np.pi / 180 * (180 - sita)) + W * np.cos(np.pi / 180 * delta) * hypx
            RY0 = RY0_star
            alpha = 180 - np.arctan(Rx / RY0) * (180 / np.pi)

    elif sita >= -180 and sita < -90:
        RY0_star = Repi * np.cos(np.pi / 180 * (180 - np.abs(sita))) - L * (1 - hypy)
        # situation 5
        if RY0_star > 0:
            Rx = -Repi * np.sin(np.pi / 180 * (180 - np.abs(sita))) + W * np.cos(np.pi / 180 * delta) * hypx
            # situation 5A
            if Rx < 0:
                RY0 = RY0_star
                alpha = -180 - np.arctan(Rx / RY0) * (180 / np.pi)
            # situation 5B
            elif Rx >= 0:
                RY0 = RY0_star
                alpha = 180 - np.arctan(Rx / RY0) * (180 / np.pi)
                # situation6
        elif RY0_star <= 0:
            Rx = -Repi * np.sin(np.pi / 180 * (180 - np.abs(sita))) + W * np.cos(np.pi / 180 * delta) * hypx
            # situation 6A
            if Rx < 0:
                RY0 = 0
                alpha = -90
                # situation 6B
            elif Rx >= 0:
                RY0 = 0
                alpha = 90

    elif sita >= -90 and sita < 0:
        RY0_star = Repi * np.cos(np.pi / 180 * sita) - L * (1 - hypy)
        # situation 7
        if RY0_star <= 0:
            Rx = -Repi * np.sin(np.pi / 180 * np.abs(sita)) + W * np.cos(np.pi / 180 * delta) * hypx
            # situation 7A
            if Rx < 0:
                RY0 = 0
                alpha = -90
            # situation 7B
            elif Rx >= 0:
                RY0 = 0
                alpha = 90
        # situation 8
        elif RY0_star > 0:
            Rx = -Repi * np.sin(np.pi / 180 * np.abs(sita)) + W * np.cos(np.pi / 180 * delta) * hypx
            RY0 = RY0_star
            alpha = np.arctan(Rx / RY0) * (180 / np.pi)

    return Rx, RY0, alpha


def function_Rjb(W, delta, Rx, RY0, alpha):
    if delta == 90:
        Rjb = np.sqrt(Rx ** 2 + RY0 ** 2)
    else:
        if alpha >= -180 and alpha < 0:
            Rjb = np.sqrt(Rx ** 2 + RY0 ** 2)
        elif alpha == 90:
            if Rx >= 0 and Rx <= (W * np.cos(np.pi / 180 * delta)):
                Rjb = 0
            elif Rx > (W * np.cos(np.pi / 180 * delta)):
                Rjb = Rx - W * np.cos(np.pi / 180 * delta)
        else:
            if Rx >= 0 and Rx <= (W * np.cos(np.pi / 180 * delta)):
                Rjb = RY0
            elif Rx > (W * np.cos(np.pi / 180 * delta)):
                Rjb = np.sqrt((Rx - W * np.cos(np.pi / 180 * delta)) ** 2 + RY0 ** 2)
    return Rjb


def function_Rrup(delta, Rx, Ztor, W, RY0):
    if delta == 90:
        Rrup = np.sqrt(Rx ** 2 + RY0 ** 2 + Ztor ** 2)
    else:
        if Rx < (Ztor * np.tan(np.pi / 180 * delta)):
            Rrup = np.sqrt(Rx ** 2 + RY0 ** 2 + Ztor ** 2)
        elif Rx >= (Ztor * np.tan(np.pi / 180 * delta)) and Rx <= (
                (Ztor * np.tan(np.pi / 180 * delta)) + W / np.cos(np.pi / 180 * delta)):
            Rrup = np.sqrt((Rx * np.sin(np.pi / 180 * delta) + Ztor * np.tan(np.pi / 180 * delta)) ** 2 + RY0 ** 2)
        elif Rx > ((Ztor * np.tan(np.pi / 180 * delta)) + W / np.cos(np.pi / 180 * delta)):
            Rrup = np.sqrt(
                (Rx - W * np.cos(np.pi / 180 * delta)) ** 2 + (Ztor + W * np.sin(np.pi / 180 * delta)) ** 2 + RY0 ** 2)
    return Rrup


def function_main(M, Rrup, Rjb, Rx, Ztor, delta, faulttype, Vs30):
    # 不考虑上盘效应
    Hw = 0

    # Vs30为测量值
    FVs30 = 1

    # 地区为中国
    region = 3

    # 覆盖层厚度Z10未知
    Z10 = 999

    # style of faulting
    if faulttype == 3:  # 逆断层
        Frv = 1
        Fnm = 0
    elif faulttype == 2:  # 正断层
        Frv = 0
        Fnm = 1
    elif faulttype == 1:  # 走滑断层
        Frv = 0
        Fnm = 0
    # Compute pga or pgv and:
    pga_median, pga_tau, pga_sigmaNL0 = function_sub(M, 1, Rrup, Rjb, Rx, Ztor, delta, Frv, Fnm, Hw, Z10, Vs30, FVs30,
                                                     region)
    pgv_median, pgv_tau, pgv_sigmaNL0 = function_sub(M, 0, Rrup, Rjb, Rx, Ztor, delta, Frv, Fnm, Hw, Z10, Vs30, FVs30,
                                                     region)
    return pga_median, pga_tau, pga_sigmaNL0, pgv_median, pgv_tau, pgv_sigmaNL0


def function_sub(M, ip, Rrup, Rjb, Rx, Ztor, delta, Frv, Fnm, Hw, Z10, Vs30, FVs30, region):
    # coeeficients
    c2 = np.array([1.06, 1.06])
    c4 = np.array([-2.1, -2.1])
    c4a = np.array([-0.5, -0.5])
    crb = np.array([50, 50])
    c8 = np.array([0.2154, 0.0])
    c8a = np.array([0.2695, 0.2695])
    c1 = np.array([2.3549, -1.5065])
    c1a = np.array([0.1650, 0.1650])
    c1b = np.array([-0.0626, -0.2550])
    c1c = np.array([-0.1650, -0.1650])
    c1d = np.array([0.0626, 0.2550])
    cn = np.array([3.3024, 16.0875])
    cm = np.array([5.4230, 4.9993])
    c3 = np.array([2.3152, 1.9636])
    c5 = np.array([5.8096, 6.4551])
    chm = np.array([3.0514, 3.0956])
    c6 = np.array([0.4407, 0.4908])
    c7 = np.array([0.0324, 0.0352])
    c7b = np.array([0.0097, 0.0462])
    c8b = np.array([5.0000, 0.4833])
    c9 = np.array([0.3079, 0.9228])
    c9a = np.array([0.1000, 0.1202])
    c9b = np.array([6.5000, 6.8607])
    c11 = np.array([0.0, 0.0])
    c11b = np.array([-0.3834, -0.4536])
    cg1 = np.array([-0.001852, -0.007146])
    cg2 = np.array([-0.007403, -0.006758])
    cg3 = np.array([4.3439, 4.2542])
    phi1 = np.array([-0.7936, -0.5210])
    phi2 = np.array([-0.0699, -0.1417])
    phi3 = np.array([-0.008444, -0.007010])
    phi4 = np.array([5.41, 0.102151])
    phi5 = np.array([0.0202, 0.0])
    phi6 = np.array([300, 300])
    tau1 = np.array([0.3894, 0.4000])
    tau2 = np.array([0.2578, 0.2600])
    sigma1 = np.array([0.4785, 0.4912])
    sigma2 = np.array([0.3629, 0.3762])
    sigma3 = np.array([0.7504, 0.8000])
    gamma_Wn = np.array([0.3350, 0.7594])

    # fmag
    term6 = c2[ip] * (M - 6)
    term7 = (c2[ip] - c3[ip]) / cn[ip] * np.log(1 + np.exp(cn[ip] * (cm[ip] - M)))

    # Distance Scaling and attenuation term
    term8 = c4[ip] * np.log(Rrup + c5[ip] * np.cosh(c6[ip] * max(M - chm[ip], 0)))
    term9 = (c4a[ip] - c4[ip]) * np.log(np.sqrt(Rrup ** 2 + crb[ip] ** 2))
    term10 = (cg1[ip] + cg2[ip] / (np.cosh(max(M - cg3[ip], 0)))) * Rrup
    term10 = gamma_Wn[ip] * term10

    # style of faulting
    term2 = (c1a[ip] + c1c[ip] / (np.cosh(2 * max(M - 4.5, 0)))) * Frv
    term3 = (c1b[ip] + c1d[ip] / np.cosh(2 * max(M - 4.5, 0))) * Fnm

    # Ztor term
    if Frv == 1:
        E_Ztor = (max(2.704 - 1.226 * max(M - 5.849, 0), 0)) ** 2
    else:
        E_Ztor = (max(2.673 - 1.136 * max(M - 4.970, 0), 0)) ** 2

    if Ztor == 999:
        Ztor = E_Ztor

    delta_ZTOR = Ztor - E_Ztor

    term4 = (c7[ip] + c7b[ip] / np.cosh(2 * max(M - 4.5, 0))) * delta_ZTOR

    # Hanging wall term
    # delta is supplied in degrees, consistently with the geometric distance functions.
    term12 = c9[ip] * Hw * np.cos(np.radians(delta)) * (c9a[ip] + (1 - c9a[ip]) * np.tanh(Rx / c9b[ip])) * (
            1 - np.sqrt(Rjb ** 2 + Ztor ** 2) / (Rrup + 1))

    # Basin Depth term
    # Z1.0 (m) ~ Vs30 (m/s) relationship

    z_1 = np.exp(-7.15 / 4 * np.log((Vs30 ** 4 + 570.94 ** 4) / (1360 ** 4 + 570.94 ** 4)))

    if Z10 == 999:
        d_Z1 = 0
    else:
        d_Z1 = Z10 * 1000 - z_1

    # Dip term
    term5 = (c11[ip] + c11b[ip] / np.cosh(2 * max(M - 4.5, 0))) * (np.cos(np.radians(delta)) ** 2)

    # Directivity
    term11 = c8[ip] * max(1 - np.max(Rrup - 40, 0) / 30, 0) * min(max(M - 5.5, 0) / 0.8, 1) * np.exp(
        -c8a[ip] * (M - c8b[ip]) ** 2) * 0

    term1 = c1[ip]

    ln_yrefij = term1 + term2 + term3 + term4 + term5 + term6 + term7 + term8 + term9 + term10 + term11 + term12

    yrefij = np.exp(ln_yrefij);

    # Site response
    term14 = phi1[ip] * min(np.log(Vs30 / 1130), 0)
    term15 = phi2[ip] * (np.exp(phi3[ip] * (min(Vs30, 1130) - 360)) - np.exp(phi3[ip] * (1130 - 360))) * np.log(
        (yrefij + phi4[ip]) / phi4[ip])
    term16 = phi5[ip] * (1 - np.exp(-d_Z1 / phi6[ip]))

    Sa_ln = ln_yrefij + term14 + term15 + term16

    # 计算标准差
    Finferred = (FVs30 == 0)
    Fmeasured = (FVs30 == 1)

    NL0 = phi2[ip] * (np.exp(phi3[ip] * (min(Vs30, 1130) - 360)) - np.exp(phi3[ip] * (1130 - 360))) * (
            yrefij / (yrefij + phi4[ip]));
    sigmaNL0 = (sigma1[ip] + (sigma2[ip] - sigma1[ip]) / 1.5 * (min(max(M, 5), 6.5) - 5)) * np.sqrt(
        (sigma3[ip] * Finferred + 0.7 * Fmeasured) + (1 + NL0) ** 2);

    tau = tau1[ip] + (tau2[ip] - tau1[ip]) / 1.5 * (min(max(M, 5), 6.5) - 5);
    sigma = np.sqrt((1 + NL0) ** 2 * tau ** 2 + sigmaNL0 ** 2);

    # 计算均值与采样值
    #    median = np.exp(Sa_ln)
    #    sample=np.exp(Sa_ln + random.normalvariate(0,sigma))

    return Sa_ln, tau, sigmaNL0


def haversine(lonlat1, lonlat2):
    """计算两点之间的大圆距离（单位：km）"""
    R = 6371  # 地球半径，单位km
    lon1, lat1 = radians(lonlat1[0]), radians(lonlat1[1])
    lon2, lat2 = radians(lonlat2[0]), radians(lonlat2[1])

    dlon = lon2 - lon1
    dlat = lat2 - lat1

    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))
    return R * c


def compute_distance_matrix(lon_lat):
    """计算距离矩阵"""
    N = lon_lat.shape[0]
    dist_mat = np.zeros((N, N))
    for i in range(N):
        for j in range(i + 1, N):
            dist = haversine(lon_lat[i], lon_lat[j])
            dist_mat[i, j] = dist
            dist_mat[j, i] = dist
    return dist_mat


def correlation_model(d):
    """空间相关性模型（如Jayaram and Baker 2009, 指数衰减）"""
    return np.exp(-3 * d / 30)


def simulate_ground_motion_field(lon_lat, Sa_ln, tau, sigmaNL0):
    # Original standalone sampler; platform sampler uses a local NumPy Generator.
    from scipy.stats import multivariate_normal, norm
    dist_mat = compute_distance_matrix(lon_lat)
    corr_mat = correlation_model(dist_mat)
    cov_mat = corr_mat * (sigmaNL0 @ sigmaNL0.T)

    residual_intra = multivariate_normal.rvs(np.zeros(Sa_ln.shape[0]), cov_mat)
    residual_inter = norm.rvs(0, tau)
    GMs = np.exp(Sa_ln + residual_intra.reshape([-1, 1]) + residual_inter.reshape([-1, 1]))

    return GMs


def calculate(M, Hlon, Hlat, faulttype, strike, Rlon, Rlat, Vs30, depth_km=None):
    delta = function_faulttype(faulttype)
    L, W, Zhyp, Ztor = function_faultsize(M, faulttype, delta)
    if depth_km is not None:
        if isinstance(depth_km, bool) or not np.isfinite(depth_km) or not .1 <= depth_km <= 60:
            raise ValueError('震源深度须为0.1至60 km')
        Zhyp = float(depth_km)
        Ztor = max(0, Zhyp - 0.6 * W * np.sin(np.pi / 180 * delta))
    Repi, sita = funtion_source_reciever(Hlon, Hlat, Rlon, Rlat, strike)
    hypx, hypy = 0.5, 0.5
    # distance scales
    Rx, RY0, alpha = function_Rx(L, W, Ztor, hypx, hypy, delta, Repi, sita)
    Rjb = function_Rjb(W, delta, Rx, RY0, alpha)
    Rrup = function_Rrup(delta, Rx, Ztor, W, RY0)
    pga_median, pga_tau, pga_sigmaNL0, pgv_median, pgv_tau, pgv_sigmaNL0 = function_main(M, Rrup, Rjb, Rx, Ztor, delta,
                                                                                         faulttype, Vs30)

    return pga_median, pga_tau, pga_sigmaNL0, pgv_median, pgv_tau, pgv_sigmaNL0


