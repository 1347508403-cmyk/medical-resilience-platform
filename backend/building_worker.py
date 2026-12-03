"""Isolated worker for the fixed user-provided XGBoost building model."""
import json
from pathlib import Path
import pickle
import random
import sys

from . import building_service as service

if service.VENDOR.is_dir():sys.path.insert(0,str(service.VENDOR))


def execute(request):
    import numpy as np
    import pandas as pd
    import xgboost
    data=service.load_data(request['data_dir']);config=service.parse_config(request['config'],data)
    if not config['method_confirmed']:raise ValueError('建筑计算口径尚未确认')
    # This is the fixed bundled user-provided model, never an uploaded pickle.
    with (service.SOURCE/'model').open('rb') as stream:model=pickle.load(stream)
    if model.get_booster().num_features()!=25:raise ValueError('原建筑模型特征数不等于25，不能静默替换模型')
    model.set_params(n_jobs=2,predictor='cpu_predictor')
    motions=pd.read_csv(service.SOURCE/'GM_params.csv').iloc[:,2:].to_numpy(dtype=np.float32)
    if motions.shape!=(1500,13) or not np.isfinite(motions).all():raise ValueError('原GM特征库须为1500×13有效数值')
    selected=random.Random(config['seed']).sample(range(len(motions)),config['samples'])
    pga=service.site_pga(data,config);scales=np.tile(pga[:,None],(1,13))
    scales[:,3:6]=1;scales[:,6]=pga**2;scales[:,11]=pga**2
    n=len(data['buildings']);predictions=np.empty((n,len(selected)),dtype=np.int8)
    for start in range(0,len(selected),32):
        subset=selected[start:start+32]
        features=np.concatenate([np.concatenate((data['features'],motions[idx][None,:]*scales),axis=1) for idx in subset]).astype(np.float32)
        predicted=np.asarray(model.predict(features),dtype=float)
        if not np.isfinite(predicted).all() or not np.isin(predicted,[0,1,2,3,4]).all():raise ValueError('原模型输出须为0～4级分类')
        predictions[:,start:start+len(subset)]=predicted.reshape(len(subset),n).T
    result=service.calculate_result(data,config,predictions,pga,selected)
    result['provenance']['xgboost_version']=xgboost.__version__
    service._write_outputs(result,request['output_dir'])


if __name__=='__main__':
    if len(sys.argv)!=2:raise SystemExit('Expected a task request JSON path')
    execute(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')))
