"""Executable Python port of the supplied Jayaram/Lin/Baker conditional-spectrum selector.

Source MATLAB files and spectrum metadata remain authoritative. This port uses
NumPy's local RNG and vectorized candidate evaluation, so it does not promise
the same record subset as MATLAB's legacy randn seed stream.
"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import subprocess
import sys

import numpy as np

SOURCE = Path(__file__).with_name('earthquake_models') / 'conditional_selection'
VERSION = 'conditional-spectrum-python-port-v1'
CONDA = Path(sys.executable)


@lru_cache(maxsize=1)
def runtime_capabilities():
    """Probe the installed execution environment without importing SciPy in the service."""
    executable = Path(sys.executable) if importlib.util.find_spec('scipy') is not None else CONDA
    result = {'available': False, 'runtime': 'Python port of supplied MATLAB algorithm',
              'python_path': str(executable), 'matlab_runtime_verified': False,
              'algorithm_version': VERSION}
    required = ['CB_2008_nga.m', 'baker_jayaram_correlation.m', 'Select_Ground_Motions.m', 'rec_selection_meta_data.mat']
    missing = [name for name in required if not (SOURCE/name).is_file()]
    if missing:
        return dict(result, error='原始模型文件缺失：'+', '.join(missing))
    if not executable.is_file():
        return dict(result, error='未找到具有 SciPy 的本机 Python 环境')
    try:
        probe = subprocess.run([str(executable), '-c', 'import numpy, scipy.io; print("ready")'],
                               capture_output=True, text=True, timeout=8,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if probe.returncode != 0:
            return dict(result, error='本机 Python 的 NumPy / SciPy 无法加载')
    except (OSError, subprocess.TimeoutExpired) as exc:
        return dict(result, error='运行环境探测失败：'+str(exc))
    return dict(result, available=True)


@lru_cache(maxsize=1)
def coefficients():
    """Read numeric coefficient arrays directly from the supplied CB2008 file."""
    text = (SOURCE / 'CB_2008_nga.m').read_text(encoding='utf-8')
    names = ['period'] + [f'c{i}' for i in range(13)] + ['k1','k2','k3','sigmac','slny','roh','tlny']
    out = {}
    for name in names:
        match = re.search(r'(?m)^' + name + r'\s*=\s*\[([^\]]+)\]', text)
        if not match:
            raise ValueError('原始 CB2008 系数缺失：' + name)
        out[name] = np.array([float(x) for x in match[1].split()])
        if len(out[name]) != 24 or not np.isfinite(out[name]).all():
            raise ValueError('原始 CB2008 系数格式发生变化：' + name)
    return out


def cb2008(magnitude, period, distance, vs30):
    """Supplied CB2008 equations with the source selector's fixed rupture assumptions."""
    arrays = coefficients()
    periods = arrays['period']
    exact = np.flatnonzero(periods == period)
    if not len(exact):
        lo, hi = max(periods[periods < period]), min(periods[periods > period])
        a, sa = cb2008(magnitude, float(lo), distance, vs30)
        b, sb = cb2008(magnitude, float(hi), distance, vs30)
        ratio = math.log(period / lo) / math.log(hi / lo)
        return math.exp(math.log(a) + ratio * math.log(b/a)), sa + ratio * (sb-sa)
    i = int(exact[0]); c = {k: v[i] for k,v in arrays.items()}
    # Original selector fixes Ztor=0, delta=90, lambda=180, Zvs=2, arb=1.
    fmag = c['c0'] + c['c1'] * magnitude + c['c2'] * max(magnitude-5.5,0) + c['c3'] * max(magnitude-6.5,0)
    fdis = (c['c4'] + c['c5'] * magnitude) * math.log(math.sqrt(distance**2 + c['c6']**2))
    k1, k2, n, site_c = c['k1'], c['k2'], 1.18, 1.88
    alpha = 0.0
    if vs30 < k1:
        a1100, _ = cb2008(magnitude, 0, distance, 1100)
        fsite = c['c10']*math.log(vs30/k1) + k2*(math.log(a1100+site_c*(vs30/k1)**n)-math.log(a1100+site_c))
        alpha = k2*a1100*(1/(a1100+site_c*(vs30/k1)**n)-1/(a1100+site_c))
    else:
        fsite = (c['c10']+k2*n)*math.log(min(vs30,1100)/k1)
    median = math.exp(fmag+fdis+fsite)
    slnab = math.sqrt(arrays['slny'][21]**2 - .3**2)
    slnyb = math.sqrt(c['slny']**2 - .3**2)
    sigma = math.sqrt(c['slny']**2 + alpha**2*slnab**2 + 2*alpha*c['roh']*slnyb*slnab + c['tlny']**2 + c['sigmac']**2)
    return median, sigma


