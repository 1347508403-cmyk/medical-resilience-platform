"""Self-contained, printable decision report; exact values come from results."""
import html
import json


def report_html(result):
    e=lambda value:html.escape(str(value))
    red=result['reduction']; stage=result['stage']; config=result['config']
    title={'retrofit':'灾前加固','emergency':'灾中应急','recovery':'灾后恢复'}[stage]
    def table(headers,rows):
        return '<table><thead><tr>'+''.join('<th>'+e(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+e(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'
    body=f'<h1>医疗系统韧性提升 · {title}</h1><p class="subtitle">随机优化（SO）｜代表场景概率加权｜原始样本重评</p>'
    body+=f'<p>基准运行：{e(result.get("baseline_run_id",""))}<br>生成时间：{e(result.get("created_at",""))}</p>'
    body+='<h2>场景缩减</h2>'+table(['原始场景数 N','代表场景数 K','缩减种子','权重合计','平均归一化距离'],[[red['original_count'],red['reduced_count'],red['seed'],f'{sum(red["weights"]):.6f}',f'{red["mean_distance"]:.6f}']])
    body+='<p>归一化 L1 K-medoids；代表场景保留原始样本的联合状态；概率为簇内样本数 / N。</p>'
    if 'optimized' in result:
        pct=lambda x:f'{100*x:.2f}%'
        num=lambda x:f'{x:.4f}'
        metrics=[('accessibility','伤员导向可达性',pct),('accessibility_gap','可达性加权需求缺口',num),('demand','伤员需求（样本均值）',num)] if stage=='emergency' else [('loss','初始功能损失',pct),('recovery_days','功能恢复时间（天）',num),('all_repairs_days','全部结构修复完成时间（天）',num),('resilience_area','恢复期韧性',num),('meets_target','目标达标概率',pct)]
        body+='<h2>方案效果</h2><p>优化目标：'+e(result['objective'])+'<br>基准：'+e(result['baseline_label'])+'；以下结果均采用全部 N 个原始样本重新评价。</p>'
        body+=table(['指标','基准方案','优化方案'],[[label,format_value(result['baseline'][key]),format_value(result['optimized'][key])] for key,label,format_value in metrics])
        validation=result.get('full_sample_validation',{})
        if validation:
            body+='<p>原始样本的优化目标变化（正值表示改善）：'+e(f'{validation["objective_change"]:+.8g}')+'</p>'
            if validation['status']=='decreased':
                body+='<p style="background:#fff2db;padding:12px;color:#935900"><b>原始样本重评未优于基准。</b> 当前方案只对缩减场景优化，建议增大 K 后重新计算比较；本结果不能认定为有效提升。</p>'
        solver=result['solver']
        status={'heuristic':'近似解，不宣称全局最优','feasible_incumbent':'已获得可行解，未达到设定精度','optimal_with_tolerance':'达到设定求解精度'}[solver['status']]
        body+='<p>求解器：'+e(solver['name'])+'；'+status+'</p>'
        reasons=dict(time_limit='达到时间上限',process_timeout='求解进程超时',optimality_tolerance='满足最优性精度',
            generation_limit='达到最大代数',iteration_limit='达到最大搜索次数',stall_limit='连续无改进',
            no_feasible_moves='没有可继续调整的可行方案',solver_stopped='求解器停止')
        if solver.get('algorithm'):
            rows=[['算法',solver['name']],['终止原因',reasons.get(solver.get('termination_reason'),solver.get('termination_reason','—'))],
                ['优化搜索耗时（秒）',f"{solver.get('elapsed_seconds',0):.3f}"],['搜索时间上限（秒）',solver.get('time_limit_seconds')]]
            if 'total_calculation_seconds' in solver:rows.append(['计算总耗时（秒）',f"{solver['total_calculation_seconds']:.3f}"])
            if solver['algorithm']=='ga':
                rows.extend([['实际迭代代数',solver['generations']],['评价个体数',solver['evaluated']],['GA 随机种子',solver['seed']]])
                rows.extend([[label,config.get(key)] for key,label in [('ga_population','种群规模'),('ga_generations','最大代数'),
                    ('ga_crossover','交叉概率'),('ga_mutation','变异概率'),('ga_stall','停滞代数')]])
            elif solver['algorithm']=='gurobi':
                rows.extend([['目标最优性差距',pct(solver.get('target_mip_gap',.005))],
                    ['最终最优性差距',pct(solver['mip_gap']) if solver.get('mip_gap') is not None else '未获得']])
            else:
                rows.extend([['实际搜索次数',solver['iterations']],['评价方案数',solver['evaluated']],
                    ['搜索随机种子',solver['seed']],['接受调整次数',solver['accepted']],
                    ['接受较差方案次数',solver['worse_accepted']]])
                fields=[('search_iterations','最大搜索次数'),('search_stall','连续无改进停止次数')]
                if solver['algorithm']=='ts':
                    fields += [('ts_tenure','禁忌长度'),('ts_candidates','每次候选方案数')]
                if solver['algorithm'] in ('sa','alns'):
                    fields += [('sa_temperature','设置初始温度（0为自动）'),('sa_cooling','降温系数')]
                    rows.append(['实际初始温度',solver.get('initial_temperature')])
                if solver['algorithm']=='alns':
                    fields += [('alns_remove_fraction','移除比例'),('alns_reaction','权重更新系数'),
                        ('alns_segment','权重更新间隔'),('alns_candidates','补回候选点数量')]
                rows.extend([[label,config.get(key)] for key,label in fields])
            body+=table(['求解设置与结果','数值'],rows)
            body+='<p>时间上限仅用于优化搜索，不含前置样本计算、场景缩减和最终原样本重评。启发式算法不提供最优性差距证明。</p>'
            if solver.get('operators'):
                body+='<h3>ALNS 操作记录</h3>'+table(['操作','使用次数','最终权重'],
                    [[op['name'],op['uses'],f"{op['weight']:.6f}"]
                     for kind in ('destroy','repair') for op in solver['operators'][kind]])
            if solver.get('convergence'):
                body+='<details><summary>搜索收敛记录（代表场景目标）</summary>'+table(['代数 / 搜索次数','历史最佳目标'],
                    [[entry.get('iteration',entry.get('generation')),f"{entry['objective']:.10g}"]
                     for entry in solver['convergence']])+'</details>'
        body+='<h2>决策方案</h2>'
        plan=result['plan']
        if stage=='retrofit':
            def gamma_label(p):
                values=p.get('median_factors',[1.])
                return f'{min(values):g}' if min(values)==max(values) else f'{min(values):g}–{max(values):g}'
            body+=table(['医院编号','加固措施','新增投资（万元）','EDP系数α','构件中位值系数γ'],[[p['hospital'],p['measure'],p['cost'],p.get('edp_factor',1.),gamma_label(p)] for p in plan])
            body+='<p>γ不一致时显示范围，各构件准确系数见完整结果JSON及自动计算的加固响应。</p>'
            body+=f'<p>新增加固预算 {config["budget"]:.2f} 万元，方案投资 {result["cost"]:.2f} 万元。</p>'
        elif stage=='emergency':
            resources=['床位','医生','护士','检查设备','手术设备','保障设备']
            body+=table(['临时医疗点',*resources],[[p['id'],*p['resources']] for p in plan])
            for p in plan:
                body+='<h3>临时点 '+e(p['id'])+' · 分伤情配置</h3>'+table(['资源','轻伤','中伤','重伤'],[[name,*row] for name,row in zip(resources,p['by_severity'])])
            body+=f'<p>应急期 {config["hours"]:g} 小时；最多开放 {config["max_sites"]} 个临时医疗点；需求变异系数 {config["demand_cv"]:g}。</p>'
        else:
            body+=table(['共同优先级','医院编号'],[[p['priority'],p['hospital']] for p in plan])
            body+=f'<h3>代表场景排程：原始样本 {result["representative_index"]+1}</h3>'
            body+=table(['医院','队伍','开始（天）','结束（天）'],[[p['hospital'],p['team'],f'{p["start"]:.3f}',f'{p["end"]:.3f}'] for p in result['optimized']['schedule']])
        if stage!='emergency':
            b,o=result['baseline'],result['optimized']; horizon=max(o['days'])
            def path(r):return ' '.join(f'{"M" if i==0 else "L"}{50+t/horizon*650:.2f},{255-r["curve"][i]*220:.2f}' for i,t in enumerate(r['days']))
            body+='<h2>平均功能恢复曲线</h2><p>灰色：基准；蓝色：优化。图线使用显示网格，韧性面积采用事件精确积分。</p>'
            body+='<svg viewBox="0 0 740 305" aria-label="功能恢复曲线"><path d="M50 25V255H700" stroke="#93a6bc" fill="none"/>'+''.join(f'<path d="M50 {255-v*220}H700" stroke="#e2e9f2"/><text x="12" y="{260-v*220}">{v:.2f}</text>' for v in (0,.25,.5,.75,1))+f'<path d="{path(b)}" stroke="#99a6b5" fill="none" stroke-width="3"/><path d="{path(o)}" stroke="#1467d8" fill="none" stroke-width="3"/><text x="50" y="280">0</text><text x="620" y="280">{horizon:g} 天</text></svg>'
            body+=f'<p>修复队伍 {config["teams"]} 支；恢复控制期 {config["control_days"]} 天。即时损失与 0+ 恢复分别保留。</p>'
        body+='<h2>模型口径</h2><ul>'+''.join('<li>'+e(note)+'</li>' for note in result['notes'])+'</ul>'
    body+='<h2>代表场景与概率</h2>'+table(['代表场景','原始样本编号','簇样本数','概率'],[[i+1,s+1,n,f'{w:.8f}'] for i,(s,n,w) in enumerate(zip(red['representative_indices'],red['cluster_sizes'],red['weights']))])
    if stage!='emergency':body+='<details><summary>达标概率所用评价参数</summary><pre>'+e(json.dumps(config['criteria'],ensure_ascii=False,indent=2))+'</pre></details>'
    body+='<p class="foot">基准结果 SHA-256：'+e(result.get('source_sha256',''))+'<br>完整配置和原始计算输出见配套 JSON 文件。</p>'
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>'+title+' · 医疗韧性提升方案</title><style>body{font:15px/1.7 "Microsoft YaHei",sans-serif;color:#254461;max-width:1080px;margin:40px auto;padding:0 24px}h1,h2{color:#145da8}h1{font-size:27px}h2{font-size:20px;margin-top:28px}h3{font-size:16px}.subtitle,.foot{color:#6b8198}table{width:100%;border-collapse:collapse;margin:12px 0}td,th{padding:8px 12px;border:1px solid #d9e4f0;text-align:left}th{background:#edf5ff}tr{break-inside:avoid}svg{width:100%;max-height:380px;background:#f8fbff}svg text{font-size:13px;fill:#627d98}.foot{font-size:12px;overflow-wrap:anywhere}pre{white-space:pre-wrap}@media print{body{margin:0}h2{break-after:avoid}}</style>'+body+'</html>'