def correlation(t1, t2):
    """Baker/Jayaram 2008 equations from the supplied function."""
    low, high = min(t1,t2), max(t1,t2)
    c1 = 1-math.cos(math.pi/2-math.log(high/max(low,.109))*.366)
    c2 = 1-.105*(1-1/(1+math.exp(100*high-5)))*(high-low)/(high-.0099) if high < .2 else None
    c3 = c2 if high < .109 else c1
    c4 = c1+.5*(math.sqrt(max(c3,0))-c3)*(1+math.cos(math.pi*low/.109))
    if high <= .109:return c2
    if low > .109:return c1
    if high < .2:return min(c2,c4)
    return c4


def target(parameters):
    p=parameters
    periods=np.unique(np.r_[np.logspace(np.log10(p.get('period_min_s',.1)),np.log10(p.get('period_max_s',10)),20),p['conditioning_period_s']])
    sa_sigma=np.array([cb2008(p['magnitude'],float(t),p['distance_km'],p['vs30']) for t in periods])
    sigma=sa_sigma[:,1]
    rho=np.array([correlation(float(t),p['conditioning_period_s']) for t in periods])
    means=np.log(sa_sigma[:,0])+sigma*p['epsilon']*rho
    correlations=np.array([[correlation(float(a),float(b)) for b in periods] for a in periods])
    covariance=np.outer(sigma,sigma)*(correlations-np.outer(rho,rho))
    covariance=(covariance+covariance.T)/2
    condition=np.flatnonzero(periods==p['conditioning_period_s'])[0]
    covariance[condition,:]=0;covariance[:,condition]=0
    if not p.get('use_variance',True):covariance[:]=0
    return periods,means,covariance


def objective(log_spectra, target_mean, target_std):
    return float(np.sum((log_spectra.mean(axis=0)-target_mean)**2) + 2*np.sum((log_spectra.std(axis=0,ddof=1)-target_std)**2))


def _execute(parameters, progress_callback=None):
    from scipy.io import loadmat
    p=parameters
    progress=progress_callback or (lambda *args:None)
    n=int(p['record_count'])
    if n<2 or n>30:raise ValueError('条件谱匹配选波记录数须为2～30')
    periods,mean_req,covariance=target(p)
    target_std=np.sqrt(np.maximum(np.diag(covariance),0))
    metadata=loadmat(SOURCE/'rec_selection_meta_data.mat',simplify_cells=True)
    sa_known=np.vstack((metadata['Sa_1'],metadata['Sa_2']))
    names=np.r_[metadata['Filename_1'],metadata['Filename_2']]
    soil=np.tile(metadata['soil_Vs30'],2)
    magnitudes=np.tile(metadata['magnitude'],2)
    distances=np.tile(metadata['distance_closest'],2)
    known_periods=metadata['Periods']
    indices=np.array([np.argmin(np.abs(known_periods-t)) for t in periods])
    spectrum=sa_known[:,indices]
    condition=int(np.flatnonzero(periods==p['conditioning_period_s'])[0])
    valid=np.isfinite(spectrum).all(axis=1)&(spectrum>0).all(axis=1)&np.isfinite(soil)&(soil!=-1)
    scale=np.full(len(names),np.nan)
    scale[valid]=np.exp(mean_req[condition])/spectrum[valid,condition]
    valid &= (scale>0)&(scale<=p['max_scale'])&np.isfinite(scale)
    candidates=np.flatnonzero(valid)
    if len(candidates)<n:raise ValueError('满足数据有效性与最大调幅系数条件的候选波不足，请调整目标或调幅上限')
    log_all=np.log(spectrum[candidates])+np.log(scale[candidates,None])
    progress(f'已读取 {len(names)} 条水平分量谱；{len(candidates)} 条满足筛选条件',.1)
    # 20 Monte Carlo seed sets as in the supplied MATLAB script.
    rng=np.random.default_rng(int(p['seed']))
    eigenvalues,eigenvectors=np.linalg.eigh(covariance)
    if eigenvalues.min() < -1e-8:raise ValueError('目标条件谱协方差不是半正定矩阵')
    transform=eigenvectors*np.sqrt(np.maximum(eigenvalues,0))
    best=None;best_deviation=math.inf
    for _ in range(20):
        samples=mean_req+rng.normal(size=(n,len(periods)))@transform.T
        centered=samples-samples.mean(axis=0)
        second=np.mean(centered**2,axis=0)
        skew=np.divide(np.mean(centered**3,axis=0),second**1.5,out=np.zeros_like(second),where=second>1e-24)
        dev=objective(samples,mean_req,target_std)+.3*float(np.sum(skew**2))
        if dev<best_deviation:best_deviation=dev;best=samples
    chosen=[]
    for sample in best:
        error=np.sum((log_all-sample)**2,axis=1)
        error[chosen]=np.inf
        chosen.append(int(np.argmin(error)))
    initial=objective(log_all[chosen],mean_req,target_std)
    progress('初选完成，正在优化整组谱的均值与标准差',.3)
    # Same two greedy passes; sufficient statistics evaluate all candidates at once.
    for loop in range(2):
        for slot in range(n):
            others=[idx for k,idx in enumerate(chosen) if k!=slot]
            sum_others=log_all[others].sum(axis=0)
            sum_squares=(log_all[others]**2).sum(axis=0)
            trial_mean=(log_all+sum_others)/n
            trial_var=np.maximum((log_all**2+sum_squares-n*trial_mean**2)/(n-1),0)
            scores=np.sum((trial_mean-mean_req)**2,axis=1)+2*np.sum((np.sqrt(trial_var)-target_std)**2,axis=1)
            scores[others]=np.inf
            best_index=int(np.argmin(scores))
            # Recompute the exact objective to prevent cancellation from worsening the set.
            trial=list(chosen);trial[slot]=best_index
            if objective(log_all[trial],mean_req,target_std)<=objective(log_all[chosen],mean_req,target_std)+1e-12:
                chosen=trial
            progress(f'条件谱匹配优化：第 {loop+1}/2 轮，{slot+1}/{n} 条',.3+.65*(loop*n+slot+1)/(2*n))
    selected=candidates[chosen]
    final_logs=log_all[chosen]
    records=[]
    for idx,logs in zip(selected,final_logs):
        # Ancillary event metadata must not change the original spectrum selection pool.
        records.append({'record_index':int(idx)+1,'filename':str(names[idx]),'scale_factor':float(scale[idx]),
                        'sa_g':np.exp(logs).tolist(),'magnitude':float(magnitudes[idx]) if np.isfinite(magnitudes[idx]) else None,
                        'distance_km':float(distances[idx]) if np.isfinite(distances[idx]) else None,'vs30_m_s':float(soil[idx]),
                        'component':1 if idx<len(metadata['Sa_1']) else 2,
                        'station_row_index':int(idx%len(metadata['Sa_1']))+1})
    median=np.exp(final_logs.mean(axis=0));std=final_logs.std(axis=0,ddof=1)
    hashes={path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in SOURCE.iterdir() if path.suffix in {'.m','.mat'}}
    return {'status':'computed','method':'conditional_spectrum_matching_selection','algorithm_version':VERSION,
            'records':records,'periods_s':periods.tolist(),'metadata_periods_s':known_periods[indices].tolist(),
            'target_median_sa_g':np.exp(mean_req).tolist(),'target_ln_std':target_std.tolist(),
            'target_ln_covariance':covariance.tolist(),'matched_median_sa_g':median.tolist(),'matched_ln_std':std.tolist(),
            'metrics':{'candidate_count':len(names),'eligible_candidate_count':len(candidates),
                       'initial_objective':initial,'final_objective':objective(final_logs,mean_req,target_std),
                       'mean_log_rmse':float(np.sqrt(np.mean((np.log(median)-mean_req)**2))),
                       'ln_std_rmse':float(np.sqrt(np.mean((std-target_std)**2))),
                       'conditioning_sa_g':float(np.exp(mean_req[condition]))},
            'provenance':{'source_files_sha256':hashes,'runtime':'Python / NumPy / SciPy',
                          'python_executable':sys.executable,'port_version':VERSION,
                          'original_algorithm':'Jayaram, Lin & Baker 2010 supplied single-component conditional-spectrum matching selection',
                          'target_model':'Supplied CB_2008_nga.m; Baker/Jayaram 2008 correlation',
                          'fixed_target_parameters':{'Ztor_km':0,'dip_degrees':90,'rake_degrees':180,'Zvs_km':2,'arbitrary_horizontal_component':True},
                          'optimization':'20 simulated candidate sets; weights mean=1, ln-standard-deviation=2; two greedy passes',
                          'differences_from_matlab':['NumPy default_rng replaces MATLAB legacy randn seed; selected indices are not claimed bit-identical.',
                             'Zero-variance skewness is set to zero; invalid/nonpositive spectra are excluded.',
                             'Vectorized objective retains the original mean and sample standard-deviation criterion; exact objective guards numerical cancellation.'],
                          'period_mapping':'Original nearest metadata period mapping retained; actual metadata periods are exported separately.',
                          'record_scope':'Single arbitrary horizontal components; two components from one station may both be selected, as in original code.',
                          'waveforms_included':False,'rsn_available':False,'matlab_runtime_verified':False,
                          'pga_note':'PGA is not the original conditioning intensity. Original scale factors match Sa(T1); PGA rescaling must use actual accelerograms and recompute spectral errors.'}}


def run_selection(parameters, output_dir, progress_callback=None):
    """Run locally, or use the installed Conda interpreter when the service lacks SciPy."""
    folder=Path(output_dir);folder.mkdir(parents=True,exist_ok=True)
    if importlib.util.find_spec('scipy') is not None:
        return _execute(parameters,progress_callback)
    if not CONDA.is_file():
        raise RuntimeError('当前 Python 缺少 SciPy，且未找到本机已安装的 Conda Python；无法读取原始谱元数据库')
    request=folder/'selection-worker-request.json';result=folder/'selection-worker-result.json'
    request.write_text(json.dumps(parameters,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    progress_file=folder/'selection-worker-progress.json';log=folder/'selection-worker.log'
    if progress_callback:progress_callback('正在使用本机 Conda Python 执行原算法的 Python 移植版',.02)
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    with log.open('w',encoding='utf-8') as stream:
        proc=subprocess.Popen([str(CONDA),'-X','utf8',str(Path(__file__).resolve()),'--worker',str(request),str(result),str(progress_file)],
                              stdout=stream,stderr=subprocess.STDOUT,creationflags=flags)
        import time
        deadline=time.monotonic()+180;last=None
        while proc.poll() is None:
            if time.monotonic()>deadline:
                proc.kill();proc.wait(timeout=5);raise TimeoutError('条件谱匹配选波超过180秒，请减小记录数后重试')
            if progress_file.exists():
                try:
                    state=json.loads(progress_file.read_text(encoding='utf-8'))
                    if state!=last and progress_callback:progress_callback(state['message'],state['fraction'])
                    last=state
                except (ValueError,OSError):pass
            time.sleep(.15)
    if proc.returncode or not result.is_file():
        detail=log.read_text(encoding='utf-8',errors='replace')[-1200:]
        raise RuntimeError('条件谱匹配选波执行失败：'+detail)
    return json.loads(result.read_text(encoding='utf-8'))


if __name__=='__main__':
    if len(sys.argv)!=5 or sys.argv[1]!='--worker':raise SystemExit('Use --worker request.json result.json progress.json')
    request,result,progress_file=map(Path,sys.argv[2:])
    def progress(message,fraction):
        progress_file.write_text(json.dumps({'message':message,'fraction':fraction},ensure_ascii=False),encoding='utf-8')
    output=_execute(json.loads(request.read_text(encoding='utf-8')),progress)
    result.write_text(json.dumps(output,ensure_ascii=False,allow_nan=False),encoding='utf-8')
